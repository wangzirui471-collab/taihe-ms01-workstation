"""连续帧录制：回放页的数据地基。

实时链路每次只发布一组 ``latest_*`` 文件，磁盘上因此没有任何可回放的东西。
这个模块把每一帧按"同一帧配对"的原则追加进一个会话目录，并给每帧留一行
索引，回放时只需三次 seek 就能取到 IR、深度和关键点。

会话目录布局::

    session.json     清单：起止时间、编码方式、计数、停止原因
    frames.jsonl     每帧一行：{"seq":..,"t":毫秒,"ir":[偏移,长度],...}
    ir.bin           JPEG 8 位灰度，就是操作员在界面上看到的那一帧
    depth.bin        zlib 压缩的 uint16 小端，保留 SDK 原始单位
    keypoints.bin    UTF-8 JSON，和界面发布的对象逐字节相同

为什么用平铺文件而不是"每帧一个文件夹"：10 fps 跑一分钟就是 600 帧 × 3 个
文件，NTFS 打开慢、列目录慢、删除更慢。平铺追加 + (偏移, 长度) 让读取端每帧
只做三次 seek。

为什么编码在独立写线程里：本机实测一帧 JPEG + zlib 编码约 11 ms，直接放在推理
循环里会吃掉约 12% 的帧预算（最快的人体模型也只有 58 ms/帧）。写线程拿到的是
数组副本，实时链路只付一次内存拷贝（<1 ms）；队列满时丢帧并计数，不阻塞画面。

诚实边界：IR 存的是 8 位 JPEG（界面本来就按 8 位显示），不是相机原始 16 位；
深度保留原始 uint16 单位，未标定时不带米制含义 —— 和关节表里的 ``*`` 同一规则。
"""
from datetime import datetime
import json
import os
from pathlib import Path
import queue
import threading
import time
import zlib

FORMAT = 1
IR_ENCODING = 'jpeg-gray-q92'
DEPTH_ENCODING = 'zlib-uint16-le'
KEYPOINTS_ENCODING = 'json-utf8'
INDEX_FILE = 'frames.jsonl'
MANIFEST = 'session.json'
OPEN_FILES = ('ir.bin', 'depth.bin', 'keypoints.bin')
JPEG_QUALITY = 92
INDEX_FLUSH_FRAMES = 1


def _encode_ir(gray):
    import cv2
    ok, buffer = cv2.imencode('.jpg', gray, [int(cv2.IMWRITE_JPEG_QUALITY), JPEG_QUALITY])
    if not ok:
        raise ValueError('IR JPEG encode failed')
    return buffer.tobytes()


def _decode_ir(payload):
    import numpy as np
    import cv2
    return cv2.imdecode(np.frombuffer(payload, np.uint8), cv2.IMREAD_GRAYSCALE)


def _encode_depth(depth16):
    import numpy as np
    return zlib.compress(np.ascontiguousarray(depth16, dtype='<u2').tobytes(), 1)


def _decode_depth(payload, width, height):
    import numpy as np
    raw = zlib.decompress(payload)
    expected = int(width) * int(height) * 2
    if len(raw) != expected:
        raise ValueError(f'depth payload is {len(raw)} bytes, expected {expected}')
    return np.frombuffer(raw, dtype='<u2').reshape(int(height), int(width))


def control_wanted(text):
    """控制文件内容 → 想要的状态。界面写 ``on``/``off``，其余写法照旧兼容。"""
    return (text or '').strip().lower() in ('on', 'start', '1', 'true')


