"""手势判定测试：用合成手部点集，确认规则真的按"哪几根手指伸直"走。"""
import unittest

from gesture import (FINGERS, THUMB, WRIST, classify, classify_hands, load_custom_gestures,
                     custom_gestures, summary)

# 手宽基准：腕(0.50,0.85) → 中指根(0.50,0.62)
WRIST_PT = (0.50, 0.85)
MCP_Y = 0.62
FINGER_X = {'index': 0.44, 'middle': 0.50, 'ring': 0.55, 'pinky': 0.60}


def finger_points(name, extended=True):
    x = FINGER_X[name]
    if extended:
        return [(x, MCP_Y), (x, 0.48), (x, 0.40), (x, 0.32)]
    return [(x, MCP_Y), (x, 0.55), (x, 0.58), (x, 0.63)]


def thumb_points(state='curl'):
    if state == 'extend':
        return [(0.44, 0.80), (0.40, 0.76), (0.35, 0.71), (0.30, 0.66)]
    if state == 'ok':
        # 拇指伸直，指尖搭在"弯曲的食指指尖"旁边，形成环（真实 OK 手势就是这样）
        return [(0.46, 0.78), (0.44, 0.74), (0.42, 0.70), (0.40, 0.66)]
    # 收拢：近节关节明显折回（屈曲角约 80°），握拳时拇指不会"伸直"
    return [(0.44, 0.80), (0.44, 0.75), (0.40, 0.72), (0.44, 0.68)]


def hand(extended=(), thumb='curl'):
    """extended 里列出伸直的手指名；其余弯曲。"""
    points = [None] * 21
    points[WRIST] = WRIST_PT
    for index, thumb_index in enumerate(THUMB):
        points[thumb_index] = thumb_points(thumb)[index]
    for name, triad in FINGERS.items():
        for index, point in zip(triad, finger_points(name, name in extended)):
            points[index] = point
    return points


class GestureTests(unittest.TestCase):
    def setUp(self):
        # 清掉自定义手势：本类测的是内置 8 种。自定义另有 CustomGestureTests。
        load_custom_gestures(path='/nonexistent/gestures.json')
        self.assertEqual(custom_gestures(), [], '内置测试前置：自定义手势必须为空')
    def test_fist(self):
        result = classify(hand(extended=(), thumb='curl'))
        self.assertTrue(result.certain, result.reason)
        self.assertEqual(result.code, 'fist')
        self.assertEqual(result.label, '握拳')
        self.assertEqual(sum(1 for key in FINGERS if result.fingers[key]), 0)

    def test_open_palm_needs_spread(self):
        result = classify(hand(extended=('index', 'middle', 'ring', 'pinky'), thumb='extend'))
        self.assertTrue(result.certain, result.reason)
        self.assertEqual(result.code, 'open')
        self.assertEqual(result.label, '张开')

    def test_four_without_thumb(self):
        result = classify(hand(extended=('index', 'middle', 'ring', 'pinky'), thumb='curl'))
        self.assertEqual(result.code, 'four', result.reason)

    def test_point(self):
        result = classify(hand(extended=('index',), thumb='curl'))
        self.assertEqual(result.code, 'point')
        self.assertEqual(result.label, '比一')

    def test_victory(self):
        result = classify(hand(extended=('index', 'middle'), thumb='curl'))
        self.assertEqual(result.code, 'victory')
        self.assertEqual(result.label, '比二')

    def test_three(self):
        result = classify(hand(extended=('index', 'middle', 'ring'), thumb='curl'))
        self.assertEqual(result.code, 'three')
        self.assertEqual(result.label, '比三')

    def test_ok_ring_with_other_fingers_up(self):
        result = classify(hand(extended=('middle', 'ring', 'pinky'), thumb='ok'))
        self.assertEqual(result.code, 'ok', result.reason)
        self.assertEqual(result.label, 'OK')

    def test_pinch_with_fingers_closed(self):
        result = classify(hand(extended=(), thumb='ok'))
        self.assertEqual(result.code, 'pinch', result.reason)

    def test_rotation_and_mirror_do_not_change_the_label(self):
        base = hand(extended=('index', 'middle'), thumb='curl')
        flipped = [(1.0 - x, y) for x, y in base]                       # 水平镜像
        upside = [(x, 1.0 - y) for x, y in base]                        # 上下翻转（等价 180°）
        self.assertEqual(classify(base).code, 'victory')
        self.assertEqual(classify(flipped).code, 'victory')
        self.assertEqual(classify(upside).code, 'victory')

    def test_scale_does_not_change_the_label(self):
        base = hand(extended=('index',), thumb='curl')
        big = [(x * 10.0, y * 10.0) for x, y in base]                   # 像素坐标量级
        self.assertEqual(classify(base).code, 'point')
        self.assertEqual(classify(big).code, 'point')

    def test_short_or_broken_input_is_unknown_not_a_guess(self):
        self.assertEqual(classify(None).code, 'unknown')
        self.assertEqual(classify([[0.1, 0.2]] * 5).code, 'unknown')
        broken = hand(extended=('index',))
        broken[10] = None
        self.assertEqual(classify(broken).code, 'unknown')
        self.assertIn('无法解析', classify(broken).reason)

    def test_degenerate_hand_is_rejected(self):
        result = classify([[0.5, 0.5]] * 21)
        self.assertEqual(result.code, 'unknown')
        self.assertIn('退化', result.reason)

    def test_hand_keypoint_dicts_are_accepted(self):
        points = [{'x': x, 'y': y} for x, y in hand(extended=('index', 'middle'))]
        self.assertEqual(classify(points).code, 'victory')

    def test_classify_hands_and_summary(self):
        hands = [dict(part='left', points=hand(extended=('index', 'middle'))),
                 dict(part='right', points=hand(extended=()))]
        result = classify_hands(hands)
        self.assertEqual(set(result), {'left', 'right'})
        self.assertEqual(result['left'].code, 'victory')
        self.assertEqual(result['right'].code, 'fist')
        self.assertEqual(summary(result), '左手 比二 / 右手 握拳')
        self.assertEqual(summary({}), '未检出')

    def test_borderline_finger_is_reported_not_guessed(self):
        points = hand(extended=('index', 'middle'))
        # 把中指的指尖拉回到"比值 ≈1.1"的边界上
        points[12] = (0.50, 0.44)
        result = classify(points)
        self.assertFalse(result.certain)
        self.assertIn('边界', result.reason)


