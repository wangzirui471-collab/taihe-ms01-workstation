"""YOLO26 pose (ONNX) body backend for the live MS01 viewer.

Why a separate module: the delivered Windows runtime has ONNX Runtime and OpenCV
but no torch/ultralytics, so a trained `best.pt` can never load in the field. The
model is exported to ONNX on a training machine and decoded here.

Contract with the rest of the viewer: `detect(rgb)` returns a list of (33, 4)
float arrays shaped exactly like `ms01_live_v2.to_array()` output, i.e.
`[x_normalized, y_normalized, z_relative, visibility]`, so the existing tracker,
leg refinement, depth annotation and drawing code keep working unchanged.

Two model shapes are accepted:

* 33 keypoints in the project's MediaPipe order  -> used as-is.
* 17 keypoints in COCO order (official baseline)  -> mapped onto the 17 matching
  MediaPipe indices; the other 16 points are emitted with visibility 0. This is a
  baseline, **not** an interpolation of a 33-point model.

`z` is always 0.0: the model has no depth, and the viewer's `model_z` must stay
"model estimate", never ToF depth.
"""

from __future__ import annotations

import hashlib
import os
import sys
import time
from pathlib import Path

import cv2
import numpy as np

# The delivered package keeps ONNX Runtime in a side dependency folder (the same
# one rtm_hand21 uses). Append, never prepend, so the app's own numpy stays first.
_ROOT = Path(__file__).resolve().parent
for _name in ('hand21-deps', 'pose-win-deps', 'detail-win-deps'):
    _candidate = _ROOT / _name
    if _candidate.is_dir() and str(_candidate) not in sys.path:
        sys.path.append(str(_candidate))

# COCO-17 index -> MediaPipe-33 index. Eyes/ears/eye-corners that have no exact
# COCO counterpart are left unmapped on purpose instead of being guessed.
COCO_TO_MEDIA_PIPE = {
    0: 0,    # nose
    1: 2,    # left_eye
    2: 5,    # right_eye
    3: 7,    # left_ear
    4: 8,    # right_ear
    5: 11,   # left_shoulder
    6: 12,   # right_shoulder
    7: 13,   # left_elbow
    8: 14,   # right_elbow
    9: 15,   # left_wrist
    10: 16,  # right_wrist
    11: 23,  # left_hip
    12: 24,  # right_hip
    13: 25,  # left_knee
    14: 26,  # right_knee
    15: 27,  # left_ankle
    16: 28,  # right_ankle
}


def _nms(boxes: np.ndarray, scores: np.ndarray, iou_threshold: float) -> list[int]:
    if not len(boxes):
        return []
    x1, y1, x2, y2 = boxes[:, 0], boxes[:, 1], boxes[:, 2], boxes[:, 3]
    areas = np.maximum(0.0, x2 - x1) * np.maximum(0.0, y2 - y1)
    order = scores.argsort()[::-1]
    keep: list[int] = []
    while order.size:
        index = int(order[0])
        keep.append(index)
        if order.size == 1:
            break
        rest = order[1:]
        xx1 = np.maximum(x1[index], x1[rest])
        yy1 = np.maximum(y1[index], y1[rest])
        xx2 = np.minimum(x2[index], x2[rest])
        yy2 = np.minimum(y2[index], y2[rest])
        inter = np.maximum(0.0, xx2 - xx1) * np.maximum(0.0, yy2 - yy1)
        union = areas[index] + areas[rest] - inter
        iou = np.where(union > 0, inter / union, 0.0)
        order = rest[iou <= iou_threshold]
    return keep


def to_media_pipe(points: np.ndarray, kpts: int, width: int, height: int) -> np.ndarray:
    """Convert decoded keypoints (N,3) in pixels to a (33,4) MediaPipe-shaped array.

    Kept as a free function so the mapping contract can be tested without a model.
    33-point input is used directly; 17-point input fills only the indices that
    exist in both conventions and leaves the rest at 0 (not interpolated).
    """
    array = np.zeros((33, 4), dtype=np.float64)
    if kpts == 33:
        array[:, 0] = np.clip(points[:, 0], 0.0, width) / width
        array[:, 1] = np.clip(points[:, 1], 0.0, height) / height
        array[:, 2] = 0.0
        array[:, 3] = points[:, 2]
    elif kpts == 17:
        for source, target in COCO_TO_MEDIA_PIPE.items():
            array[target, 0] = np.clip(points[source, 0], 0.0, width) / width
            array[target, 1] = np.clip(points[source, 1], 0.0, height) / height
            array[target, 2] = 0.0
            array[target, 3] = points[source, 2]
    else:
        raise ValueError(f'model emits {kpts} keypoints; this viewer accepts 17 (baseline) or 33 (project)')
    return array


