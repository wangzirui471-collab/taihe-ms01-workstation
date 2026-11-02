"""录制/回放格式的往返测试：写入端在 Python，读取端在 C#，两边必须一致。"""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

import numpy as np

from session_recorder import (INDEX_FILE, MANIFEST, SessionReader, SessionRecorder,
                              control_wanted, list_sessions)


def grey_frame(seed=0):
    frame = np.zeros((480, 640), np.uint8)
    frame[:] = (37 + seed * 11) % 255
    frame[100:140, 200:260] = 255
    return frame


def depth_frame(value=1234):
    depth = np.zeros((480, 640), np.uint16)
    depth[100:140, 200:260] = value
    return depth


def keypoints_frame(sequence, people=1):
    return dict(sequence=sequence, image_size=[640, 480],
                people=[dict(id=1, pose33=[[0.5, 0.4, 0.0, 0.9]] * 33)] * max(0, people),
                hands21=[])


class RecorderTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='session-test-'))
        self.recorder = SessionRecorder(self.root, source='unit test', max_seconds=600)

    def tearDown(self):
        self.recorder.close()
        shutil.rmtree(self.root, ignore_errors=True)

    def record(self, count=3):
        self.recorder.start()
        for index in range(count):
            self.assertTrue(self.recorder.write(100 + index, grey_frame(index), depth_frame(1000 + index),
                                                keypoints_frame(100 + index), people=1))
        self.recorder.stop('unit')

    def test_round_trip_keeps_ir_depth_and_keypoints_paired(self):
        self.record(3)
        with SessionReader(self.recorder.dir) as reader:
            self.assertEqual(len(reader), 3)
            self.assertEqual(reader.manifest['ir_encoding'], 'jpeg-gray-q92')
            self.assertEqual(reader.manifest['state'], 'finished')
            for index in range(3):
                grey = reader.ir(index)
                self.assertEqual(grey.shape, (480, 640))
                # JPEG 是有损的：形状和灰度带必须保留，但不比逐像素相等。
                self.assertAlmostEqual(float(grey.mean()), float(grey_frame(index).mean()), delta=2.0)
                self.assertEqual(int(grey[120, 230]), 255)
                depth = reader.depth(index)
                self.assertEqual(depth.shape, (480, 640))
                self.assertEqual(int(depth[120, 230]), 1000 + index)
                self.assertEqual(int(depth[10, 10]), 0)
                points = reader.keypoints(index)
                self.assertEqual(points['sequence'], 100 + index)
                self.assertEqual(reader.sequence(index), 100 + index)
                self.assertEqual(reader.people(index), 1)

    def test_timeline_is_monotonic_and_seek_is_binary(self):
        self.record(5)
        with SessionReader(self.recorder.dir) as reader:
            times = reader.times()
            self.assertEqual(len(times), 5)
            self.assertEqual(times, sorted(times))
            self.assertEqual(reader.index_at_time(-1), 0)
            self.assertEqual(reader.index_at_time(times[2]), 2)
            self.assertEqual(reader.index_at_time(times[-1] + 5000), 4)
            middle = (times[2] + times[3]) / 2
            self.assertEqual(reader.index_at_time(middle), 2)
            self.assertEqual(reader.duration_ms(), times[-1])

    def test_half_written_tail_is_hidden_from_the_reader(self):
        self.record(2)
        # 模拟正在录制：索引已写但数据还没落完。
        with (self.recorder.dir / INDEX_FILE).open('a', encoding='utf-8') as handle:
            handle.write(json.dumps(dict(seq=999, t=99999.0, ir=[10 ** 9, 4096], depth=None, kp=None)) + '\n')
        with SessionReader(self.recorder.dir) as reader:
            self.assertEqual(len(reader), 2)
            self.assertEqual(reader.truncated, 1)

    def test_writing_while_idle_is_a_no_op(self):
        self.assertFalse(self.recorder.write(1, grey_frame(), depth_frame(), keypoints_frame(1)))
        self.assertEqual(self.recorder.frames, 0)
        self.assertEqual(self.recorder.state, 'idle')

    def test_encoding_failure_stops_recording_instead_of_raising(self):
        self.recorder.start()
        # ir_gray=None 让 JPEG 编码抛异常；实时链路必须继续跑。
        self.assertFalse(self.recorder.write(1, None, depth_frame(), keypoints_frame(1)))
        self.assertEqual(self.recorder.state, 'finished')
        self.assertEqual(self.recorder.stop_reason, 'write_error')
        self.assertTrue(self.recorder.error)
        with SessionReader(self.recorder.dir) as reader:
            self.assertEqual(len(reader), 0)

    def test_frame_budget_stops_the_session_on_its_own(self):
        self.recorder.max_seconds = 0.0001
        self.recorder.start()
        import time
        time.sleep(0.01)
        self.assertFalse(self.recorder.write(1, grey_frame(), depth_frame(), keypoints_frame(1)))
        self.assertEqual(self.recorder.stop_reason, 'max_seconds')

    def test_sessions_are_listed_newest_first_with_sizes(self):
        self.record(2)
        first = self.recorder.dir
        # 没有 session.json 的目录（半成品或被清过）不许冒充会话。
        (self.root / 'not_a_session').mkdir()
        listed = list_sessions(self.root)
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]['name'], first.name)
        self.assertGreater(listed[0]['size_bytes'], 0)
        self.assertEqual(listed[0]['frames'], 2)


    def test_control_file_only_accepts_explicit_on_values(self):
        for text in ('on', 'ON', ' on\n', 'start', '1', 'true'):
            self.assertTrue(control_wanted(text), text)
        for text in ('', None, 'off', 'stop', '0', 'recording'):
            self.assertFalse(control_wanted(text), text)

    def test_encoding_happens_off_the_caller_thread(self):
        import time as clock
        self.recorder.start()
        started = clock.perf_counter()
        for index in range(3):
            self.assertTrue(self.recorder.write(1 + index, grey_frame(index), depth_frame(), keypoints_frame(1)))
        queued = clock.perf_counter() - started
        # 三帧 JPEG+zlib 编码约 30 ms；这里只应发生数组拷贝。
        self.assertLess(queued, 0.05, f'write() blocked for {queued * 1000:.1f} ms')
        self.recorder.stop('unit')
        with SessionReader(self.recorder.dir) as reader:
            self.assertEqual(len(reader), 3)

    def test_slow_disk_drops_frames_instead_of_blocking_the_caller(self):
        import threading
        self.recorder.queue_depth = 1
        gate = threading.Event()
        original = self.recorder._append

        def slow(*item):
            gate.wait(0.6)
            return original(*item)

        self.recorder._append = slow
        self.recorder.start()
        for index in range(6):
            self.recorder.write(index, grey_frame(index), depth_frame(), keypoints_frame(index))
        gate.set()
        self.recorder.stop('unit')
        self.assertGreaterEqual(self.recorder.dropped, 1)
        self.assertLess(self.recorder.frames, 6)
        with SessionReader(self.recorder.dir) as reader:
            self.assertEqual(len(reader), self.recorder.frames)



if __name__ == '__main__':
    unittest.main(verbosity=2)

