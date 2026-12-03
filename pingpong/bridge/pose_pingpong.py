#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""红外感知台 -> 体感乒乓：独立 WebSocket 原始骨骼帧转发（零第三方依赖）。

与现有跑酷/FPS 的 8765 服务**完全隔离**，用 8770 端口，不抢服务、不抢相机。
浏览器连 ws://127.0.0.1:8770/?role=game，收到的是感知台原始帧：
    {stale, people:[{id, pose33|pose17, range33|range17}], hands21:[...]}
前端 input/frame.js 负责解析成 COCO-17 + 手部 21 点。

用法：
    python pose_pingpong.py                  # 自动发现 outputs/local_*/latest_keypoints.json
    python pose_pingpong.py --file X.json    # 指定文件（调试/回放）
    python pose_pingpong.py --mock           # 无硬件，合成挥拍帧
    python pose_pingpong.py --mirror         # 左右镜像（画面镜像时）
"""
import argparse
import base64
import glob
import hashlib
import json
import math
import os
import select
import socket
import struct
import sys
import threading
import time
from urllib.parse import urlparse, parse_qs

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
# 输出目录优先按脚本位置推断（files/pingpong/bridge -> files/outputs），
# 这样整个 files 目录搬到别的盘也不会失联；两个绝对路径留作兜底。
_HERE = os.path.dirname(os.path.abspath(__file__))
ROOTS = []
for _p in (
        os.path.normpath(os.path.join(_HERE, "..", "..", "files", "outputs")),
        os.path.normpath(os.path.join(_HERE, "..", "..", "outputs")),
        os.path.normpath(os.path.join(_HERE, "..", "..", "..", "outputs")),
        r"D:/MS01_delivery_20261118/files/outputs",
        r"D:/shangweiji/Taihe_TH-MS01/files/outputs"):
    if _p not in ROOTS:
        ROOTS.append(_p)
clients = {}
lock = threading.Lock()
STALE_NS = 1_200_000_000


def log(msg):
    if getattr(sys, "stdout", None) is not None:
        print("[%s] %s" % (time.strftime("%H:%M:%S"), msg), flush=True)


def recv_exact(sock, n, pending=None):
    buf = b""
    if pending:
        buf = bytes(pending[:n])
        del pending[:n]
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("连接已关闭")
        buf += chunk
    return buf


def do_handshake(conn):
    raw = b""
    while b"\r\n\r\n" not in raw and len(raw) < 8192:
        chunk = conn.recv(4096)
        if not chunk:
            raise ConnectionError("握手中断")
        raw += chunk
    head, _, rest = raw.partition(b"\r\n\r\n")
    lines = head.decode("utf-8", "ignore").split("\r\n")
    first = lines[0].split()
    if len(first) < 2 or first[0] != "GET":
        raise ValueError("不是 WebSocket GET")
    key = None
    for line in lines[1:]:
        if line.lower().startswith("sec-websocket-key:"):
            key = line.split(":", 1)[1].strip()
            break
    if not key:
        raise ValueError("缺少 Sec-WebSocket-Key")
    accept = base64.b64encode(
        hashlib.sha1((key + GUID).encode("ascii")).digest()).decode("ascii")
    conn.sendall((
        "HTTP/1.1 101 Switching Protocols\r\n"
        "Upgrade: websocket\r\nConnection: Upgrade\r\n"
        "Sec-WebSocket-Accept: %s\r\n\r\n" % accept).encode("ascii"))
    return first[1], rest


def send_frame(sock, opcode, data):
    head = bytearray([0x80 | opcode])
    n = len(data)
    if n < 126:
        head.append(n)
    elif n < 65536:
        head.append(126)
        head += struct.pack("!H", n)
    else:
        head.append(127)
        head += struct.pack("!Q", n)
    sock.sendall(bytes(head) + data)


def read_frame(sock, pending=None, max_length=65536):
    b1, b2 = struct.unpack("!BB", recv_exact(sock, 2, pending))
    opcode = b1 & 0x0F
    masked = bool(b2 & 0x80)
    length = b2 & 0x7F
    if length == 126:
        length = struct.unpack("!H", recv_exact(sock, 2, pending))[0]
    elif length == 127:
        length = struct.unpack("!Q", recv_exact(sock, 8, pending))[0]
    if length > max_length or (opcode >= 8 and length > 125):
        raise ValueError("收到过长的 WebSocket 帧")
    mask = recv_exact(sock, 4, pending) if masked else None
    payload = recv_exact(sock, length, pending)
    if mask:
        payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    return opcode, payload


def broadcast(obj):
    msg = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    dead = []
    with lock:
        targets = list(clients.items())
    for c, write_lock in targets:
        try:
            with write_lock:
                send_frame(c, 1, msg)
        except OSError:
            dead.append(c)
    if dead:
        with lock:
            for c in dead:
                clients.pop(c, None)
                try:
                    c.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
    return len(targets) - len(dead)


def handle_client(conn, addr):
    try:
        conn.settimeout(5)
        path, rest = do_handshake(conn)
        conn.settimeout(0.3)
        pending = bytearray(rest)
        write_lock = threading.Lock()
        role = parse_qs(urlparse(path).query).get("role", ["game"])[0].lower()
        with lock:
            clients[conn] = write_lock
        log("%s 客户端 %s 已连接（当前 %d 个）" % (role, addr, len(clients)))
        # 游戏只接收骨骼。仅在客户端有数据时读取，避免把正常静默当成断线。
        while True:
            if not pending and not select.select([conn], [], [], 1)[0]:
                continue
            opcode, payload = read_frame(conn, pending)
            if opcode == 0x8:
                with write_lock:
                    send_frame(conn, 0x8, payload)
                break
            if opcode == 0x9:
                with write_lock:
                    send_frame(conn, 0xA, payload)
    except (OSError, ValueError) as e:
        log("%s 断开: %s" % (addr, e))
    finally:
        with lock:
            clients.pop(conn, None)
        try:
            conn.close()
        except Exception:
            pass


_scan = {"path": None, "at": 0.0}


def latest_file(roots=None):
    """每秒发现会话；同一会话中，仍在更新的快速帧优先。"""
    now = time.monotonic()
    cached = _scan["path"]
    if now - _scan["at"] < 1.0:
        return cached, file_stamp(cached)
    sessions = {}
    for root in ROOTS if roots is None else roots:
        for name in ("latest_pose_fast.json", "latest_keypoints.json", "keypoints.json"):
            for pattern in (os.path.join(root, name), os.path.join(root, "*", name)):
                for path in glob.glob(pattern):
                    stamp = file_stamp(path)
                    if stamp:
                        sessions.setdefault(os.path.dirname(path), {})[name] = (path, stamp)
    best, best_m = None, 0
    if sessions:
        session = max(sessions.values(), key=lambda files: max(m for _, m in files.values()))
        best, best_m = max(session.values(), key=lambda item: item[1])
        fast, fast_m = session.get("latest_pose_fast.json", (None, 0))
        if fast and best_m - fast_m < 350_000_000:
            best, best_m = fast, fast_m
    _scan.update(path=best, at=now)
    return best, best_m


def file_stamp(path):
    if path:
        try:
            return os.stat(path).st_mtime_ns
        except OSError:
            pass
    return 0


class PoseFeed:
    def __init__(self, file=None, roots=None, min_height=0.33):
        self.file = file
        self.roots = roots
        self.min_height = min_height
        self.revision = None
        self.last_path = None
        self.status = None
        self.next_status = 0.0

    def read(self):
        path, stamp = (self.file, file_stamp(self.file)) if self.file else latest_file(self.roots)
        if not stamp:
            return self.signal("stale" if self.revision else "waiting")
        if time.time_ns() - stamp > STALE_NS:
            return self.signal("stale")
        if (path, stamp) == self.revision:
            return self.signal(self.status) if self.status in ("stale", "waiting") else None
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
            if not isinstance(data, dict):
                raise ValueError("骨骼帧应为 JSON 对象")
        except (OSError, ValueError):
            # 文件短暂被占用或还在落盘时，下次继续尝试同一版本。
            if not self.revision:
                return self.signal("waiting")
            if time.time_ns() - self.revision[1] > STALE_NS:
                return self.signal("stale")
            return None
        self.revision = (path, stamp)
        if path != self.last_path:
            self.last_path = path
            log("骨骼来源：%s" % path)
        if data.get("stale"):
            return self.signal("stale")
        people = data.get("people") or []
        if self.min_height > 0:
            people = [person for person in people if person_height(person) >= self.min_height]
        data["people"] = people
        ids = {person.get("id") for person in people}
        data["hands21"] = [hand for hand in (data.get("hands21") or []) if hand.get("person_id") in ids]
        state = "tracking" if people else "no_person"
        if not people and self.status == state and time.monotonic() < self.next_status:
            return None
        self.status = data["bridge_state"] = state
        self.next_status = time.monotonic() + 0.12
        return data

    def signal(self, state):
        now = time.monotonic()
        if state == self.status and now < self.next_status:
            return None
        self.status = state
        self.next_status = now + 0.5
        return {"bridge_state": state, "stale": True, "people": [], "hands21": []}


def mock_frame(t, mirror=False, pose26=False):
    swing = math.sin(t * 1.6)
    lift = math.cos(t * 1.6) * 0.35
    pose = [[0.50, 0.20, .95], [0.48, .19, .9], [0.52, .19, .9],
            [0.46, .20, .9], [0.54, .20, .9], [0.40, .34, .95], [0.60, .34, .95],
            [0.37, .45, .9], [0.63, .45, .9], [0.36, .56, .9], [0.64, .56, .9],
            [0.45, .62, .95], [0.55, .62, .95], [0.45, .80, .9], [0.55, .80, .9],
            [0.45, .96, .9], [0.55, .96, .9]]
    pose[10][0] = 0.64 + swing * 0.10
    pose[10][1] = 0.56 - lift * 0.05
    ranges = [{"valid": True, "meters": 1.70} for _ in range(17)]
    ranges[10] = {"valid": True, "meters": 1.70 + 0.06 * swing}
    px, py = 0.64 + swing * 0.10, 0.56 - lift * 0.05
    src = [
        [px + .035, py + .045], [px - .020, py + .010], [px - .040, py - .010],
        [px - .055, py - .025], [px - .070, py - .040],
        [px - .040, py - .020], [px - .055, py - .045], [px - .065, py - .070],
        [px - .075, py - .095], [px + .000, py - .025], [px + .000, py - .055],
        [px + .000, py - .085], [px + .000, py - .115], [px + .030, py - .020],
        [px + .038, py - .048], [px + .045, py - .075], [px + .052, py - .100],
        [px + .058, py + .000], [px + .075, py - .020], [px + .090, py - .040],
        [px + .105, py - .060]]
    pts = [[x, y, 0.95] for x, y in src]
    if mirror:
        pose = [[1 - x, y, c] for x, y, c in pose]
        pts = [[1 - x, y, c] for x, y, c in pts]
    person = {"id": 1, "pose17": pose, "range17": ranges}
    if pose26:
        # 屏蔽 0–4 五官点，保留 17 头部点与 5–25 躯干四肢脚部点（21 点有效输出）
        p26 = [[0.0, 0.0, 0.0, 0.0] for _ in range(5)]
        p26.extend([[x, y, 0.0, c] for x, y, c in pose[5:17]])
        extra = [
            [pose[0][0], 0.16, 0.0, 0.95],  # 17 头部
            [0.50, 0.31, 0.0, 0.95],        # 18 颈部
            [0.50, 0.62, 0.0, 0.95],        # 19 骨盆
            [0.44, 0.99, 0.0, 0.90],        # 20 左大趾
            [0.56, 0.99, 0.0, 0.90],        # 21 右大趾
            [0.42, 0.98, 0.0, 0.88],        # 22 左小趾
            [0.58, 0.98, 0.0, 0.88],        # 23 右小趾
            [0.46, 0.97, 0.0, 0.90],        # 24 左脚跟
            [0.54, 0.97, 0.0, 0.90],        # 25 右脚跟
        ]
        if mirror:
            extra = [[1 - x, y, z, c] for x, y, z, c in extra]
        p26.extend(extra)
        r26 = [{"valid": False, "meters": None} for _ in range(5)] + list(ranges[5:17]) + [{"valid": True, "meters": 1.70} for _ in range(9)]
        person = {"id": 1, "pose26": p26, "range26": r26}
    return {
        "stale": False,
        "people": [person],
        "hands21": [{"part": "right", "person_id": 1, "state": "observed",
                     "valid_indices": list(range(21)), "points": pts}]
    }


def person_height(person):
    """人形在归一化画面里的纵向跨度。椅子这类静物通常只有 0.2~0.3。"""
    p26 = person.get("pose26")
    if isinstance(p26, list) and len(p26) >= 26:
        pts = [(q[0], q[1]) for idx, q in enumerate(p26[:26])
               if idx >= 5 and q and len(q) >= 3 and (q[0] or q[1]) and (len(q) < 4 or q[3] >= 0.15)]
        if len(pts) >= 4:
            ys = [y for _, y in pts]
            return max(ys) - min(ys)
    pts = [(q[0], q[1]) for q in (person.get("pose33") or person.get("pose17") or [])
           if q and len(q) >= 3 and (q[0] or q[1])]
    if len(pts) < 4:
        return 0.0
    ys = [y for _, y in pts]
    return max(ys) - min(ys)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8770)
    ap.add_argument("--file", default=None)
    ap.add_argument("--root", action="append", help="查找骨骼帧的会话目录或输出根目录，可重复指定")
    ap.add_argument("--hz", type=float, default=60)
    ap.add_argument("--mock", action="store_true")
    ap.add_argument("--pose26", action="store_true", help="配合 --mock 生成去脸部 21 点（Halpe26 5..25）模拟帧")
    ap.add_argument("--mirror", action="store_true")
    ap.add_argument("--stat", action="store_true", help="每 5 秒打印一次帧率和发送前等待时间")
    ap.add_argument("--min-height", type=float, default=0.33, dest="min_height",
                    help="人形纵向跨度低于该比例就当作静物忽略（0 关闭），默认 0.33")
    args = ap.parse_args()

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        srv.bind((args.host, args.port))
    except OSError as e:
        log("端口 %d 已被占用（可能已有实例在运行）：%s" % (args.port, e))
        raise SystemExit(1)
    srv.listen(8)
    log("体感乒乓骨骼服务 ws://%s:%d/?role=game" % (args.host, args.port))

    def accept_loop():
        while True:
            conn, addr = srv.accept()
            threading.Thread(target=handle_client, args=(conn, addr), daemon=True).start()

    threading.Thread(target=accept_loop, daemon=True).start()

    feed = PoseFeed(file=args.file, roots=args.root, min_height=args.min_height)
    t0 = time.time()
    stats = {"at": time.time(), "frames": 0, "age": 0.0}
    while True:
        if args.mock:
            broadcast(mock_frame(time.time() - t0, args.mirror, args.pose26))
            time.sleep(1.0 / max(1.0, args.hz))
            continue
        data = feed.read()
        if data is None:
            time.sleep(0.004)
            continue
        sent_at = time.time()
        data["_ts"] = round(sent_at, 4)
        if args.mirror:
            data["_mirror"] = True
        n = broadcast(data)
        if n and not data.get("stale"):
            stats["frames"] += 1
            stats["age"] += (sent_at - feed.revision[1] / 1e9) * 1000.0
        if args.stat and sent_at - stats["at"] >= 5:
            age = stats["age"] / max(1, stats["frames"])
            log("%.1f 帧/秒 · 发送前文件已等待 %.1f ms · 在线 %d" %
                (stats["frames"] / (sent_at - stats["at"]), age, n))
            stats["at"] = sent_at; stats["frames"] = 0; stats["age"] = 0.0
        time.sleep(0.001)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log("已停止")