class YoloBody:
    """Decode a YOLO26-pose ONNX model into MediaPipe-shaped 33x4 arrays."""
    def __init__(self, model_path, imgsz: int = 640, conf: float = 0.25, iou: float = 0.45,
                 providers=None):
        import onnxruntime as ort  # noqa: PLC0415 - keeps import errors explicit

        self.model_path = Path(model_path)
        if not self.model_path.is_file():
            raise ValueError(f'pose model not found: {self.model_path}')
        options = ort.SessionOptions()
        options.intra_op_num_threads = 0
        if os.environ.get('MS01_EXECUTION_PROVIDER') and providers is None:
            from gpu_runtime import create_session
            self.session=create_session(self.model_path,ort)
        else:
            self.session = ort.InferenceSession(str(self.model_path), sess_options=options,
                                                providers=providers or ['CPUExecutionProvider'])
        self.input_name = self.session.get_inputs()[0].name
        self.output_names = [item.name for item in self.session.get_outputs()]
        self.imgsz = int(imgsz)
        self.conf = float(conf)
        self.iou = float(iou)
        self.kpt_count: int | None = None
        self.model_sha256 = hashlib.sha256(self.model_path.read_bytes()).hexdigest()
        self.last_metrics: dict = dict(pose_backend='yolo', pose_kpt_count=None,
                                       pose_model=self.model_path.name)

    # -- preprocessing -----------------------------------------------------
    def _letterbox(self, image: np.ndarray):
        height, width = image.shape[:2]
        ratio = min(self.imgsz / height, self.imgsz / width)
        new_w, new_h = round(width * ratio), round(height * ratio)
        resized = cv2.resize(image, (new_w, new_h), interpolation=cv2.INTER_LINEAR)
        pad_w, pad_h = self.imgsz - new_w, self.imgsz - new_h
        left, top = round(pad_w / 2 - 0.1), round(pad_h / 2 - 0.1)
        right, bottom = round(pad_w / 2 + 0.1), round(pad_h / 2 + 0.1)
        canvas = np.full((self.imgsz, self.imgsz, 3), 114, dtype=np.uint8)
        canvas[top:top + new_h, left:left + new_w] = resized
        return canvas, ratio, float(left), float(top)

    # -- output decode -----------------------------------------------------
    def _decode(self, output: np.ndarray):
        array = np.asarray(output, dtype=np.float32)
        if array.ndim == 3:
            array = array[0]
        if array.shape[0] < array.shape[1]:
            array = array.T
        columns = array.shape[1]
        if (columns - 5) % 3 == 0:
            kpts = (columns - 5) // 3
            boxes_xywh = array[:, :4]
            scores = array[:, 4]
            rest = array[:, 5:]
        elif (columns - 6) % 3 == 0:
            kpts = (columns - 6) // 3
            boxes_xywh = None
            scores = array[:, 4]
            rest = array[:, 6:]
        else:
            raise ValueError(f'cannot infer keypoint count from ONNX output width {columns}')
        keypoints = rest.reshape(-1, kpts, 3)
        if boxes_xywh is not None:
            cx, cy, w, h = boxes_xywh[:, 0], boxes_xywh[:, 1], boxes_xywh[:, 2], boxes_xywh[:, 3]
            boxes = np.stack([cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2], axis=1)
        else:
            boxes = array[:, :4]
        return boxes, scores, keypoints, kpts

    # -- public API --------------------------------------------------------
    def detect(self, rgb: np.ndarray) -> list[np.ndarray]:
        """Return one (33, 4) array per detected person, in normalized image coords."""
        height, width = rgb.shape[:2]
        canvas, ratio, pad_x, pad_y = self._letterbox(rgb)
        tensor = np.ascontiguousarray(canvas[:, :, ::-1].transpose(2, 0, 1)[None], dtype=np.float32) / 255.0
        started = time.perf_counter()
        outputs = self.session.run(self.output_names, {self.input_name: tensor})
        boxes, scores, keypoints, kpts = self._decode(outputs[0])
        if kpts not in (17, 33):
            raise ValueError(f'model emits {kpts} keypoints; this viewer accepts 17 (baseline) or 33 (project)')
        self.kpt_count = kpts

        keep = scores >= self.conf
        results: list[np.ndarray] = []
        if keep.any():
            boxes, scores, keypoints = boxes[keep], scores[keep], keypoints[keep]
            for index in _nms(boxes, scores, self.iou):
                points = keypoints[index].copy()
                points[:, 0] = (points[:, 0] - pad_x) / ratio
                points[:, 1] = (points[:, 1] - pad_y) / ratio
                results.append(to_media_pipe(points, kpts, width, height))
        elapsed = (time.perf_counter() - started) * 1000.0
        self.last_metrics = dict(pose_backend='yolo', pose_kpt_count=kpts, pose_ms=round(elapsed, 1),
                                 pose_model=self.model_path.name, pose_model_sha256=self.model_sha256,
                                 pose_instances=len(results))
        return results
