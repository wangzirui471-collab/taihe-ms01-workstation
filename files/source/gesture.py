"""静态手势识别：只用已有的 21 点手部关键点，不引入新模型。

为什么用几何规则而不是再训一个分类器：现场只有一块 AMD 核显，人体模型已经占了
58–90 ms/帧；手势若再挂一个 CNN，帧率会掉到不可用。21 点已经算出来了，用它判断
"哪几根手指伸直"几乎不花时间。

判定只用**距离比**与**夹角**，所以对整体旋转（界面里的 180° 翻转）、镜像、缩放都
不敏感 —— 这一点比"按 y 坐标猜手势"可靠得多，也是这里唯一敢承诺的鲁棒性。

诚实边界：
* 只有 2D 点（z 是模型相对值，不是真实深度），所以不判断"手指朝向摄像头"这类三维姿态。
* 低置信度时返回 code='unknown' 并说明哪几根手指在边界上，不硬猜。
* 不做"竖中指"之类的识别：演示软件不需要，误判代价高。
"""
from dataclasses import dataclass, field
import math

WRIST = 0
THUMB = (1, 2, 3, 4)
FINGERS = {
    'index': (5, 6, 7, 8),
    'middle': (9, 10, 11, 12),
    'ring': (13, 14, 15, 16),
    'pinky': (17, 18, 19, 20),
}
FINGER_NAMES = {'thumb': '拇指', 'index': '食指', 'middle': '中指', 'ring': '无名指', 'pinky': '小指'}

# ---- 自定义手势（config/gestures.json）----------------------------------
# 现场常有"比个赞""指向"这类本项目没有的手势。与其改代码，不如给一份 JSON：
#   [{"name":"thumbs_up","label":"点赞","fingers":{"thumb":true,"index":false,
#     "middle":false,"ring":false,"pinky":false},"confidence":0.82}]
# fingers 里 true=必须伸直 / false=必须弯曲 / "any"=不限。缺省的键按 "any"。
# 文件不存在或解析失败就退回内置 8 种，绝不因为配置写错把手势识别搞挂。
_CUSTOM = None
_CUSTOM_LOADED = False


def load_custom_gestures(path=None):
    """读 config/gestures.json。返回 (list, error)；文件不存在返回 ([], None)。"""
    import json
    global _CUSTOM, _CUSTOM_LOADED
    if path is None:
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            '..', 'config', 'gestures.json')
    try:
        with open(path, encoding='utf-8') as handle:
            data = json.load(handle)
        if not isinstance(data, list):
            return [], 'gestures.json 顶层必须是数组'
        out = []
        for item in data:
            if not isinstance(item, dict):
                continue
            fingers = item.get('fingers') or {}
            out.append(dict(
                name=str(item.get('name', 'custom')),
                label=str(item.get('label', item.get('name', 'custom'))),
                fingers={k: fingers.get(k, 'any') for k in ('thumb', 'index', 'middle', 'ring', 'pinky')},
                pinch_max=float(item.get('pinch_max', 1e9)),
                spread_min=float(item.get('spread_min', -1e9)),
                confidence=float(item.get('confidence', 0.8)),
            ))
        _CUSTOM, _CUSTOM_LOADED = out, True
        return out, None
    except FileNotFoundError:
        _CUSTOM, _CUSTOM_LOADED = [], True
        return [], None
    except Exception as error:
        _CUSTOM, _CUSTOM_LOADED = [], True
        return [], str(error)


def custom_gestures():
    global _CUSTOM_LOADED
    if not _CUSTOM_LOADED:
        load_custom_gestures()
    return _CUSTOM or []

# 伸直判据：腕-尖 距离必须明显大于 腕-近节 距离，且近节关节接近一条直线。
EXTEND_RATIO = 1.12
EXTEND_ANGLE = 150.0
BORDERLINE_RATIO = (1.04, 1.22)     # 落在这个区间就认为"在边界上"，不硬判


