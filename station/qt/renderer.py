"""Qt 17点霓虹立体骨骼绘制、全息黑底舞台、关节点脉冲高亮、ROI 编辑与动态光学取景框。"""

import math
from PyQt5 import QtCore as C, QtGui as G, QtWidgets as W


BODY17_NAMES = (
    "鼻尖", "左眼", "右眼", "左耳", "右耳",
    "左肩", "右肩", "左肘", "右肘", "左腕", "右腕",
    "左髋", "右髋", "左膝", "右膝", "左踝", "右踝",
)

BODY17_NAMES_EN = (
    "Nose", "L-Eye", "R-Eye", "L-Ear", "R-Ear",
    "L-Shoulder", "R-Shoulder", "L-Elbow", "R-Elbow", "L-Wrist", "R-Wrist",
    "L-Hip", "R-Hip", "L-Knee", "R-Knee", "L-Ankle", "R-Ankle",
)

# MediaPipe 33 点到 COCO 17 点下标映射
BODY17_FROM_33 = (0, 2, 5, 7, 8, 11, 12, 13, 14, 15, 16, 23, 24, 25, 26, 27, 28)

BODY17_EDGES = (
    (0, 1), (0, 2), (1, 3), (2, 4),
    (5, 6), (5, 11), (6, 12), (11, 12),
    (5, 7), (7, 9), (6, 8), (8, 10),
    (11, 13), (13, 15), (12, 14), (14, 16),
)

BODY26_NAMES = BODY17_NAMES + (
    "头部", "颈部", "骨盆",
    "左大趾", "右大趾", "左小趾", "右小趾", "左脚跟", "右脚跟",
)

BODY26_NAMES_EN = BODY17_NAMES_EN + (
    "Head", "Neck", "Pelvis",
    "L-BigToe", "R-BigToe", "L-SmallToe", "R-SmallToe", "L-Heel", "R-Heel",
)

# 屏蔽 0–4 五官点，只保留 17 头部点与 20 个躯干/四肢/脚部点（共 21 点，按自上而下顺序展示）
BODY26_DISPLAY_INDICES = (
    17, 18,
    5, 6, 7, 8, 9, 10,
    19, 11, 12,
    13, 14, 15, 16,
    20, 21, 22, 23, 24, 25,
)

BODY26_EDGES = (
    (17, 18), (18, 19), (5, 18), (6, 18), (11, 19), (12, 19),
    (5, 6), (5, 11), (6, 12), (11, 12),
    (5, 7), (7, 9), (6, 8), (8, 10),
    (11, 13), (13, 15), (12, 14), (14, 16),
    (15, 20), (15, 22), (15, 24), (20, 22), (24, 20),
    (16, 21), (16, 23), (16, 25), (21, 23), (25, 21),
)

_LEFT_INDICES = frozenset((1, 3, 5, 7, 9, 11, 13, 15, 20, 22, 24))
_RIGHT_INDICES = frozenset((2, 4, 6, 8, 10, 12, 14, 16, 21, 23, 25))
_AXIS26_INDICES = frozenset((17, 18, 19))
_FOOT26_INDICES = frozenset((20, 21, 22, 23, 24, 25))

HAND_EDGES = (
    (0, 1), (1, 2), (2, 3), (3, 4),
    (0, 5), (5, 6), (6, 7), (7, 8),
    (5, 9), (9, 10), (10, 11), (11, 12),
    (9, 13), (13, 14), (14, 15), (15, 16),
    (13, 17), (0, 17), (17, 18), (18, 19), (19, 20),
)


def extract_pose17(person):
    """从单人数据中统一提取 17 点关键点与对应测距列表，兼容 17 点和 33 点后端输出。"""
    if not isinstance(person, dict):
        return [], []
    if isinstance(person.get("pose17"), list) and len(person["pose17"]) >= 17:
        pose = person["pose17"][:17]
        ranges = person.get("range17") or person.get("range33") or []
        return pose, ranges[:17]
    raw_pose = person.get("pose33") or []
    raw_ranges = person.get("range33") or []
    if len(raw_pose) == 17:
        return raw_pose, raw_ranges[:17]
    if len(raw_pose) >= 29:
        pose = [raw_pose[i] for i in BODY17_FROM_33]
        ranges = [raw_ranges[i] if i < len(raw_ranges) else {} for i in BODY17_FROM_33]
        return pose, ranges
    return raw_pose, raw_ranges


