"""两点距离与关节角度：先算清楚"能不能算"，再算数字。

厂商 SDK **不给相机内参**（没有 fx/fy/cx/cy，也没有 FOV）。这意味着仅凭像素坐标
和深度，无法把"两个点差 150 像素"换算成米 —— 那需要焦距。所以这里的规则是：

* 没有内参：给得出**沿光轴的深度差**（两点 z 相减，真值）和**像素距离**，
  三维距离明确返回 None 并写明原因。
* 有内参：反投影到相机坐标再算欧氏距离，误差只来自深度精度和内参标定。
* 关节角同理：没有内参时只能给**图像平面角**（会随视角变化），必须标注口径。

内参从哪来：`Intrinsics.from_known_width()` —— 把一块已知宽度 W 的平板垂直放在
已知距离 Z，量出它在画面里的像素宽 w，则 fx = w·Z/W（假设方形像素、fy=fx）。
主点按画面中心估计（这是假设，不是厂商标定，会写进 source 字段）。

结果里每个量都带 `method` 与 `notes`，界面只许按 method 决定怎么写单位，
不许把 image-plane 角说成解剖角，也不许把轴向差说成两点距离。
"""
from dataclasses import dataclass, field
import json
import math

NO_INTRINSICS = 'intrinsics_missing'


@dataclass(frozen=True)
class Intrinsics:
    """针孔模型内参。cx/cy 默认取画面中心，source 记录它到底怎么来的。"""
    fx: float
    fy: float
    cx: float
    cy: float
    width: int = 640
    height: int = 480
    source: str = 'unknown'

    def usable(self):
        return (math.isfinite(self.fx) and math.isfinite(self.fy)
                and self.fx > 1 and self.fy > 1)

    @classmethod
    def from_known_width(cls, width_m, distance_m, pixel_width, image_width=640,
                         image_height=480, principal=None):
        """已知宽度标定：fx = 像素宽 × 距离 / 真实宽。"""
        for name, value in (('width_m', width_m), ('distance_m', distance_m),
                            ('pixel_width', pixel_width)):
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f'{name} must be positive and finite')
        fx = pixel_width * distance_m / width_m
        cx, cy = (image_width / 2.0, image_height / 2.0) if principal is None else principal
        return cls(fx=fx, fy=fx, cx=float(cx), cy=float(cy), width=int(image_width),
                   height=int(image_height), source='known_width')

    def to_dict(self):
        return dict(fx=self.fx, fy=self.fy, cx=self.cx, cy=self.cy, width=self.width,
                    height=self.height, source=self.source)

    @classmethod
    def from_dict(cls, data):
        if not data:
            return None
        try:
            intrinsics = cls(fx=float(data['fx']), fy=float(data['fy']),
                             cx=float(data['cx']), cy=float(data['cy']),
                             width=int(data.get('width', 640)), height=int(data.get('height', 480)),
                             source=str(data.get('source', 'unknown')))
        except (KeyError, TypeError, ValueError):
            return None
        return intrinsics if intrinsics.usable() else None

    @classmethod
    def load(cls, path):
        try:
            with open(path, 'r', encoding='utf-8') as handle:
                return cls.from_dict(json.load(handle))
        except (OSError, ValueError):
            return None

    def save(self, path):
        with open(path, 'w', encoding='utf-8') as handle:
            json.dump(self.to_dict(), handle, ensure_ascii=False, indent=2)
        return path

    def describe(self):
        return (f'fx={self.fx:.1f}px fy={self.fy:.1f}px 主点=({self.cx:.0f},{self.cy:.0f})'
                f' 来源={self.source}')


@dataclass
class Point:
    """一个测量点：像素坐标 + 可选深度（米）。缺失就是缺失，不补 0。"""
    u: float
    v: float
    z_m: float = None
    name: str = ''

    def has_depth(self):
        return self.z_m is not None and math.isfinite(self.z_m) and self.z_m > 0


def _clean(value, digits=3):
    return None if value is None else round(value, digits)


def back_project(point, intrinsics):
    """(u, v, z) → 相机坐标系 (X, Y, Z)，单位米。"""
    if intrinsics is None or not intrinsics.usable() or not point.has_depth():
        return None
    x = (point.u - intrinsics.cx) * point.z_m / intrinsics.fx
    y = (point.v - intrinsics.cy) * point.z_m / intrinsics.fy
    return (x, y, point.z_m)


def measure_pair(first, second, intrinsics=None):
    """两点测量。返回的每个量都说明自己是怎么算出来的。"""
    result = dict(pixel_distance_px=_clean(math.hypot(second.u - first.u, second.v - first.v), 1),
                  axial_delta_m=None, distance_m=None, method=None, notes=[])
    depths = first.has_depth() and second.has_depth()
    if depths:
        result['axial_delta_m'] = _clean(abs(first.z_m - second.z_m))
    if not depths:
        result['method'] = 'pixel_only'
        result['notes'].append('两点深度不完整，只能给像素距离')
        return result
    if intrinsics is None or not intrinsics.usable():
        result['method'] = 'axial_only'
        result['notes'].append('没有相机内参：单位换算缺焦距，只给沿光轴的深度差；'
                              '标定页用"已知宽度"标一次即可得到三维距离')
        return result
    a = back_project(first, intrinsics)
    b = back_project(second, intrinsics)
    if a is None or b is None:
        result['method'] = 'axial_only'
        result['notes'].append('反投影失败，退回轴向深度差')
        return result
    result['distance_m'] = _clean(math.dist(a, b))
    result['method'] = 'back_projection'
    if intrinsics.source != 'firmware':
        result['notes'].append('内参来自已知宽度标定（主点按画面中心估计），非厂商标定值')
    return result