@dataclass
class Gesture:
    code: str = 'unknown'
    label: str = '不确定'
    certain: bool = False
    confidence: float = 0.0
    fingers: dict = field(default_factory=dict)
    reason: str = ''

    def describe(self):
        return f'{self.label}' + ('' if self.certain else '（不确定）')


def _xy(point):
    """接受 [x, y, ...] / {'x':..,'y':..} / 带 .x .y 的对象。"""
    if point is None:
        return None
    if isinstance(point, dict):
        try:
            return float(point['x']), float(point['y'])
        except (KeyError, TypeError, ValueError):
            return None
    try:
        return float(point[0]), float(point[1])
    except (IndexError, TypeError, ValueError):
        x = getattr(point, 'x', None)
        y = getattr(point, 'y', None)
        if x is None or y is None:
            return None
        return float(x), float(y)


def _dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _angle(a, b, c):
    first = (a[0] - b[0], a[1] - b[1])
    second = (c[0] - b[0], c[1] - b[1])
    norm = math.hypot(*first) * math.hypot(*second)
    if not norm:
        return None
    cosine = (first[0] * second[0] + first[1] * second[1]) / norm
    return math.degrees(math.acos(max(-1.0, min(1.0, cosine))))


def _finger_state(points, triad):
    """(mcp, pip, dip, tip) → (是否伸直, 腕-尖/腕-近节 比值)。用比值判断，抗缩放。"""
    mcp, pip, dip, tip = triad
    wrist = points[WRIST]
    ratio = _dist(wrist, points[tip]) / max(1e-6, _dist(wrist, points[pip]))
    bend = _angle(points[mcp], points[pip], points[tip])
    if bend is None:
        return None, ratio
    return ratio >= EXTEND_RATIO and bend >= EXTEND_ANGLE, ratio


def _thumb_state(points, hand_scale):
    """拇指判两件事：**伸直**（指间关节接近一条线）与**外展**（指尖离食指根多远）。

    两者不能混：做 OK 手势时拇指是伸直的，但指尖故意收到食指旁，用"离食指根的距离"
    当伸直判据会把 OK 判成握拳（第一版就踩了这个坑）。
    """
    cmc, mcp, ip, tip = THUMB
    spread = _dist(points[tip], points[FINGERS['index'][0]]) / max(1e-6, hand_scale)
    bend = _angle(points[mcp], points[ip], points[tip])
    if bend is None:
        return None, spread
    return bend >= 135.0, spread


def make_custom(custom, fingers, pinch, spread):
    return Gesture(code=custom['name'], label=custom['label'], certain=True,
                   confidence=round(custom['confidence'], 2), fingers=dict(fingers),
                   reason=f'自定义手势 {custom["label"]}：手指状态与配置一致'
                          f'（指尖距 {pinch:.2f} 手宽）')


