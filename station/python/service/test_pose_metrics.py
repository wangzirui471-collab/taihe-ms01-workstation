"""两点距离/关节角的往返测试：没有内参时必须给"轴向差 + 像素距"，不许编三维距离。"""
import json
import math
import tempfile
import unittest
from pathlib import Path

from pose_metrics import (Intrinsics, Point, angle_text, joint_angle, joint_angles, measure_pair,
                          measurement_text, points_from_keypoints)


class IntrinsicsTests(unittest.TestCase):
    def test_known_width_gives_focal_length(self):
        # 30cm 宽的板，放在 1.5m 处，占 300 像素 → fx = 300*1.5/0.3 = 1500
        intrinsics = Intrinsics.from_known_width(0.30, 1.5, 300, 640, 480)
        self.assertAlmostEqual(intrinsics.fx, 1500.0)
        self.assertAlmostEqual(intrinsics.fy, 1500.0)
        self.assertAlmostEqual(intrinsics.cx, 320.0)
        self.assertAlmostEqual(intrinsics.cy, 240.0)
        self.assertEqual(intrinsics.source, 'known_width')
        self.assertTrue(intrinsics.usable())

    def test_rejects_nonsense_calibration(self):
        for args in ((0, 1.5, 300), (0.3, 0, 300), (0.3, 1.5, 0), (float('inf'), 1.5, 300)):
            with self.assertRaises(ValueError):
                Intrinsics.from_known_width(*args)

    def test_round_trip_through_json(self):
        intrinsics = Intrinsics.from_known_width(0.30, 1.5, 300)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'intrinsics.json'
            intrinsics.save(path)
            loaded = Intrinsics.load(path)
        self.assertIsNotNone(loaded)
        self.assertAlmostEqual(loaded.fx, intrinsics.fx)
        self.assertEqual(loaded.source, 'known_width')

    def test_broken_or_missing_file_is_none(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'intrinsics.json'
            path.write_text('{ bad json', encoding='utf-8')
            self.assertIsNone(Intrinsics.load(path))
            self.assertIsNone(Intrinsics.load(Path(folder) / 'nothing.json'))
            self.assertIsNone(Intrinsics.from_dict({'fx': 0}))


class PairTests(unittest.TestCase):
    def setUp(self):
        self.intrinsics = Intrinsics.from_known_width(0.30, 1.5, 300)   # fx = 1500

    def test_without_intrinsics_only_axial_delta_is_reported(self):
        first = Point(200, 240, 1.50)
        second = Point(350, 240, 1.20)
        result = measure_pair(first, second, None)
        self.assertEqual(result['method'], 'axial_only')
        self.assertIsNone(result['distance_m'])
        self.assertAlmostEqual(result['axial_delta_m'], 0.3)
        self.assertAlmostEqual(result['pixel_distance_px'], 150.0)
        self.assertTrue(any('内参' in note for note in result['notes']))

    def test_with_intrinsics_gives_true_distance(self):
        # 150 px 横向差，深度 1.5m，fx=1500 → 横向 0.15 m
        first = Point(245, 240, 1.50)
        second = Point(395, 240, 1.50)
        result = measure_pair(first, second, self.intrinsics)
        self.assertEqual(result['method'], 'back_projection')
        self.assertAlmostEqual(result['distance_m'], 0.15, places=3)
        self.assertAlmostEqual(result['axial_delta_m'], 0.0)
        self.assertTrue(any('已知宽度' in note for note in result['notes']))

    def test_distance_grows_with_depth_gap(self):
        first = Point(320, 240, 1.0)
        second = Point(320, 240, 2.0)   # 光轴正上方的两点，横向差为 0
        result = measure_pair(first, second, self.intrinsics)
        self.assertAlmostEqual(result['distance_m'], 1.0, places=3)

    def test_missing_depth_falls_back_to_pixels_with_reason(self):
        result = measure_pair(Point(100, 100, None), Point(200, 100, 1.2), self.intrinsics)
        self.assertEqual(result['method'], 'pixel_only')
        self.assertIsNone(result['distance_m'])
        self.assertIsNone(result['axial_delta_m'])
        self.assertAlmostEqual(result['pixel_distance_px'], 100.0)
        self.assertIn('像素距离', ' '.join(result['notes']))

    def test_zero_depth_is_not_a_measurement(self):
        self.assertFalse(Point(1, 1, 0).has_depth())
        self.assertFalse(Point(1, 1, float('nan')).has_depth())
        self.assertFalse(Point(1, 1, -2).has_depth())
        self.assertTrue(Point(1, 1, 1.2).has_depth())

    def test_text_keeps_the_star_rule(self):
        result = measure_pair(Point(245, 240, 1.5), Point(395, 240, 1.5), self.intrinsics)
        self.assertEqual(measurement_text(result, verified=True), '15.0 cm')
        self.assertEqual(measurement_text(result, verified=False), '15.0 cm*')
        axial = measure_pair(Point(100, 100, 1.5), Point(100, 100, 1.2), None)
        self.assertEqual(measurement_text(axial, verified=False), '轴向差 30.0 cm*')
        pixels = measure_pair(Point(0, 0, None), Point(30, 40, None), None)
        self.assertEqual(measurement_text(pixels), '像素距 50 px')


class AngleTests(unittest.TestCase):
    def test_image_plane_right_angle(self):
        vertex = Point(100, 100, None)
        result = joint_angle(Point(100, 200, None), vertex, Point(200, 100, None))
        self.assertAlmostEqual(result['angle_deg'], 90.0, places=1)
        self.assertEqual(result['plane'], 'image')
        self.assertEqual(result['method'], 'image_plane')
        self.assertTrue(any('图像平面角' in note for note in result['notes']))

    def test_3d_angle_needs_intrinsics_and_depth(self):
        intrinsics = Intrinsics.from_known_width(0.30, 1.5, 300)   # fx = fy = 1500
        vertex = Point(320, 240, 1.5)          # 光轴上 → (0, 0, 1.5)
        right = Point(470, 240, 1.5)           # x = 150*1.5/1500 = 0.15
        down = Point(320, 390, 1.5)            # y = 150*1.5/1500 = 0.15
        result = joint_angle(right, vertex, down, intrinsics)
        self.assertEqual(result['plane'], '3d')
        self.assertAlmostEqual(result['angle_deg'], 90.0, places=1)
        without = joint_angle(right, vertex, down, None)
        self.assertEqual(without['plane'], 'image')
        self.assertAlmostEqual(without['angle_deg'], 90.0, places=1)

    def test_degenerate_vectors_do_not_raise(self):
        same = Point(10, 10, 1.0)
        result = joint_angle(same, same, same)
        self.assertIsNone(result['angle_deg'])
        self.assertEqual(angle_text(result), '—')

    def test_angle_text_marks_plane(self):
        plane = joint_angle(Point(100, 200, None), Point(100, 100, None), Point(200, 100, None))
        self.assertEqual(angle_text(plane), '90°（平面）')
        intrinsics = Intrinsics.from_known_width(0.30, 1.5, 300)
        space = joint_angle(Point(470, 240, 1.5), Point(320, 240, 1.5), Point(320, 390, 1.5), intrinsics)
        self.assertEqual(angle_text(space), '90°')


class KeypointAdapterTests(unittest.TestCase):
    def test_points_follow_normalised_coordinates_and_ranges(self):
        pose = [[0.5, 0.5, 0.0, 0.9]] * 33
        person = {'pose33_model': pose}
        ranges = [dict(valid=False, meters=None, raw_value=None) for _ in range(33)]
        ranges[13] = dict(valid=True, meters=1.62, raw_value=1620)
        ranges[15] = dict(valid=True, raw_value=1.44)      # 只有原始值
        points = points_from_keypoints(person, ranges)
        self.assertAlmostEqual(points[0].u, 320.0)
        self.assertAlmostEqual(points[0].v, 240.0)
        self.assertFalse(points[0].has_depth())
        self.assertTrue(points[13].has_depth())
        self.assertAlmostEqual(points[13].z_m, 1.62)
        self.assertAlmostEqual(points[15].z_m, 1.44)
        self.assertEqual(points[13].name, '左肘')

    def test_short_pose_does_not_crash(self):
        points = points_from_keypoints({'pose33_model': [[0.1, 0.2]]})
        self.assertEqual(len(points), 33)
        self.assertIsNone(points[14])

    def test_joint_angles_skip_incomplete_joints(self):
        pose = [[0.5, 0.5, 0.0, 0.9]] * 33
        points = points_from_keypoints({'pose33_model': pose})
        angles = joint_angles(points)
        # 33 点全重合 → 向量退化为 0，角度必须是 None 而不是 0° 或 180°
        self.assertIn('左肘', angles)
        self.assertIsNone(angles['左肘']['angle_deg'])
        points[14] = None
        angles = joint_angles(points)
        self.assertNotIn('右肘', angles)


if __name__ == '__main__':
    unittest.main(verbosity=2)