def joint_angle(first, vertex, third, intrinsics=None):
    """以 vertex 为顶点的三点夹角。没有内参时是图像平面角，会随视角变化。"""
    result = dict(angle_deg=None, plane=None, method=None, notes=[])
    flat = _angle_between((first.u - vertex.u, first.v - vertex.v),
                          (third.u - vertex.u, third.v - vertex.v))
    result['plane'] = 'image'
    result['method'] = 'image_plane'
    if flat is not None:
        result['angle_deg'] = _clean(flat, 1)
    result['notes'].append('图像平面角：等于把三维夹角投影到画面，视角越斜偏差越大')
    if intrinsics is None or not intrinsics.usable():
        result['notes'].append('没有相机内参，无法换算成三维夹角')
        return result
    points = [back_project(item, intrinsics) for item in (first, vertex, third)]
    if any(item is None for item in points):
        result['notes'].append('三点深度不完整，保持图像平面角')
        return result
    a, b, c = points
    space = _angle_between((a[0] - b[0], a[1] - b[1], a[2] - b[2]),
                           (c[0] - b[0], c[1] - b[1], c[2] - b[2]))
    if space is None:
        result['notes'].append('三维向量退化，保持图像平面角')
        return result
    result['angle_deg'] = _clean(space, 1)
    result['plane'] = '3d'
    result['method'] = 'back_projection'
    return result


def _angle_between(first, second):
    norm = math.hypot(*first) * math.hypot(*second)
    if not norm:
        return None
    cosine = sum(a * b for a, b in zip(first, second)) / norm
    return math.degrees(math.acos(max(-1.0, min(1.0, cosine))))


# 常用三点角：关节名 → (近端, 顶点, 远端)，索引按 MediaPipe 33 点
JOINT_TRIPLETS = {
    '左肘': (11, 13, 15), '右肘': (12, 14, 16),
    '左肩': (23, 11, 13), '右肩': (24, 12, 14),
    '左髋': (11, 23, 25), '右髋': (12, 24, 26),
    '左膝': (23, 25, 27), '右膝': (24, 26, 28),
    '左踝': (25, 27, 31), '右踝': (26, 28, 32),
}

JOINT_NAMES = ['鼻', '左眼内', '左眼', '左眼外', '右眼内', '右眼', '右眼外', '左耳', '右耳',
               '嘴左', '嘴右', '左肩', '右肩', '左肘', '右肘', '左腕', '右腕', '左小指',
               '右小指', '左食指', '右食指', '左拇指', '右拇指', '左髋', '右髋', '左膝',
               '右膝', '左踝', '右踝', '左脚跟', '右脚跟', '左脚尖', '右脚尖']


def points_from_keypoints(person, ranges=None, width=640, height=480):
    """把一个人的 33 点（归一化）+ 距离数组转成测量点。

    ranges 里 invalid 的点不带深度 —— 界面据此写"无深度"，不是写 0。
    """
    points = []
    pose = person.get('pose33_model') or person.get('pose33') or []
    for index in range(33):
        try:
            item = pose[index]
            u = float(item[0]) * width
            v = float(item[1]) * height
        except (IndexError, TypeError, ValueError):
            points.append(None)
            continue
        z_m = None
        if ranges is not None:
            try:
                entry = ranges[index]
                if isinstance(entry, dict):
                    if entry.get('valid'):
                        meters = entry.get('meters')
                        if meters is None and entry.get('raw_value') is not None:
                            meters = entry['raw_value']
                        z_m = float(meters) if meters is not None else None
                elif entry not in (None, 0, 0.0):
                    z_m = float(entry)
            except (IndexError, TypeError, ValueError):
                z_m = None
        points.append(Point(u=u, v=v, z_m=z_m, name=JOINT_NAMES[index]))
    return points


def joint_angles(points, intrinsics=None):
    """按 JOINT_TRIPLETS 批量算关节角，缺点的关节直接跳过（不猜）。"""
    result = {}
    for name, (a, b, c) in JOINT_TRIPLETS.items():
        try:
            first, vertex, third = points[a], points[b], points[c]
        except IndexError:
            continue
        if first is None or vertex is None or third is None:
            continue
        result[name] = joint_angle(first, vertex, third, intrinsics)
    return result


def measurement_text(result, verified=True):
    """给界面用的一句话。未标定的深度会带 * —— 和关节表的规则一致。"""
    if result.get('distance_m') is not None:
        text = f"{result['distance_m'] * 100:.1f} cm"
        return text if verified else text + '*'
    if result.get('axial_delta_m') is not None:
        text = f"轴向差 {result['axial_delta_m'] * 100:.1f} cm"
        return text if verified else text + '*'
    return f"像素距 {result.get('pixel_distance_px', 0):.0f} px"


def angle_text(result, verified=True):
    if result.get('angle_deg') is None:
        return '—'
    suffix = '' if result.get('plane') == '3d' else '（平面）'
    text = f"{result['angle_deg']:.0f}°{suffix}"
    if not verified:
        text += '*'
    return text