def extract_pose_display(person):
    """提取用于界面渲染和关节表的骨骼数组与测距：存在 pose26 时返回 26 点，否则回退 17 点。"""
    if isinstance(person, dict) and isinstance(person.get("pose26"), list) and len(person["pose26"]) >= 26:
        pose = person["pose26"][:26]
        ranges = person.get("range26") or []
        return pose, ranges[:26], 26
    pose17, ranges17 = extract_pose17(person)
    return pose17, ranges17, 17


def range_reason_text(key, lang="zh"):
    if lang == "en":
        mapping_en = {
            "low_2d_visibility": "Low Vis",
            "invalid_depth": "Invalid",
            "mixed_boundary": "Edge Mix",
            "missing": "Missing",
            "out_of_range": "Out Range",
            "ok": "OK",
        }
        return mapping_en.get(key, key or "OK")
    mapping = {
        "low_2d_visibility": "可见性低",
        "invalid_depth": "深度无效",
        "mixed_boundary": "边界混合",
        "missing": "缺失",
        "out_of_range": "超量程",
        "ok": "正常",
    }
    return mapping.get(key, key or "正常")


def _fit_rect(iw, ih, area):
    if iw <= 0 or ih <= 0 or area.width() <= 0 or area.height() <= 0:
        return C.QRectF()
    scale = min(area.width() / float(iw), area.height() / float(ih))
    w = max(1.0, iw * scale)
    h = max(1.0, ih * scale)
    return C.QRectF(
        area.x() + (area.width() - w) / 2.0,
        area.y() + (area.height() - h) / 2.0,
        w,
        h,
    )


def _angle_deg(a, b, c):
    if a is None or b is None or c is None:
        return None
    v1x, v1y = a[0] - b[0], a[1] - b[1]
    v2x, v2y = c[0] - b[0], c[1] - b[1]
    n1 = math.hypot(v1x, v1y)
    n2 = math.hypot(v2x, v2y)
    if n1 < 1e-6 or n2 < 1e-6:
        return None
    cosv = max(-1.0, min(1.0, (v1x * v2x + v1y * v2y) / (n1 * n2)))
    return round(math.degrees(math.acos(cosv)))


def compute_joint_angles(pose17, min_conf=0.35, lang="zh"):
    """基于 17 点骨骼计算图像平面关节角。"""
    def pt(idx):
        if idx >= len(pose17):
            return None
        row = pose17[idx]
        if len(row) < 4 or row[3] < min_conf:
            return None
        return float(row[0]), float(row[1])

    names = BODY17_NAMES_EN if lang == "en" else BODY17_NAMES
    triples = (
        (7, (5, 7, 9)),
        (8, (6, 8, 10)),
        (5, (11, 5, 7)),
        (6, (12, 6, 8)),
        (11, (5, 11, 13)),
        (12, (6, 12, 14)),
        (13, (11, 13, 15)),
        (14, (12, 14, 16)),
    )
    suffix = "°" if lang == "en" else "°平"
    angles = {}
    for joint_idx, (i, j, k) in triples:
        deg = _angle_deg(pt(i), pt(j), pt(k))
        if deg is not None:
            angles[names[joint_idx]] = f"{deg}{suffix}"
    return angles


def _edge_colors(a, b):
    """按中轴、脚部与左右肢体配色：中轴青绿、脚部暖橙、左肢冰青、右肢翡翠青、躯干天青蓝。"""
    if a in _AXIS26_INDICES or b in _AXIS26_INDICES:
        return G.QColor(16, 185, 129, 95), G.QColor(52, 211, 153)
    if a in _FOOT26_INDICES or b in _FOOT26_INDICES:
        return G.QColor(249, 115, 22, 95), G.QColor(251, 146, 60)
    if a in _LEFT_INDICES or b in _LEFT_INDICES:
        if a in _RIGHT_INDICES or b in _RIGHT_INDICES:
            return G.QColor(56, 189, 248, 85), G.QColor(56, 189, 248)
        return G.QColor(34, 211, 238, 85), G.QColor(34, 211, 238)
    if a in _RIGHT_INDICES or b in _RIGHT_INDICES:
        return G.QColor(52, 211, 153, 85), G.QColor(52, 211, 153)
    return G.QColor(56, 189, 248, 85), G.QColor(125, 211, 252)