if __name__ == '__main__':
    unittest.main(verbosity=2)


class CustomGestureTests(unittest.TestCase):
    """自定义手势（config/gestures.json）：优先于内置，内置兜底。"""

    CONFIG = [
        {"name": "thumbs_up", "label": "点赞",
         "fingers": {"thumb": True, "index": False, "middle": False, "ring": False, "pinky": False},
         "confidence": 0.82},
        {"name": "point_up", "label": "指向",
         "fingers": {"index": True, "middle": False, "ring": False, "pinky": False, "thumb": "any"},
         "confidence": 0.80},
    ]

    def setUp(self):
        import json, tempfile, os
        fd, self.path = tempfile.mkstemp(suffix='.json')
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            json.dump(self.CONFIG, handle, ensure_ascii=False)
        load_custom_gestures(path=self.path)

    def tearDown(self):
        import os
        try:
            os.unlink(self.path)
        except OSError:
            pass
        load_custom_gestures(path='/nonexistent/gestures.json')

    def test_custom_loaded(self):
        self.assertEqual(len(custom_gestures()), 2)

    def test_custom_thumbs_up_wins_over_builtin(self):
        points = hand(extended=(), thumb='extend')
        result = classify(points)
        self.assertEqual(result.code, 'thumbs_up')
        self.assertEqual(result.label, '点赞')
        self.assertTrue(result.certain)

    def test_custom_point_wins(self):
        points = hand(extended=('index',), thumb='curl')
        result = classify(points)
        self.assertEqual(result.code, 'point_up')

    def test_builtin_still_works_when_no_custom_match(self):
        # 五指全开：自定义里没有对应项 -> 回落到内置 open
        points = hand(extended=('index', 'middle', 'ring', 'pinky'), thumb='extend')
        result = classify(points)
        self.assertEqual(result.code, 'open')

    def test_bad_config_does_not_crash(self):
        import json, tempfile, os
        fd, path = tempfile.mkstemp(suffix='.json')
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            handle.write('{ this is not json')
        loaded, err = load_custom_gestures(path=path)
        self.assertEqual(loaded, [])
        self.assertIsNotNone(err)
        # 配置坏了也得能正常识别内置手势
        points = hand(extended=(), thumb='curl')
        self.assertEqual(classify(points).code, 'fist')
        try:
            os.unlink(path)
        except OSError:
            pass


if __name__ == '__main__':
    unittest.main()
