"""YOLO 21-point hand backend trained on thermal-looking crops.

Separate from the RTMPose hand path on purpose: that one finds hands anywhere in
the frame at any scale, this one was trained on hand crops where the hand fills
the frame, so it is a close-range option. Both speak the same detail contract, so
the dropdown can switch between them without touching the drawing code.

Trained on 32,560 synthetic thermal crops rendered from FreiHAND masks
(`data/hand_thermal`), 256 input, pose mAP50 0.884, PCK@0.1 87%.
"""
import hashlib
import os
import sys
import time
from pathlib import Path

import cv2
import numpy as np

from hand_assoc import HandIds, associate

# ONNX Runtime lives in the side dependency folders shipped with the package. The
# hand backend is constructed BEFORE the body model, so yolo_body's own path setup
# has not run yet: without this the import fails with ModuleNotFoundError.
_ROOT = Path(__file__).resolve().parent
for _name in ('hand21-deps', 'pose-win-deps', 'detail-win-deps'):
    _candidate = _ROOT / _name
    if _candidate.is_dir() and str(_candidate) not in sys.path:
        sys.path.append(str(_candidate))

HAND21_EDGES = [(0, 1), (1, 2), (2, 3), (3, 4), (0, 5), (5, 6), (6, 7), (7, 8),
                (5, 9), (9, 10), (10, 11), (11, 12), (9, 13), (13, 14), (14, 15),
                (15, 16), (13, 17), (17, 18), (18, 19), (19, 20), (0, 17)]


def resolve_model(name):
    """在 station/python、MS01_ASSET_ROOT、仓库 files/app 三处找模型。

    以前固定用 Path(__file__).with_name()，模型其实放在 files/app 下，
    所以 yolo_thermal 这个后端一选就报"hand model not found"。
    """
    here = Path(__file__).resolve().parent
    candidates = [here / name]
    root = os.environ.get('MS01_ASSET_ROOT')
    if root:
        candidates.append(Path(root) / name)
    candidates += [here.parents[1] / 'files' / 'app' / name,
                   here.parent / 'app' / name]
    for path in candidates:
        if path.is_file():
            return path
    return candidates[0]


def _nms(boxes, scores, thr):
    x1, y1, x2, y2 = boxes[:, 0], boxes[:, 1], boxes[:, 2], boxes[:, 3]
    areas = np.maximum(0.0, x2 - x1) * np.maximum(0.0, y2 - y1)
    order = scores.argsort()[::-1]
    keep = []
    while order.size:
        i = int(order[0])
        keep.append(i)
        rest = order[1:]
        xx1 = np.maximum(x1[i], x1[rest]); yy1 = np.maximum(y1[i], y1[rest])
        xx2 = np.minimum(x2[i], x2[rest]); yy2 = np.minimum(y2[i], y2[rest])
        inter = np.maximum(0.0, xx2 - xx1) * np.maximum(0.0, yy2 - yy1)
        union = areas[i] + areas[rest] - inter
        order = rest[np.where(union > 0, inter / union, 0.0) <= thr]
    return keep


