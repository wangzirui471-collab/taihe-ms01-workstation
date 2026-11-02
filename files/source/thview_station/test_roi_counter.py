"""ROI 计数与事件测试：强调"别把人数的抖动当成进出"。"""
import json
import tempfile
import unittest
from pathlib import Path

from roi_counter import Region, RoiCounter, people_positions

SQUARE = Region('门口', [(0.2, 0.2), (0.8, 0.2), (0.8, 0.8), (0.2, 0.8)])


class RegionTests(unittest.TestCase):
    def test_contains_inside_outside_and_edge(self):
        self.assertTrue(SQUARE.contains(0.5, 0.5))
        self.assertFalse(SQUARE.contains(0.1, 0.5))
        self.assertFalse(SQUARE.contains(0.5, 0.9))
        self.assertTrue(SQUARE.contains(0.2, 0.5))      # 边界算在框内
        self.assertTrue(SQUARE.contains(0.8, 0.8))      # 顶点也算

    def test_concave_polygon(self):
        cup = Region('凹形', [(0.1, 0.1), (0.9, 0.1), (0.9, 0.9), (0.6, 0.9), (0.6, 0.5), (0.4, 0.5), (0.4, 0.9), (0.1, 0.9)])
        self.assertTrue(cup.contains(0.2, 0.8))         # 左臂内
        self.assertFalse(cup.contains(0.5, 0.8))        # 缺口里
        self.assertTrue(cup.contains(0.5, 0.3))         # 上方横条内

    def test_coordinates_are_clamped_and_bad_points_dropped(self):
        region = Region('越界', [(-1, 0.5), (2, 0.5), (0.5, 0.5), 'bad'])
        cleaned = region.normalised()
        self.assertEqual(len(cleaned.points), 3)
        self.assertGreaterEqual(min(p[0] for p in cleaned.points), 0.0)
        self.assertLessEqual(max(p[0] for p in cleaned.points), 1.0)

    def test_too_few_points_is_not_a_region(self):
        self.assertFalse(Region('线', [(0.0, 0.0), (1.0, 1.0)]).valid())
        self.assertFalse(Region('线', [(0.0, 0.0), (1.0, 1.0)]).contains(0.5, 0.5))

    def test_area(self):
        self.assertAlmostEqual(SQUARE.area(), 0.36, places=6)


