"""Qt 17点骨骼绘制、黑底骨骼、关节点高亮、ROI 编辑与科技感取景框。"""

import math
from PyQt5 import QtCore as C, QtGui as G, QtWidgets as W


BODY17_NAMES = (
    "鼻尖", "左眼", "右眼", "左耳", "右耳",
    "左肩", "右肩", "左肘", "右肘", "左腕", "右腕",
    "左髋", "右髋", "左膝", "右膝", "左踝", "右踝",
)

# MediaPipe 33 点到 COCO 17 点下标映射
BODY17_FROM_33 = (0, 2, 5, 7, 8, 11, 12, 13, 14, 15, 16, 23, 24, 25, 26, 27, 28)

BODY17_EDGES = (
    (0, 1), (0, 2), (1, 3), (2, 4),
    (5, 6), (5, 11), (6, 12), (11, 12),
    (5, 7), (7, 9), (6, 8), (8, 10),
    (11, 13), (13, 15), (12, 14), (14, 16),
)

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


def range_reason_text(key):
    mapping = {
        "low_2d_visibility": "可见性低",
        "invalid_depth": "深度无效",
        "mixed_boundary": "边界混合",
        "missing": "缺失",
        "out_of_range": "超量程",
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


def compute_joint_angles(pose17, min_conf=0.35):
    """基于 17 点骨骼计算图像平面关节角。"""
    def pt(idx):
        if idx >= len(pose17):
            return None
        row = pose17[idx]
        if len(row) < 4 or row[3] < min_conf:
            return None
        return float(row[0]), float(row[1])

    triples = {
        "左肘": (5, 7, 9),
        "右肘": (6, 8, 10),
        "左肩": (11, 5, 7),
        "右肩": (12, 6, 8),
        "左髋": (5, 11, 13),
        "右髋": (6, 12, 14),
        "左膝": (11, 13, 15),
        "右膝": (12, 14, 16),
    }
    angles = {}
    for name, (i, j, k) in triples.items():
        deg = _angle_deg(pt(i), pt(j), pt(k))
        if deg is not None:
            angles[name] = f"{deg}°平"
    return angles


def draw_skeleton_overlay(base_image, keypoints, conf_threshold=0.5, face_mode=1, mirror=False):
    """在红外原图或黑底图像上叠加绘制 17 点人体骨骼与 21 点手部骨骼。"""
    if base_image is None or base_image.isNull():
        return G.QImage()
    img = base_image.convertToFormat(G.QImage.Format_RGB888)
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
        if mirror:
            x = 1.0 - x
        return C.QPointF(x * width, y * height)

    for person in people:
        pose, _ranges = extract_pose17(person)
        if not pose:
            continue
        visible = []
        for row in pose:
            conf = float(row[3]) if len(row) >= 4 else 1.0
            visible.append(conf >= conf_threshold and (row[0] != 0 or row[1] != 0))
        painter.setPen(G.QPen(G.QColor(34, 211, 238), 2.4))
        for a, b in BODY17_EDGES:
            if a < len(pose) and b < len(pose) and visible[a] and visible[b]:
                if face_mode == 0 and (a <= 4 or b <= 4):
                    continue
                painter.drawLine(norm_xy(pose[a]), norm_xy(pose[b]))
        for idx, row in enumerate(pose):
            if not visible[idx]:
                continue
            if face_mode == 0 and idx <= 4:
                continue
            p = norm_xy(row)
            painter.setBrush(G.QColor(224, 242, 254) if idx <= 4 else G.QColor(45, 212, 191))
            painter.setPen(G.QPen(G.QColor(8, 20, 34), 1.2))
            r = 3.0 if idx <= 4 else 4.0
            painter.drawEllipse(p, r, r)

    for hand in hands:
        pts = hand.get("points") or []
        scores = hand.get("point_scores") or [1.0] * len(pts)
        painter.setPen(G.QPen(G.QColor(251, 191, 36), 1.8))
        for a, b in HAND_EDGES:
            if a < len(pts) and b < len(pts) and scores[a] >= conf_threshold and scores[b] >= conf_threshold:
                painter.drawLine(norm_xy(pts[a]), norm_xy(pts[b]))
        painter.setBrush(G.QColor(253, 224, 71))
        painter.setPen(C.Qt.NoPen)
        for idx, row in enumerate(pts):
            if idx < len(scores) and scores[idx] >= conf_threshold:
                painter.drawEllipse(norm_xy(row), 2.5, 2.5)

    painter.end()
    return img


def render_skeleton_image(keypoints, width=640, height=480, conf_threshold=0.5, face_mode=1, mirror=False):
    """绘制黑底 17 点骨骼画布。"""
    img = G.QImage(width, height, G.QImage.Format_RGB888)
    img.fill(G.QColor(5, 10, 18))
    return draw_skeleton_overlay(img, keypoints, conf_threshold=conf_threshold, face_mode=face_mode, mirror=mirror)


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
    """深空科技感自适应视窗：四角瞄准标线、关节点高亮、ROI 矩形/多边形编辑与深度探针。"""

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
            return _fit_rect(640, 480, self.rect().adjusted(6, 6, -6, -6))
        return _fit_rect(self._image.width(), self._image.height(), self.rect())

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

    def paintEvent(self, event):
        painter = G.QPainter(self)
        painter.setRenderHint(G.QPainter.Antialiasing, True)
        painter.fillRect(self.rect(), G.QColor(5, 10, 18))

        box = self._image_box()
        if not self._image.isNull() and not box.isEmpty():
            painter.drawImage(box, self._image)
        elif not box.isEmpty():
            # 科技感待机视窗：暗蓝微网格边界 + 四角青色角标
            painter.fillRect(box, G.QColor(7, 14, 25))
            painter.setPen(G.QPen(G.QColor(22, 46, 74), 1.0))
            painter.drawRect(box)
            # 轻微十字中心准星
            cx, cy = box.center().x(), box.center().y()
            painter.setPen(G.QPen(G.QColor(24, 58, 92, 110), 1.0, C.Qt.DashLine))
            painter.drawLine(C.QPointF(cx - 22, cy), C.QPointF(cx + 22, cy))
            painter.drawLine(C.QPointF(cx, cy - 22), C.QPointF(cx, cy + 22))
            if self._empty_text:
                painter.setPen(G.QColor(115, 152, 185))
                painter.drawText(box, C.Qt.AlignCenter, self._empty_text)

        # 四角科技感准星角标
        if not box.isEmpty():
            corner = min(14.0, box.width() * 0.08, box.height() * 0.08)
            painter.setPen(G.QPen(G.QColor(34, 211, 238, 175), 1.8))
            l, t, r, b = box.left(), box.top(), box.right(), box.bottom()
            for x0, y0, dx, dy in (
                (l, t, corner, corner),
                (r, t, -corner, corner),
                (l, b, corner, -corner),
                (r, b, -corner, -corner),
            ):
                painter.drawLine(C.QPointF(x0, y0), C.QPointF(x0 + dx, y0))
                painter.drawLine(C.QPointF(x0, y0), C.QPointF(x0, y0 + dy))

        if self._highlight is not None and not box.isEmpty():
            hx = box.x() + self._highlight[0] * box.width()
            hy = box.y() + self._highlight[1] * box.height()
            r = max(9.0, box.width() / 26.0)
            painter.setPen(G.QPen(G.QColor(250, 204, 21), 2.0))
            painter.drawEllipse(C.QPointF(hx, hy), r, r)
            painter.setPen(G.QPen(G.QColor(250, 204, 21, 160), 1.2))
            painter.drawLine(C.QPointF(hx - r * 1.7, hy), C.QPointF(hx + r * 1.7, hy))
            painter.drawLine(C.QPointF(hx, hy - r * 1.7), C.QPointF(hx, hy + r * 1.7))

        self._paint_roi(painter, box)

        if self._show_hud and self._hud_text:
            fm = painter.fontMetrics()
            tw = fm.horizontalAdvance(self._hud_text) + 20
            hud_rect = C.QRectF(12, self.height() - 34, min(tw, max(120, self.width() - 24)), 24)
            painter.setBrush(G.QColor(9, 18, 32, 220))
            painter.setPen(G.QPen(G.QColor(30, 64, 100), 1.0))
            painter.drawRoundedRect(hud_rect, 4.0, 4.0)
            painter.setPen(G.QColor(165, 220, 245))
            painter.drawText(hud_rect.adjusted(10, 0, -8, 0), C.Qt.AlignVCenter | C.Qt.AlignLeft, self._hud_text)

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