def classify(points):
    """points：21 个点（归一化或像素都行，内部只用比值）。"""
    if points is None or len(points) < 21:
        return Gesture(reason=f'手部关键点不足 21 个（收到 {0 if points is None else len(points)} 个）')
    frames = [_xy(item) for item in points]
    if any(item is None for item in frames[:21]):
        return Gesture(reason='手部关键点里有无法解析的坐标')
    frames = frames[:21]
    hand_scale = _dist(frames[WRIST], frames[FINGERS['middle'][0]])
    if hand_scale < 1e-6:
        return Gesture(reason='手部关键点退化（腕与中指根重合）')

    fingers = {}
    borderline = []
    for name, triad in FINGERS.items():
        state, ratio = _finger_state(frames, triad)
        if state is None:
            return Gesture(reason=f'{FINGER_NAMES[name]}弯曲角度无法计算')
        fingers[name] = state
        low, high = BORDERLINE_RATIO
        if low <= ratio <= high:
            borderline.append(FINGER_NAMES[name])
    thumb_straight, thumb_spread = _thumb_state(frames, hand_scale)
    fingers['thumb'] = bool(thumb_straight)

    spread = _dist(frames[FINGERS['index'][3]], frames[FINGERS['pinky'][3]]) / hand_scale
    pinch = _dist(frames[THUMB[3]], frames[FINGERS['index'][3]]) / hand_scale

    up = [name for name in ('index', 'middle', 'ring', 'pinky') if fingers[name]]
    count = len(up)

    # 先试自定义手势：命中就直接返回，不走内置规则。
    # 自定义里 finger 用 true/false/'any'，pinch_max/spread_min 可选做额外约束。
    for custom in custom_gestures():
        want = custom['fingers']
        if any(want[k] != 'any' and bool(fingers[k]) != (want[k] is True) for k in want):
            continue
        if pinch > custom['pinch_max']:
            continue
        if spread < custom['spread_min']:
            continue
        if borderline:
            continue
        return make_custom(custom, fingers, pinch, spread)

    up = [name for name in ('index', 'middle', 'ring', 'pinky') if fingers[name]]
    count = len(up)
    codes = {
        'fist': '握拳', 'open': '张开', 'point': '比一', 'victory': '比二',
        'three': '比三', 'four': '比四', 'ok': 'OK', 'pinch': '捏取',
    }

    def make(code, confidence, reason):
        certain = confidence >= 0.7 and not borderline
        return Gesture(code=code if certain else 'unknown',
                       label=codes[code] if certain else '不确定',
                       certain=certain, confidence=round(confidence, 2),
                       fingers=dict(fingers),
                       reason=reason + (f'；{"、".join(borderline)}在伸直/弯曲边界上' if borderline else ''))

    # 拇指与食指指尖贴近：OK / 捏取，靠其余手指区分。
    # 必须同时要求"拇指伸直"：握拳时拇指压在食指上，指尖距离一样近，
    # 单看距离会把握拳判成捏取（第一版就踩了这个坑）。
    if pinch <= 0.45 and fingers['thumb'] and count >= 2:
        return make('ok', 0.86, f'拇指与食指指尖相距 {pinch:.2f} 手宽，其余 {count} 指伸直')
    if pinch <= 0.45 and fingers['thumb'] and count <= 1:
        return make('pinch', 0.78, f'拇指与食指成环（{pinch:.2f} 手宽），其余手指收拢')

    if count == 0:
        if not thumb_spread:
            return make('fist', 0.88, '四指全部收回，拇指也收拢')
        return make('fist', 0.72, '四指全部收回，仅拇指外展')
    if count == 4:
        if fingers['thumb'] and spread >= 0.55:
            return make('open', 0.9, f'五指全部伸直且张开（指尖跨度 {spread:.2f} 手宽）')
        return make('four', 0.76, '四指伸直、拇指收拢，指间未完全张开')
    if count == 1 and up == ['index']:
        return make('point', 0.9, '仅食指伸直')
    if count == 2 and up == ['index', 'middle']:
        return make('victory', 0.9, '食指与中指伸直，其余两指收回')
    if count == 3 and up == ['index', 'middle', 'ring']:
        return make('three', 0.82, '食指、中指、无名指伸直')
    extended = '、'.join(FINGER_NAMES[name] for name in up)
    return Gesture(fingers=dict(fingers), confidence=0.3,
                   reason=f'不构成已知静态手势：伸直的是 {extended}'
                          + ('；拇指也伸直' if fingers['thumb'] else ''))


def classify_hands(hands):
    """对 keypoints 里的 hands21 批量判定，返回 {part: Gesture}。"""
    result = {}
    for hand in hands or []:
        part = hand.get('part', 'unknown')
        result[part] = classify(hand.get('points'))
    return result


def summary(gestures):
    """给界面/日志的一行字，例如 '左手 比二 / 右手 握拳'。"""
    if not gestures:
        return '未检出'
    parts = {'left': '左手', 'right': '右手'}
    items = [f'{parts.get(part, part)} {gesture.describe()}' for part, gesture in gestures.items()]
    return ' / '.join(items)
