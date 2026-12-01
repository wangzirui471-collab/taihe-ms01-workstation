"""Attach detected hands to a body, and keep the association stable over time.

Why this exists: the hand filter that smooths points keys its history by
(person_id, part) when a hand belongs to somebody, and by hand_id otherwise. The
first YOLO hand backends assigned a fresh hand_id every frame and left part at
'unassigned', so every frame looked like a brand-new hand: no smoothing, no
confirmation, and a skeleton that blinked in and out. They also drew hands with no
body anywhere near them, which reads as "the person and the hand are separate".

Association is deliberately simple and geometric:
  * a wrist inside a person's box belongs to that person
  * otherwise the nearest person within ~1.2 box diagonals, so an outstretched arm
    whose wrist leaves the box still binds
  * left/right by which half of the box the wrist falls in
  * anything further away is dropped instead of drawn floating
"""

import numpy as np


def person_boxes(people, width, height):
    """(pid, box, joints) for every tracked person; joints are valid keypoints or None."""
    boxes = []
    for entry in people or []:
        try:
            pid, arr, detection = entry
        except (TypeError, ValueError):
            continue
        box = None
        bbox = getattr(detection, 'bbox', None)
        if bbox is not None and len(bbox) == 4:
            box = tuple(float(v) for v in bbox)
        else:
            pts = np.asarray(arr, dtype=float)
            if pts.ndim == 2 and len(pts):
                xs, ys = pts[:, 0] * width, pts[:, 1] * height
                box = (float(xs.min()), float(ys.min()), float(xs.max()), float(ys.max()))
        if box is None:
            continue
        x1, y1, x2, y2 = box
        if x2 - x1 < 8 or y2 - y1 < 8:
            # detection.bbox may already be normalised 0-1
            if max(x2, y2) <= 1.5:
                x1, y1, x2, y2 = x1 * width, y1 * height, x2 * width, y2 * height
        joints = None
        pts = np.asarray(arr, dtype=float)
        if pts.ndim == 2 and len(pts) >= 17:
            ok = (pts[:33, 3] > 0) & np.isfinite(pts[:33, 0]) & np.isfinite(pts[:33, 1])
            if ok.any():
                joints = pts[:33, :2][ok]
        boxes.append((pid, (x1, y1, x2, y2), joints))
    return boxes


def associate(points, people, width, height):
    """Return (person_id, part) for one 21-point hand, or (None, 'unassigned').

    A hand belongs to the body whose nearest joint is closest, with the wrist
    deliberately preferred: hands attach to arms, so a knee at the same distance is
    not evidence. The tolerance is a quarter of the person's box diagonal, which
    still accepts a fully outstretched arm but rejects a hand across the room.
    """
    pts = np.asarray(points, dtype=float)
    if pts.ndim != 2 or len(pts) < 21:
        return None, 'unassigned'
    wrist = pts[0, :2] * np.array([width, height], np.float64)
    if not np.isfinite(wrist).all():
        return None, 'unassigned'
    best = None
    for pid, box, joints in person_boxes(people, width, height):
        x1, y1, x2, y2 = box
        diag = float(np.hypot(x2 - x1, y2 - y1))
        if diag < 8:
            continue
        if joints is not None and len(joints):
            px = joints * np.array([width, height], np.float64)
            dist = float(np.linalg.norm(px - wrist, axis=1).min())
            # a wrist joint wins over any other joint at a similar distance
            if dist <= 0.25 * diag:
                pass
            elif not (x1 <= wrist[0] <= x2 and y1 <= wrist[1] <= y2):
                continue
        else:
            inside = x1 <= wrist[0] <= x2 and y1 <= wrist[1] <= y2
            dist = 0.0 if inside else float(
                np.hypot(wrist[0] - (x1 + x2) / 2, wrist[1] - (y1 + y2) / 2) - diag / 2)
            if not inside and dist > 0.25 * diag:
                continue
        center_x = (x1 + x2) / 2.0
        candidate = (pid, dist, center_x)
        if best is None or candidate[1] < best[1]:
            best = candidate
    if best is None:
        return None, 'unassigned'
    pid, _, center_x = best
    return pid, ('left' if wrist[0] < center_x else 'right')


class HandIds:
    """Stable hand_id per (person, side), so the smoother keeps its history."""

    def __init__(self):
        self._ids = {}
        self._next = 1

    def get(self, person_id, part):
        key = (person_id, part)
        if key not in self._ids:
            self._ids[key] = self._next
            self._next += 1
        return self._ids[key]

    def clear(self):
        self._ids.clear()