def draw_skeleton_overlay(base_image, keypoints, conf_threshold=0.5, face_mode=1, mirror=False, rotate_180=False):
    """在红外原图或黑底图像上同步翻转并叠加立体霓虹 17/26 点人体骨骼与 21 点手部骨骼。"""
    if base_image is None or base_image.isNull():
        return G.QImage()
    flip_h = bool(rotate_180) ^ bool(mirror)
    flip_v = bool(rotate_180)
    img = base_image.convertToFormat(G.QImage.Format_RGB888)
    if flip_h or flip_v:
        img = img.mirrored(flip_h, flip_v)
    width, height = img.width(), img.height()
    painter = G.QPainter(img)
    painter.setRenderHint(G.QPainter.Antialiasing, True)

    people = (keypoints or {}).get("people") or []
    hands = (keypoints or {}).get("hands21") or []

    def norm_xy(pt):
        x, y = float(pt[0]), float(pt[1])
        if x > 1.5 or y > 1.5:
            x /= float(width)
            y /= float(height)
        if flip_h:
            x = 1.0 - x
        if flip_v:
            y = 1.0 - y
        return C.QPointF(x * width, y * height)

    for person in people:
        pose, _ranges, kpt_count = extract_pose_display(person)
        if not pose:
            continue
        edges = BODY26_EDGES if kpt_count == 26 else BODY17_EDGES
        visible = []
        for row in pose:
            conf = float(row[3]) if len(row) >= 4 else 1.0
            visible.append(conf >= conf_threshold and (row[0] != 0 or row[1] != 0))

        # 先画外层霓虹光晕，再画高饱和芯线，形成强立体景深感
        for a, b in edges:
            if a < len(pose) and b < len(pose) and visible[a] and visible[b]:
                if (kpt_count == 26 or face_mode == 0) and (a <= 4 or b <= 4):
                    continue
                p1, p2 = norm_xy(pose[a]), norm_xy(pose[b])
                glow_col, core_col = _edge_colors(a, b)
                painter.setPen(G.QPen(glow_col, 5.6, C.Qt.SolidLine, C.Qt.RoundCap))
                painter.drawLine(p1, p2)
                painter.setPen(G.QPen(core_col, 2.2, C.Qt.SolidLine, C.Qt.RoundCap))
                painter.drawLine(p1, p2)

        for idx, row in enumerate(pose):
            if not visible[idx]:
                continue
            if (kpt_count == 26 or face_mode == 0) and idx <= 4:
                continue
            p = norm_xy(row)
            r = 3.2 if idx <= 4 else (4.6 if idx in _AXIS26_INDICES else 4.2)
            if idx <= 4:
                core = G.QColor(224, 242, 254)
                halo = G.QColor(56, 189, 248, 95)
            elif idx in _FOOT26_INDICES:
                core = G.QColor(251, 146, 60)
                halo = G.QColor(249, 115, 22, 105)
            elif idx in _AXIS26_INDICES:
                core = G.QColor(110, 231, 183)
                halo = G.QColor(16, 185, 129, 105)
            elif idx in _RIGHT_INDICES:
                core = G.QColor(52, 211, 153)
                halo = G.QColor(52, 211, 153, 95)
            else:
                core = G.QColor(34, 211, 238)
                halo = G.QColor(34, 211, 238, 95)
            painter.setPen(C.Qt.NoPen)
            painter.setBrush(halo)
            painter.drawEllipse(p, r + 3.0, r + 3.0)
            painter.setBrush(core)
            painter.setPen(G.QPen(G.QColor(6, 14, 26), 1.3))
            painter.drawEllipse(p, r, r)
            # 左上角微高光点营造立体球珠感
            painter.setPen(C.Qt.NoPen)
            painter.setBrush(G.QColor(255, 255, 255, 195))
            painter.drawEllipse(C.QPointF(p.x() - r * 0.28, p.y() - r * 0.28), r * 0.34, r * 0.34)

    for hand in hands:
        pts = hand.get("points") or []
        scores = hand.get("point_scores") or [1.0] * len(pts)
        for a, b in HAND_EDGES:
            if a < len(pts) and b < len(pts) and scores[a] >= conf_threshold and scores[b] >= conf_threshold:
                p1, p2 = norm_xy(pts[a]), norm_xy(pts[b])
                painter.setPen(G.QPen(G.QColor(245, 158, 11, 80), 4.0, C.Qt.SolidLine, C.Qt.RoundCap))
                painter.drawLine(p1, p2)
                painter.setPen(G.QPen(G.QColor(251, 191, 36), 1.7, C.Qt.SolidLine, C.Qt.RoundCap))
                painter.drawLine(p1, p2)
        painter.setPen(C.Qt.NoPen)
        for idx, row in enumerate(pts):
            if idx < len(scores) and scores[idx] >= conf_threshold:
                p = norm_xy(row)
                painter.setBrush(G.QColor(251, 191, 36, 90))
                painter.drawEllipse(p, 4.2, 4.2)
                painter.setBrush(G.QColor(254, 240, 138))
                painter.drawEllipse(p, 2.3, 2.3)

    painter.end()
    return img