class CounterTests(unittest.TestCase):
    def setUp(self):
        self.counter = RoiCounter([SQUARE], min_frames=2, grace_seconds=1.0)

    def test_one_enter_event_while_staying_inside(self):
        self.assertEqual(self.counter.update({1: (0.5, 0.5)}, 1.0), [])
        events = self.counter.update({1: (0.5, 0.5)}, 2.0)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]['type'], 'enter')
        self.assertEqual(events[0]['region'], '门口')
        for step in range(3):
            self.assertEqual(self.counter.update({1: (0.5, 0.5)}, 3.0 + step), [])
        self.assertEqual(self.counter.counts(), {'门口': 1})

    def test_exit_carries_dwell_time(self):
        self.counter.update({1: (0.5, 0.5)}, 1.0)
        self.counter.update({1: (0.5, 0.5)}, 2.0)
        events = self.counter.update({1: (0.05, 0.05)}, 5.5)
        self.assertEqual(events[0]['type'], 'exit')
        self.assertAlmostEqual(events[0]['dwell_s'], 3.5, places=2)
        self.assertEqual(self.counter.counts(), {'门口': 0})

    def test_reenter_counts_again(self):
        for tick, position in enumerate([(0.5, 0.5), (0.5, 0.5), (0.02, 0.02), (0.5, 0.5), (0.5, 0.5)], start=1):
            self.counter.update({7: position}, float(tick))
        kinds = [event['type'] for event in self.counter.events]
        self.assertEqual(kinds, ['enter', 'exit', 'enter'])

    def test_disappearance_waits_for_grace(self):
        self.counter.update({3: (0.5, 0.5)}, 1.0)
        self.counter.update({3: (0.5, 0.5)}, 2.0)
        self.assertEqual(self.counter.update({}, 2.5), [])       # 还没到宽限时间
        events = self.counter.update({}, 3.6)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]['type'], 'exit')
        self.assertEqual(events[0].get('reason'), 'lost')

    def test_single_frame_blip_is_ignored(self):
        self.counter.update({9: (0.5, 0.5)}, 1.0)
        self.assertEqual(self.counter.update({9: (0.05, 0.05)}, 1.1), [])   # 只闪了一帧
        self.assertEqual(self.counter.counts(), {'门口': 0})
        self.assertEqual(self.counter.events, [])

    def test_two_regions_are_independent(self):
        far = Region('货架', [(0.0, 0.0), (0.15, 0.0), (0.15, 0.15), (0.0, 0.15)])
        counter = RoiCounter([SQUARE, far], min_frames=1, grace_seconds=1.0)
        counter.update({1: (0.5, 0.5), 2: (0.05, 0.05)}, 1.0)
        self.assertEqual(counter.counts(), {'门口': 1, '货架': 1})
        counter.update({1: (0.5, 0.5), 2: (0.05, 0.05)}, 2.0)
        self.assertEqual(counter.dwell('门口', 1), 1.0)
        self.assertEqual(counter.dwell('门口', 2), None)

    def test_summary_and_event_text(self):
        counter = RoiCounter([SQUARE], min_frames=1, grace_seconds=1.0)
        counter.update({1: (0.5, 0.5)}, 1.0)
        counter.update({1: (0.05, 0.05)}, 2.0)
        self.assertEqual(counter.summary(), '门口 0 人')
        text = counter.events_text()
        self.assertTrue(any('离开' in line and '停留' in line for line in text))
        self.assertEqual(RoiCounter([]).summary(), '无 ROI')

    def test_json_round_trip(self):
        counter = RoiCounter([SQUARE], min_frames=3, grace_seconds=0.5)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'roi.json'
            counter.save(path)
            loaded = RoiCounter.load(path)
            self.assertEqual(json.loads(path.read_text(encoding='utf-8'))['min_frames'], 3)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.min_frames, 3)
        self.assertEqual(len(loaded.regions), 1)
        self.assertTrue(loaded.regions[0].contains(0.5, 0.5))
        self.assertIsNone(RoiCounter.load(Path(folder) / 'missing.json'))


class PositionTests(unittest.TestCase):
    def test_uses_visible_hip_midpoint(self):
        pose = [[0.5, 0.5, 0.0, 0.9] for _ in range(33)]
        pose[23] = [0.4, 0.6, 0.0, 0.9]
        pose[24] = [0.6, 0.6, 0.0, 0.9]
        positions = people_positions([{'id': 1, 'pose33_model': pose}])
        self.assertAlmostEqual(positions[1][0], 0.5)
        self.assertAlmostEqual(positions[1][1], 0.6)

    def test_falls_back_to_confident_points_when_hips_hidden(self):
        pose = [[0.5, 0.5, 0.0, 0.9] for _ in range(33)]
        pose[23] = [0.4, 0.6, 0.0, 0.1]
        pose[24] = [0.6, 0.6, 0.0, 0.1]
        pose[11] = [0.4, 0.4, 0.0, 0.1]
        pose[12] = [0.6, 0.4, 0.0, 0.1]
        positions = people_positions([{'id': 2, 'pose33_model': pose}])
        self.assertIn(2, positions)
        self.assertAlmostEqual(positions[2][0], 0.5, places=3)

    def test_missing_id_or_short_pose_is_skipped(self):
        self.assertEqual(people_positions([{'pose33_model': [[0.5, 0.5, 0, 0.9]] * 33}]), {})
        self.assertEqual(people_positions([{'id': 3, 'pose33_model': [[0.5, 0.5, 0, 0.9]]}]), {})
        self.assertEqual(people_positions(None), {})


if __name__ == '__main__':
    unittest.main(verbosity=2)