class YoloHand21:
    def __init__(self, model_path, imgsz=640, conf=0.30, iou=0.45, providers=None, owner=None):
        import onnxruntime as ort
        self.owner = owner
        self.model_path = Path(model_path)
        if not self.model_path.is_file():
            raise ValueError(f'hand model not found: {self.model_path}')
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 0
        if os.environ.get('MS01_EXECUTION_PROVIDER') and providers is None:
            from gpu_runtime import create_session
            self.session = create_session(self.model_path, ort)
        else:
            self.session = ort.InferenceSession(str(self.model_path), sess_options=opts,
                                                providers=providers or ['CPUExecutionProvider'])
        self.input_name = self.session.get_inputs()[0].name
        self.outputs = [o.name for o in self.session.get_outputs()]
        # The exported ONNX has a fixed input side (256 for this model). Trust the
        # graph over the caller: letterboxing to the wrong size fails at runtime
        # with a shape mismatch, and the failure is not obvious in the UI.
        shape = self.session.get_inputs()[0].shape
        fixed = [d for d in shape[2:] if isinstance(d, int)]
        self.imgsz = int(fixed[0]) if fixed else int(imgsz)
        self.conf = float(conf)
        self.iou = float(iou)
        self.next_id = 1
        self.thr = 0.30
        self.ids = HandIds()
        self.metrics = dict(hand_mode='none', hand_ms=0.0, detected_hand_boxes=0)
        self.sha = hashlib.sha256(self.model_path.read_bytes()).hexdigest()

    def clear(self):
        self.metrics = dict(hand_mode='none', hand_ms=0.0, detected_hand_boxes=0)
        self.ids.clear()

    def _letterbox(self, rgb):
        h, w = rgb.shape[:2]
        r = min(self.imgsz / h, self.imgsz / w)
        nw, nh = round(w * r), round(h * r)
        resized = cv2.resize(rgb, (nw, nh), interpolation=cv2.INTER_LINEAR)
        px, py = self.imgsz - nw, self.imgsz - nh
        left, top = round(px / 2 - 0.1), round(py / 2 - 0.1)
        canvas = np.full((self.imgsz, self.imgsz, 3), 114, dtype=np.uint8)
        canvas[top:top + nh, left:left + nw] = resized
        return canvas, r, float(left), float(top)

    def _proposals(self):
        """Coarse hand boxes from the whole-body model, used as crop regions.

        The 71-point model locates a hand well enough to crop around it even though
        its 21 points are poor. That split is the whole point: coarse geometry from
        the big model, precise joints from this one at 320 px.
        """
        body = getattr(getattr(self, 'owner', None), 'yolo_body', None)
        boxes = []
        for hands in (getattr(body, 'last_hands', None) or []):
            for hand in hands:
                roi = hand.get('roi')
                if roi and (roi[2] - roi[0]) >= 12 and (roi[3] - roi[1]) >= 12:
                    boxes.append(roi)
        return boxes

    def _crop_detect(self, rgb, boxes, h, w, people):
        """Run the hand model on each crop and map the joints back to frame space."""
        details = []
        for x1, y1, x2, y2 in boxes:
            cw, ch = x2 - x1, y2 - y1
            pad = 0.30 * max(cw, ch)
            x1 = max(0, int(x1 - pad)); y1 = max(0, int(y1 - pad))
            x2 = min(w, int(x2 + pad)); y2 = min(h, int(y2 + pad))
            if x2 - x1 < 12 or y2 - y1 < 12:
                continue
            crop = rgb[y1:y2, x1:x2]
            canvas, r, px, py = self._letterbox(crop)
            tensor = np.ascontiguousarray(canvas[:, :, ::-1].transpose(2, 0, 1)[None], np.float32) / 255.0
            out = self.session.run(self.outputs, {self.input_name: tensor})[0]
            arr = np.asarray(out, np.float32)
            if arr.ndim == 3:
                arr = arr[0]
            if arr.shape[0] < arr.shape[1]:
                arr = arr.T
            if arr.shape[1] < 5 + 63:
                continue
            best = int(arr[:, 4].argmax())
            pts = arr[best, 5:5 + 63].reshape(21, 3).copy()
            pts[:, 0] = (pts[:, 0] - px) / r + x1
            pts[:, 1] = (pts[:, 1] - py) / r + y1
            pts[:, 0] /= w; pts[:, 1] /= h
            inside = (pts[:, 0] >= 0) & (pts[:, 0] <= 1) & (pts[:, 1] >= 0) & (pts[:, 1] <= 1)
            valid = [int(j) for j in range(21) if inside[j] and pts[j, 2] >= self.thr]
            if len(valid) < 8:
                continue
            xs, ys = pts[valid, 0], pts[valid, 1]
            pid, part = associate(pts, people, w, h)
            if pid is None:
                if people:
                    continue
                part = 'unassigned'
            details.append(dict(
                kind='hand', hand_id=self.ids.get(pid, part), person_id=pid, part=part,
                points=np.column_stack([np.clip(pts[:, :2], 0, 1), np.zeros(21)]).tolist(),
                point_scores=pts[:, 2].tolist(), point_score_threshold=self.thr,
                valid_indices=valid, z_available=False,
                model='YOLO11s-pose hand21 thermal (crop)', source='yolo_thermal_crop',
                detection_source='body_roi', state='observed', age_ms=0.0,
                point_schema='hand21',
                roi=[int(xs.min() * w), int(ys.min() * h), int(xs.max() * w), int(ys.max() * h)]))
            self.next_id += 1
        return details

    def process(self, rgb, people, now, refresh=True):
        started = time.perf_counter()
        h, w = rgb.shape[:2]
        boxes = self._proposals()
        if boxes:
            details = self._crop_detect(rgb, boxes, h, w, people)
            self.metrics = dict(hand_mode='yolo_thermal_crop',
                                hand_ms=round((time.perf_counter() - started) * 1000, 1),
                                detected_hand_boxes=len(details))
            return details
        canvas, r, px, py = self._letterbox(rgb)
        tensor = np.ascontiguousarray(canvas[:, :, ::-1].transpose(2, 0, 1)[None], np.float32) / 255.0
        out = self.session.run(self.outputs, {self.input_name: tensor})[0]
        arr = np.asarray(out, np.float32)
        if arr.ndim == 3:
            arr = arr[0]
        if arr.shape[0] < arr.shape[1]:
            arr = arr.T
        cols = arr.shape[1]
        kpts = (cols - 5) // 3
        if kpts != 21:
            raise ValueError(f'hand model emits {kpts} keypoints, expected 21')
        boxes = arr[:, :4].copy()
        scores = arr[:, 4]
        points = arr[:, 5:5 + 63].reshape(-1, 21, 3)
        # xywh -> xyxy in letterbox space, then back to the frame
        boxes = np.stack([boxes[:, 0] - boxes[:, 2] / 2, boxes[:, 1] - boxes[:, 3] / 2,
                          boxes[:, 0] + boxes[:, 2] / 2, boxes[:, 1] + boxes[:, 3] / 2], 1)
        keep = scores >= self.conf
        details = []
        if keep.any():
            boxes, scores, points = boxes[keep], scores[keep], points[keep]
            for i in _nms(boxes, scores, self.iou):
                box = boxes[i]
                box[[0, 2]] = (box[[0, 2]] - px) / r
                box[[1, 3]] = (box[[1, 3]] - py) / r
                if (box[2] - box[0]) < 12 or (box[3] - box[1]) < 12:
                    continue
                pts = points[i].copy()
                pts[:, 0] = (pts[:, 0] - px) / r / w
                pts[:, 1] = (pts[:, 1] - py) / r / h
                inside = (pts[:, 0] >= 0) & (pts[:, 0] <= 1) & (pts[:, 1] >= 0) & (pts[:, 1] <= 1)
                valid = [int(j) for j in range(21) if inside[j] and pts[j, 2] >= 0.30]
                if len(valid) < 6:
                    continue
                pid, part = associate(pts, people, w, h)
                if pid is None:
                    if people:
                        continue
                    part = 'unassigned'
                details.append(dict(
                    kind='hand', hand_id=self.ids.get(pid, part), person_id=pid, part=part,
                    points=np.column_stack([np.clip(pts[:, :2], 0, 1), np.zeros(21)]).tolist(),
                    point_scores=pts[:, 2].tolist(), point_score_threshold=0.30,
                    valid_indices=valid, z_available=False,
                    model='YOLO11s-pose hand21 (thermal)', source='yolo_thermal_hand21',
                    detection_source='hand_detector', state='observed', age_ms=0.0,
                    point_schema='hand21',
                    roi=[int(max(0, box[0])), int(max(0, box[1])),
                         int(min(w, box[2])), int(min(h, box[3]))]))
                self.next_id += 1
        ms = (time.perf_counter() - started) * 1000.0
        self.metrics = dict(hand_mode='yolo_thermal', hand_ms=round(ms, 1),
                            detected_hand_boxes=len(details), hand_model_sha256=self.sha[:16])
        return details