def render_skeleton_image(keypoints, width=640, height=480, conf_threshold=0.5, face_mode=1, mirror=False, rotate_180=False):
    """绘制带 3D 透视网格地板与立体景深的黑底 17 点全息骨骼舞台。"""
    img = G.QImage(width, height, G.QImage.Format_RGB888)
    painter = G.QPainter(img)
    painter.setRenderHint(G.QPainter.Antialiasing, True)

    grad = G.QLinearGradient(0, 0, 0, height)
    grad.setColorAt(0.0, G.QColor(4, 9, 18))
    grad.setColorAt(0.65, G.QColor(6, 15, 29))
    grad.setColorAt(1.0, G.QColor(10, 26, 46))
    painter.fillRect(0, 0, width, height, grad)

    # 底部透视 3D 全息地平线网格
    horizon_y = int(height * 0.68)
    cx = width / 2.0
    painter.setPen(G.QPen(G.QColor(34, 211, 238, 36), 1.0))
    for i in range(-6, 7):
        x_top = cx + i * (width * 0.045)
        x_bot = cx + i * (width * 0.145)
        painter.drawLine(C.QPointF(x_top, horizon_y), C.QPointF(x_bot, height))
    for step in (0.05, 0.13, 0.25, 0.42, 0.65, 0.92):
        y = horizon_y + (height - horizon_y) * step
        painter.drawLine(C.QPointF(0, y), C.QPointF(width, y))
    painter.setPen(G.QPen(G.QColor(56, 189, 248, 55), 1.1))
    painter.drawLine(C.QPointF(0, horizon_y), C.QPointF(width, horizon_y))
    painter.end()

    return draw_skeleton_overlay(
        img,
        keypoints,
        conf_threshold=conf_threshold,
        face_mode=face_mode,
        mirror=mirror,
        rotate_180=rotate_180,
    )


def _point_in_poly(x, y, pts):
    inside = False
    n = len(pts)
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            cross = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if x < cross:
                inside = not inside
    return inside