def list_sessions(root):
    """已落盘的会话，最新的在前。读不出清单的目录直接跳过（半成品不冒充完整）。"""
    root = Path(root)
    found = []
    if not root.is_dir():
        return found
    for entry in sorted(root.iterdir(), reverse=True):
        if not entry.is_dir() or not (entry / MANIFEST).is_file():
            continue
        try:
            manifest = json.loads((entry / MANIFEST).read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        size = 0
        for name in OPEN_FILES:
            try:
                size += (entry / name).stat().st_size
            except OSError:
                pass
        manifest['size_bytes'] = size
        manifest['path'] = str(entry)
        manifest['name'] = entry.name
        found.append(manifest)
    return found


class SessionRecorder:
    """把每一帧追加进会话目录。任何写入异常都不会抛到实时链路里。"""

    def __init__(self, sessions_root, source='MS01 IR', max_seconds=600.0, max_bytes=4 * 1024 ** 3,
                 width=640, height=480, meta=None, queue_depth=8, privacy='full'):
        self.root = Path(sessions_root)
        self.source = source
        self.max_seconds = max(1.0, float(max_seconds))
        self.max_bytes = int(max_bytes)
        self.width, self.height = int(width), int(height)
        self.meta = dict(meta or {})
        self.queue_depth = max(1, int(queue_depth))
        self.privacy = privacy if privacy in ('full','body','hands','skeleton') else 'full'
        self.dir = None
        self.state = 'idle'
        self.stop_reason = None
        self.error = None
        self.frames = 0
        self.dropped = 0
        self.bytes = 0
        self.seconds = 0.0
        self.started_at = None
        self.started = None
        self.last_sequence = None
        self.first_sequence = None
        self._ir = self._depth = self._keypoints = self._index = None
        self._offset = {'ir': 0, 'depth': 0, 'keypoints': 0}
        self._queue = None
        self._worker = None
        self._closing = None
        self._limit_reached = None

    # ---------- lifecycle ----------
    def start(self):
        if self.state == 'recording':
            return self.dir
        self.root.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime('session_%Y%m%d_%H%M%S')
        target = self.root / stamp
        suffix = 2
        while target.exists():
            target = self.root / f'{stamp}_{suffix}'
            suffix += 1
        target.mkdir()
        self.dir = target
        self._ir = (target / 'ir.bin').open('wb')
        self._depth = (target / 'depth.bin').open('wb')
        self._keypoints = (target / 'keypoints.bin').open('wb')
        self._index = (target / INDEX_FILE).open('w', encoding='utf-8', newline='\n')
        self._offset = {'ir': 0, 'depth': 0, 'keypoints': 0}
        self.state = 'recording'
        self.stop_reason = None
        self.error = None
        self.frames = 0
        self.dropped = 0
        self.bytes = 0
        self._limit_reached = None
        self.first_sequence = self.last_sequence = None
        self.started_at = datetime.now()
        self.started = time.monotonic()
        self._queue = queue.Queue(maxsize=self.queue_depth)
        self._closing = threading.Event()
        self._worker = threading.Thread(target=self._drain, name='ms01-recorder', daemon=True)
        self._worker.start()
        self._write_manifest()
        return target

    def stop(self, reason='stopped'):
        if self.state != 'recording':
            self._join()
            return self.dir
        self.seconds = round(self.elapsed_seconds(), 1)
        self.state = 'finished'
        # 先到的原因优先：write_error / max_seconds 不能被后面的 "operator" 覆盖。
        if self.stop_reason is None:
            self.stop_reason = reason
        self._join()
        for handle in (self._ir, self._depth, self._keypoints, self._index):
            try:
                if handle is not None:
                    handle.flush()
                    handle.close()
            except OSError:
                pass
        self._ir = self._depth = self._keypoints = self._index = None
        self._write_manifest()
        return self.dir

    def _join(self):
        worker = self._worker
        if worker is None:
            return
        if threading.current_thread() is worker:
            # 写线程自己调用了 stop（编码失败），不能 join 自己。
            if self._closing is not None:
                self._closing.set()
            return
        if self._closing is not None:
            self._closing.set()
        try:
            self._queue.put_nowait(None)
        except Exception:                      # 队列满或已关闭，靠 closing 事件退出
            pass
        worker.join(timeout=8)
        self._worker = None

    def close(self):
        return self.stop('shutdown')

    # ---------- writing ----------
    def write(self, sequence, ir_gray, depth16=None, keypoints=None, people=None):
        """把一帧交给写线程，返回是否入队。

        编码（约 11 ms/帧）不在推理线程上做；这里只拷贝数组。队列满说明磁盘跟不上，
        丢这一帧并记进 ``dropped``，画面照常跑 —— 录制绝不能拖慢实时链路。
        """
        if self.state != 'recording':
            return False
        if self._limit_reached is not None:
            self.stop(self._limit_reached)
            return False
        try:
            if self.started is not None and time.monotonic() - self.started > self.max_seconds:
                self.stop('max_seconds')
                return False
            # 隐私档（body/hands/skeleton）下 ir_gray/depth16 为 None：不落原图。
            # 这是刻意的 —— ir.bin 是 JPEG 灰度原图，能辨识人，最敏感。
            if ir_gray is None and self.privacy == 'full':
                raise ValueError('IR frame is missing')
            import numpy as np
            # None 不能进 np.array()：会变成 dtype=object 的数组，下游
            # `is not None` 判断就失效，_encode_ir 还会拿 object 数组去 imencode 报错。
            item = (int(sequence), round((time.monotonic() - self.started) * 1000, 1),
                    None if ir_gray is None else np.array(ir_gray, copy=True),
                    None if depth16 is None else np.array(depth16, copy=True),
                    keypoints,
                    None if people is None else int(people))
            self._queue.put_nowait(item)
            return True
        except queue.Full:
            self.dropped += 1
            return False
        except Exception as failure:            # noqa: BLE001 - 录制不能影响实时链路
            self.dropped += 1
            self.error = str(failure)
            self.stop('write_error')
            return False

    def _drain(self):
        """写线程：取一帧、编码一帧、追加一帧。出错就停下并记录原因。"""
        while True:
            try:
                item = self._queue.get(timeout=0.25)
            except queue.Empty:
                if self._closing.is_set():
                    return
                continue
            if item is None:
                return
            try:
                self._append(*item)
            except Exception as failure:        # noqa: BLE001
                self.dropped += 1
                self.error = str(failure)
                if self.stop_reason is None:
                    self.stop_reason = 'write_error'
                self._limit_reached = 'write_error'
                return

    def _append(self, sequence, time_ms, ir_gray, depth16, keypoints, people):
        ir_payload = _encode_ir(ir_gray) if ir_gray is not None else None
        depth_payload = _encode_depth(depth16) if depth16 is not None else None
        key_blob = b''
        if keypoints is not None:
            key_blob = json.dumps(keypoints, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        entry = dict(seq=int(sequence), t=time_ms,
                     ir=([self._offset['ir'], len(ir_payload)] if ir_payload is not None else None))
        if ir_payload is not None:
            self._ir.write(ir_payload)
            self._offset['ir'] += len(ir_payload)
        if depth_payload is not None:
            entry['depth'] = [self._offset['depth'], len(depth_payload)]
            self._depth.write(depth_payload)
            self._offset['depth'] += len(depth_payload)
        else:
            entry['depth'] = None
        entry['privacy'] = self.privacy
        if key_blob:
            entry['kp'] = [self._offset['keypoints'], len(key_blob)]
            self._keypoints.write(key_blob)
            self._offset['keypoints'] += len(key_blob)
        else:
            entry['kp'] = None
        if people is not None:
            entry['people'] = int(people)
        self._index.write(json.dumps(entry, ensure_ascii=False, separators=(',', ':')) + '\n')
        if self.frames % INDEX_FLUSH_FRAMES == 0:
            self._index.flush()
            self._ir.flush()
            if depth_payload is not None:
                self._depth.flush()
            if key_blob:
                self._keypoints.flush()
        self.frames += 1
        if self.first_sequence is None:
            self.first_sequence = int(sequence)
        self.last_sequence = int(sequence)
        self.bytes = sum(self._offset.values())
        if self.bytes > self.max_bytes and self._limit_reached is None:
            self._limit_reached = 'max_bytes'

    # ---------- telemetry ----------
    def elapsed_seconds(self):
        return 0.0 if self.started is None else time.monotonic() - self.started

    def summary(self, include_path=False):
        data = dict(state=self.state, frames=self.frames, bytes=self.bytes, dropped=self.dropped,
                    seconds=(round(self.elapsed_seconds(), 1) if self.state == 'recording' else self.seconds),
                    session=(self.dir.name if self.dir is not None else None),
                    limit_seconds=self.max_seconds, stop_reason=self.stop_reason,
                    ir_encoding=IR_ENCODING, depth_encoding=DEPTH_ENCODING)
        if self.error:
            data['error'] = self.error
        if include_path and self.dir is not None:
            data['path'] = str(self.dir)
        return data

    def _write_manifest(self):
        if self.dir is None:
            return
        finished = self.state != 'recording'
        manifest = dict(format=FORMAT, state=self.state, session=self.dir.name,
                        source=self.source, started_at=self.started_at.isoformat(timespec='seconds'),
                        ended_at=(datetime.now().isoformat(timespec='seconds') if finished else None),
                        image_size=[self.width, self.height],
                        ir_encoding=IR_ENCODING, ir_bits=8,
                        depth_encoding=DEPTH_ENCODING, depth_unit='uint16 SDK raw',
                        keypoints_encoding=KEYPOINTS_ENCODING,
                        frames=self.frames, dropped=self.dropped, bytes=self.bytes,
                        duration_s=self.seconds if finished else round(self.elapsed_seconds(), 1),
                        first_sequence=self.first_sequence, last_sequence=self.last_sequence,
                        stop_reason=self.stop_reason, error=self.error,
                        notes=['IR 存 8 位 JPEG：界面显示就是 8 位，不是相机原始 16 位',
                               '深度保留 SDK 原始 uint16 单位，未标定时没有米制含义',
                               '录制帧率 = 推理帧率，不是相机帧率'])
        manifest.update(self.meta)
        _publish(self.dir / MANIFEST, manifest)


def _publish(path, data):
    """原子写入：回放页可能正在读同一份清单。"""
    temporary = path.with_name(f'{path.name}.{os.getpid()}.tmp')
    try:
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        for attempt in range(5):
            try:
                temporary.replace(path)
                return True
            except PermissionError:
                if attempt < 4:
                    time.sleep(0.002)
        return False
    except OSError:
        return False
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


class SessionReader:
    """读一个会话目录。只暴露完整落盘的帧：正在录的会话也能回放已录部分。"""

    def __init__(self, path):
        self.path = Path(path)
        manifest_path = self.path / MANIFEST
        if not manifest_path.is_file():
            raise ValueError(f'not a session folder: {self.path}')
        self.manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        self.width, self.height = (self.manifest.get('image_size') or [640, 480])[:2]
        sizes = {}
        for name in OPEN_FILES:
            try:
                sizes[name] = (self.path / name).stat().st_size
            except OSError:
                sizes[name] = 0
        entries = []
        index_path = self.path / INDEX_FILE
        if index_path.is_file():
            for line in index_path.read_text(encoding='utf-8', errors='replace').splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    entries.append(json.loads(line))
                except ValueError:
                    continue
        self.entries = [e for e in entries if self._complete(e, sizes)]
        self.truncated = len(entries) - len(self.entries)
        self._times = None
        self._handles = {}

    @staticmethod
    def _complete(entry, sizes):
        for field, name in (('ir', 'ir.bin'), ('depth', 'depth.bin'), ('kp', 'keypoints.bin')):
            span = entry.get(field)
            if span is None:
                continue
            try:
                offset, length = int(span[0]), int(span[1])
            except (TypeError, ValueError, IndexError):
                return False
            if length < 0 or offset + length > sizes.get(name, 0):
                return False
        return True

    def __len__(self):
        return len(self.entries)

    def times(self):
        return [float(entry.get('t', 0.0)) for entry in self.entries]

    def index_at_time(self, milliseconds):
        """时间轴上毫秒对应的帧号（二分，回放按墙上时间定位，不累积漂移）。"""
        if self._times is None:
            self._times = self.times()
        times = self._times
        if not times:
            return 0
        low, high = 0, len(times) - 1
        while low < high:
            middle = (low + high + 1) // 2
            if times[middle] <= milliseconds:
                low = middle
            else:
                high = middle - 1
        return low

    def duration_ms(self):
        times = self.times()
        return times[-1] if times else 0.0

    def _handle(self, name):
        handle = self._handles.get(name)
        if handle is None:
            handle = (self.path / name).open('rb')
            self._handles[name] = handle
        return handle

    def _blob(self, name, span):
        if span is None:
            return None
        offset, length = int(span[0]), int(span[1])
        if length == 0:
            return b''
        handle = self._handle(name)
        handle.seek(offset)
        return handle.read(length)

    def ir(self, index):
        payload = self._blob('ir.bin', self.entries[index].get('ir'))
        return None if payload is None else _decode_ir(payload)

    def privacy(self):
        """录这段会话时的隐私档位；旧会话没有该字段时按 full 处理。"""
        for entry in reversed(self.entries):
            value = entry.get('privacy')
            if value:
                return value
        return 'full'

    def depth(self, index):
        payload = self._blob('depth.bin', self.entries[index].get('depth'))
        return None if payload is None else _decode_depth(payload, self.width, self.height)

    def keypoints(self, index):
        payload = self._blob('keypoints.bin', self.entries[index].get('kp'))
        return None if not payload else json.loads(payload.decode('utf-8'))

    def sequence(self, index):
        return int(self.entries[index].get('seq', index))

    def timestamp_ms(self, index):
        return float(self.entries[index].get('t', 0.0))

    def people(self, index):
        entry = self.entries[index]
        if 'people' in entry:
            return int(entry['people'])
        return None

    def close(self):
        for handle in self._handles.values():
            try:
                handle.close()
            except OSError:
                pass
        self._handles = {}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


def session_bytes(path):
    total = 0
    for name in OPEN_FILES:
        try:
            total += (Path(path) / name).stat().st_size
        except OSError:
            pass
    return total