class ViewportWidget(W.QWidget):
    """深空立体光学取景视窗：激光雷达待机扫频、立体四角准星、关节点脉冲高亮、ROI 编辑与深度探针。"""

    roi_changed = C.pyqtSignal(list)
    roi_status_changed = C.pyqtSignal()
    hover_moved = C.pyqtSignal(float, float, int, int)
    hover_left = C.pyqtSignal()

    def __init__(self, show_hud=True, parent=None):
        super().__init__(parent)
        self.setMinimumSize(180, 160)
        self.setMouseTracking(True)
        self._image = G.QImage()
        self._highlight = None
        self._hud_text = "帧 0 · 推理 0 ms · 待机" if show_hud else ""
        self._show_hud = show_hud
        self._empty_text = ""
        self._anim_phase = 0.0

        # ROI 编辑状态
        self._roi_editing = False
        self._roi_draw_mode = "rect"
        self._roi_regions = []
        self._roi_draft = []
        self._roi_rubber = None
        self._roi_selected = -1
        self._roi_rect_dragging = False
        self._roi_rect_start = None
        self._roi_drag_region = -1
        self._roi_drag_vertex = -1
        self._roi_drag_whole = False
        self._roi_drag_start = None
        self._roi_drag_orig = []

        self._anim_timer = C.QTimer(self)
        self._anim_timer.setInterval(45)
        self._anim_timer.timeout.connect(self._step_anim)

    def _step_anim(self):
        if not self.isVisible():
            return
        # 仅在待机、高亮点或实时模式有呼吸灯需要时推进相位并重绘
        self._anim_phase = (self._anim_phase + 0.055) % (math.tau * 100.0)
        if self._image.isNull() or self._highlight is not None or self._show_hud:
            self.update()

    def showEvent(self, event):
        if not self._anim_timer.isActive():
            self._anim_timer.start()
        super().showEvent(event)

    def hideEvent(self, event):
        self._anim_timer.stop()
        super().hideEvent(event)

    def image(self):
        return self._image

    def set_image(self, image):
        self._image = image if image is not None else G.QImage()
        self.update()

    def set_highlight(self, norm_point):
        if self._highlight != norm_point:
            self._highlight = norm_point
            self.update()

    def set_hud_text(self, text):
        if self._hud_text != text:
            self._hud_text = text
            self.update()

    def set_empty_text(self, text):
        self._empty_text = text
        self.update()

    def set_roi_regions(self, regions):
        self._roi_regions = [
            {"name": r.get("name", f"ROI {i + 1}"), "points": [list(p) for p in r.get("points", [])]}
            for i, r in enumerate(regions or [])
        ]
        if self._roi_selected >= len(self._roi_regions):
            self._roi_selected = -1
        self.update()
        self.roi_status_changed.emit()

    def roi_regions(self):
        return [
            {"name": r["name"], "points": [list(p) for p in r["points"]]}
            for r in self._roi_regions
        ]

    def selected_roi_name(self):
        if 0 <= self._roi_selected < len(self._roi_regions):
            return self._roi_regions[self._roi_selected]["name"]
        return ""

    def set_roi_draw_mode(self, mode):
        self._roi_draw_mode = "poly" if mode == "poly" else "rect"
        self.cancel_roi_draft()

    def roi_draw_mode(self):
        return self._roi_draw_mode

    def set_roi_editing(self, active):
        self._roi_editing = bool(active)
        if not active:
            self.cancel_roi_draft()
            self._roi_selected = -1
        self.setCursor(C.Qt.CrossCursor if active else C.Qt.ArrowCursor)
        self.update()
        self.roi_status_changed.emit()

    def cancel_roi_draft(self):
        self._roi_draft = []
        self._roi_rubber = None
        self._roi_rect_dragging = False
        self._roi_drag_region = -1
        self._roi_drag_vertex = -1
        self._roi_drag_whole = False
        self.update()

    def commit_roi_draft(self):
        if len(self._roi_draft) < 3:
            self.cancel_roi_draft()
            return False
        name = f"ROI {len(self._roi_regions) + 1}"
        self._roi_regions.append({"name": name, "points": [list(p) for p in self._roi_draft]})
        self._roi_selected = len(self._roi_regions) - 1
        self.cancel_roi_draft()
        self.roi_changed.emit(self.roi_regions())
        self.roi_status_changed.emit()
        return True

    def delete_selected_roi(self):
        if 0 <= self._roi_selected < len(self._roi_regions):
            self._roi_regions.pop(self._roi_selected)
            self._roi_selected = -1
            self.update()
            self.roi_changed.emit(self.roi_regions())
            self.roi_status_changed.emit()
            return True
        return False

    def clear_all_roi(self):
        self._roi_regions = []
        self._roi_selected = -1
        self.cancel_roi_draft()
        self.roi_changed.emit([])
        self.roi_status_changed.emit()

    def _image_box(self):
        if self._image.isNull():
            return _fit_rect(640, 480, self.rect().adjusted(10, 10, -10, -10))
        return _fit_rect(self._image.width(), self._image.height(), self.rect().adjusted(4, 4, -4, -4))

    def _to_normalized(self, pos):
        box = self._image_box()
        if box.isEmpty() or not box.contains(pos):
            return None
        return (
            max(0.0, min(1.0, (pos.x() - box.x()) / box.width())),
            max(0.0, min(1.0, (pos.y() - box.y()) / box.height())),
        )

    def _hit_vertex(self, pos, radius=7.0):
        box = self._image_box()
        if box.isEmpty():
            return -1, -1
        for r_idx, reg in enumerate(self._roi_regions):
            for v_idx, p in enumerate(reg["points"]):
                px = box.x() + p[0] * box.width()
                py = box.y() + p[1] * box.height()
                if math.hypot(pos.x() - px, pos.y() - py) <= radius:
                    return r_idx, v_idx
        return -1, -1

    def _hit_region(self, norm_pt):
        for r_idx in range(len(self._roi_regions) - 1, -1, -1):
            if _point_in_poly(norm_pt[0], norm_pt[1], self._roi_regions[r_idx]["points"]):
                return r_idx
        return -1

    def mousePressEvent(self, event):
        if not self._roi_editing:
            super().mousePressEvent(event)
            return
        if event.button() == C.Qt.RightButton:
            self.cancel_roi_draft()
            return
        if event.button() != C.Qt.LeftButton:
            return
        pt = self._to_normalized(event.pos())
        if pt is None:
            return
        r_idx, v_idx = self._hit_vertex(event.pos())
        if r_idx >= 0:
            self._roi_drag_region = r_idx
            self._roi_drag_vertex = v_idx
            self._roi_drag_whole = False
            self._roi_selected = r_idx
            self.update()
            self.roi_status_changed.emit()
            return
        inside = self._hit_region(pt)
        if inside >= 0:
            self._roi_drag_region = inside
            self._roi_drag_whole = True
            self._roi_drag_vertex = -1
            self._roi_drag_start = pt
            self._roi_drag_orig = [list(p) for p in self._roi_regions[inside]["points"]]
            self._roi_selected = inside
            self.update()
            self.roi_status_changed.emit()
            return
        if self._roi_draw_mode == "rect":
            self._roi_rect_dragging = True
            self._roi_rect_start = pt
            self._roi_draft = [list(pt), list(pt), list(pt), list(pt)]
            self.update()
        else:
            self._roi_draft.append([round(pt[0], 4), round(pt[1], 4)])
            self._roi_rubber = None
            self.update()

    def mouseMoveEvent(self, event):
        pt = self._to_normalized(event.pos())
        if not self._roi_editing:
            if pt is not None:
                self.hover_moved.emit(pt[0], pt[1], event.pos().x(), event.pos().y())
            else:
                self.hover_left.emit()
            super().mouseMoveEvent(event)
            return
        if pt is None:
            return
        if self._roi_drag_region >= 0 and self._roi_drag_vertex >= 0:
            self._roi_regions[self._roi_drag_region]["points"][self._roi_drag_vertex] = [round(pt[0], 4), round(pt[1], 4)]
            self.update()
            return
        if self._roi_drag_whole and self._roi_drag_region >= 0 and self._roi_drag_start is not None:
            dx = pt[0] - self._roi_drag_start[0]
            dy = pt[1] - self._roi_drag_start[1]
            pts = self._roi_regions[self._roi_drag_region]["points"]
            for i, orig in enumerate(self._roi_drag_orig):
                pts[i] = [round(max(0.0, min(1.0, orig[0] + dx)), 4), round(max(0.0, min(1.0, orig[1] + dy)), 4)]
            self.update()
            return
        if self._roi_rect_dragging and self._roi_rect_start is not None and len(self._roi_draft) == 4:
            x0, x1 = min(self._roi_rect_start[0], pt[0]), max(self._roi_rect_start[0], pt[0])
            y0, y1 = min(self._roi_rect_start[1], pt[1]), max(self._roi_rect_start[1], pt[1])
            self._roi_draft = [
                [round(x0, 4), round(y0, 4)],
                [round(x1, 4), round(y0, 4)],
                [round(x1, 4), round(y1, 4)],
                [round(x0, 4), round(y1, 4)],
            ]
            self.update()
            return
        if self._roi_draw_mode == "poly" and self._roi_draft:
            self._roi_rubber = pt
            self.update()

    def mouseReleaseEvent(self, event):
        if not self._roi_editing:
            super().mouseReleaseEvent(event)
            return
        if self._roi_drag_region >= 0:
            self._roi_drag_region = -1
            self._roi_drag_vertex = -1
            self._roi_drag_whole = False
            self.roi_changed.emit(self.roi_regions())
            return
        if self._roi_rect_dragging:
            self._roi_rect_dragging = False
            if len(self._roi_draft) == 4:
                w = abs(self._roi_draft[2][0] - self._roi_draft[0][0])
                h = abs(self._roi_draft[2][1] - self._roi_draft[0][1])
                if w > 0.01 and h > 0.01:
                    self.commit_roi_draft()
                else:
                    self.cancel_roi_draft()

    def mouseDoubleClickEvent(self, event):
        if self._roi_editing and self._roi_draw_mode == "poly" and len(self._roi_draft) >= 3:
            self.commit_roi_draft()
            return
        super().mouseDoubleClickEvent(event)

    def leaveEvent(self, event):
        self.hover_left.emit()
        super().leaveEvent(event)

    def _paint_standby_hologram(self, painter, box):
        """绘制带全息同心雷达环、微网格与动态激光扫频的立体待机舞台。"""
        bg = G.QLinearGradient(box.topLeft(), box.bottomRight())
        bg.setColorAt(0.0, G.QColor(5, 11, 22))
        bg.setColorAt(0.5, G.QColor(8, 18, 34))
        bg.setColorAt(1.0, G.QColor(5, 11, 21))
        painter.fillRect(box, bg)

        # 微网格背景
        painter.save()
        painter.setClipRect(box)
        step = max(28.0, box.width() / 16.0)
        painter.setPen(G.QPen(G.QColor(22, 52, 86, 65), 1.0))
        x = box.left() + step
        while x < box.right():
            painter.drawLine(C.QPointF(x, box.top()), C.QPointF(x, box.bottom()))
            x += step
        y = box.top() + step
        while y < box.bottom():
            painter.drawLine(C.QPointF(box.left(), y), C.QPointF(box.right(), y))
            y += step

        # 同心雷达光环
        cx, cy = box.center().x(), box.center().y()
        pulse = 0.5 + 0.5 * math.sin(self._anim_phase)
        base_r = min(box.width(), box.height()) * 0.16
        for idx, mult in enumerate((1.0, 1.55, 2.15)):
            r = base_r * mult + (pulse * 3.0 if idx == 0 else 0.0)
            alpha = max(18, 65 - idx * 18)
            painter.setPen(G.QPen(G.QColor(34, 211, 238, alpha), 1.1, C.Qt.DashLine if idx == 1 else C.Qt.SolidLine))
            painter.setBrush(C.Qt.NoBrush)
            painter.drawEllipse(C.QPointF(cx, cy), r, r)

        # 扫频激光光带
        sweep = 0.5 + 0.5 * math.sin(self._anim_phase * 0.55)
        scan_y = box.top() + sweep * box.height()
        scan_grad = G.QLinearGradient(0, scan_y - 18, 0, scan_y + 18)
        scan_grad.setColorAt(0.0, G.QColor(34, 211, 238, 0))
        scan_grad.setColorAt(0.5, G.QColor(34, 211, 238, 38))
        scan_grad.setColorAt(1.0, G.QColor(34, 211, 238, 0))
        painter.fillRect(C.QRectF(box.left(), scan_y - 18, box.width(), 36), scan_grad)
        painter.setPen(G.QPen(G.QColor(56, 189, 248, 120), 1.1))
        painter.drawLine(C.QPointF(box.left(), scan_y), C.QPointF(box.right(), scan_y))

        # 中心轻柔十字准星
        painter.setPen(G.QPen(G.QColor(56, 189, 248, 105), 1.0))
        painter.drawLine(C.QPointF(cx - 26, cy), C.QPointF(cx - 8, cy))
        painter.drawLine(C.QPointF(cx + 8, cy), C.QPointF(cx + 26, cy))
        painter.drawLine(C.QPointF(cx, cy - 26), C.QPointF(cx, cy - 8))
        painter.drawLine(C.QPointF(cx, cy + 8), C.QPointF(cx, cy + 26))

        if self._empty_text:
            # 居中磨砂文字底板保证在网格和扫频线上仍极度清晰
            text_box = C.QRectF(cx - 190, cy + base_r * 1.12, 380, 56)
            painter.setBrush(G.QColor(6, 14, 26, 200))
            painter.setPen(G.QPen(G.QColor(34, 211, 238, 90), 1.0))
            painter.drawRoundedRect(text_box, 8.0, 8.0)
            painter.setPen(G.QColor(186, 230, 253))
            painter.drawText(text_box, C.Qt.AlignCenter, self._empty_text)
        painter.restore()

        # 立体内阴影边框
        painter.setPen(G.QPen(G.QColor(26, 56, 92, 190), 1.2))
        painter.setBrush(C.Qt.NoBrush)
        painter.drawRoundedRect(box, 6.0, 6.0)

    def paintEvent(self, event):
        painter = G.QPainter(self)
        painter.setRenderHint(G.QPainter.Antialiasing, True)
        painter.fillRect(self.rect(), G.QColor(4, 8, 16))

        box = self._image_box()
        if not self._image.isNull() and not box.isEmpty():
            painter.drawImage(box, self._image)
            painter.setPen(G.QPen(G.QColor(30, 64, 102, 160), 1.0))
            painter.setBrush(C.Qt.NoBrush)
            painter.drawRect(box)
        elif not box.isEmpty():
            self._paint_standby_hologram(painter, box)

        # 双层呼吸光学四角取景角标
        if not box.isEmpty():
            corner = min(16.0, box.width() * 0.08, box.height() * 0.08)
            glow_alpha = 70 if self._image.isNull() else 110
            core_alpha = int(170 + 60 * (0.5 + 0.5 * math.sin(self._anim_phase * 1.1)))
            l, t, r, b = box.left(), box.top(), box.right(), box.bottom()
            for pen_col, pen_w in (
                (G.QColor(34, 211, 238, glow_alpha), 4.2),
                (G.QColor(56, 189, 248, core_alpha), 1.8),
            ):
                painter.setPen(G.QPen(pen_col, pen_w, C.Qt.SolidLine, C.Qt.RoundCap))
                for x0, y0, dx, dy in (
                    (l, t, corner, corner),
                    (r, t, -corner, corner),
                    (l, b, corner, -corner),
                    (r, b, -corner, -corner),
                ):
                    painter.drawLine(C.QPointF(x0, y0), C.QPointF(x0 + dx, y0))
                    painter.drawLine(C.QPointF(x0, y0), C.QPointF(x0, y0 + dy))

        # 关节点高亮：双环脉冲光学靶标
        if self._highlight is not None and not box.isEmpty():
            hx = box.x() + self._highlight[0] * box.width()
            hy = box.y() + self._highlight[1] * box.height()
            pulse = 1.0 + 0.16 * math.sin(self._anim_phase * 2.0)
            rad = max(10.0, box.width() / 26.0) * pulse
            painter.setBrush(C.Qt.NoBrush)
            painter.setPen(G.QPen(G.QColor(250, 204, 21, 90), 4.0))
            painter.drawEllipse(C.QPointF(hx, hy), rad * 1.25, rad * 1.25)
            painter.setPen(G.QPen(G.QColor(250, 204, 21), 2.0))
            painter.drawEllipse(C.QPointF(hx, hy), rad, rad)
            painter.setPen(G.QPen(G.QColor(254, 240, 138, 190), 1.2))
            painter.drawLine(C.QPointF(hx - rad * 1.75, hy), C.QPointF(hx + rad * 1.75, hy))
            painter.drawLine(C.QPointF(hx, hy - rad * 1.75), C.QPointF(hx, hy + rad * 1.75))

        self._paint_roi(painter, box)

        if self._show_hud and self._hud_text:
            fm = painter.fontMetrics()
            tw = fm.horizontalAdvance(self._hud_text) + 36
            hud_rect = C.QRectF(14, self.height() - 38, min(tw, max(140, self.width() - 28)), 26)
            painter.setBrush(G.QColor(7, 15, 29, 225))
            painter.setPen(G.QPen(G.QColor(34, 211, 238, 125), 1.1))
            painter.drawRoundedRect(hud_rect, 6.0, 6.0)
            # 左侧信号状态小圆点（实时态脉动绿光，待机态青蓝光）
            dot_alpha = int(165 + 85 * (0.5 + 0.5 * math.sin(self._anim_phase * 1.6)))
            dot_col = G.QColor(56, 189, 248, dot_alpha) if self._image.isNull() else G.QColor(52, 211, 153, dot_alpha)
            painter.setPen(C.Qt.NoPen)
            painter.setBrush(dot_col)
            painter.drawEllipse(C.QPointF(hud_rect.left() + 12, hud_rect.center().y()), 3.5, 3.5)
            painter.setPen(G.QColor(186, 230, 253))
            painter.drawText(hud_rect.adjusted(22, 0, -10, 0), C.Qt.AlignVCenter | C.Qt.AlignLeft, self._hud_text)

    def _paint_roi(self, painter, box):
        if box.isEmpty():
            return
        for idx, reg in enumerate(self._roi_regions):
            pts = reg.get("points") or []
            if len(pts) < 2:
                continue
            sel = idx == self._roi_selected
            stroke = G.QColor(245, 158, 11) if sel else G.QColor(56, 189, 248)
            fill = G.QColor(stroke.red(), stroke.green(), stroke.blue(), 60 if sel else 34)
            qpts = [C.QPointF(box.x() + p[0] * box.width(), box.y() + p[1] * box.height()) for p in pts]
            poly = G.QPolygonF(qpts)
            painter.setBrush(fill)
            painter.setPen(G.QPen(stroke, 2.4 if sel else 1.8))
            if len(qpts) >= 3:
                painter.drawPolygon(poly)
            else:
                painter.drawPolyline(poly)
            painter.setBrush(stroke)
            for qp in qpts:
                painter.drawRect(C.QRectF(qp.x() - 3, qp.y() - 3, 6, 6))
            name = reg.get("name") or f"ROI {idx + 1}"
            painter.fillRect(C.QRectF(qpts[0].x(), qpts[0].y() - 20, 64, 18), G.QColor(0, 0, 0, 175))
            painter.setPen(G.QColor(224, 242, 254))
            painter.drawText(C.QRectF(qpts[0].x() + 4, qpts[0].y() - 20, 60, 18), C.Qt.AlignVCenter, name)

        if self._roi_draft:
            qpts = [C.QPointF(box.x() + p[0] * box.width(), box.y() + p[1] * box.height()) for p in self._roi_draft]
            painter.setPen(G.QPen(G.QColor(45, 212, 191), 1.8, C.Qt.DashLine))
            painter.setBrush(C.Qt.NoBrush)
            if len(qpts) >= 3 and self._roi_rect_dragging:
                painter.drawPolygon(G.QPolygonF(qpts))
            elif len(qpts) >= 2:
                painter.drawPolyline(G.QPolygonF(qpts))
            if self._roi_rubber is not None:
                rp = C.QPointF(box.x() + self._roi_rubber[0] * box.width(), box.y() + self._roi_rubber[1] * box.height())
                painter.drawLine(qpts[-1], rp)
            painter.setBrush(G.QColor(45, 212, 191))
            for qp in qpts:
                painter.drawEllipse(qp, 3.5, 3.5)
