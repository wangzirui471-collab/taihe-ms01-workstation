"""Independent person detection and observed RTMW133 -> Body33 landmarks.

RTMLib supplies OpenMMLab preprocessing/decoding. No person box means no pose
inference: RTMPose's empty-box whole-image fallback is deliberately never used.
Model z is unavailable (zero), not a substitute for the paired SDK depth.
"""
from pathlib import Path
import time
import cv2
import numpy as np
from yolo_body import _nms

BODY33_FROM_WHOLEBODY = (
    0, 65, 1, 68, 62, 2, 59, 3, 4, 77, 71,
    5, 6, 7, 8, 9, 10, 111, 132, 99, 120, 95, 116,
    11, 12, 13, 14, 15, 16, 19, 22, 17, 20,
)


def to_body33(points, scores, width, height):
    points, scores = np.asarray(points), np.asarray(scores)
    if (points.shape != (133, 2) or scores.shape != (133,)
            or width <= 0 or height <= 0
            or not np.isfinite(points).all() or not np.isfinite(scores).all()):
        raise ValueError('Expected 133 finite observed whole-body keypoints')
    result = np.zeros((33, 4), dtype=float)
    result[:, :2] = points[list(BODY33_FROM_WHOLEBODY)] / [width, height]
    result[:, 3] = np.clip(scores[list(BODY33_FROM_WHOLEBODY)], 0, 1)
    return result


def decode_person_boxes(output, input_size, ratio, threshold=.25, iou=.45):
    values = np.array(output, dtype=np.float32, copy=True)
    if values.ndim != 3 or values.shape[0] != 1 or values.shape[-1] < 5 or ratio <= 0:
        raise ValueError('Invalid person detector output')
    if values.shape[-1] == 5:
        boxes, scores = values[0, :, :4] / ratio, values[0, :, 4]
    else:
        grids, strides = [], []
        for stride in (8, 16, 32):
            x, y = np.meshgrid(np.arange(input_size[1] // stride),
                               np.arange(input_size[0] // stride))
            grid = np.stack((x, y), -1).reshape(-1, 2)
            grids.append(grid)
            strides.append(np.full((len(grid), 1), stride))
        grid, stride = np.concatenate(grids), np.concatenate(strides)
        if values.shape[1] != len(grid):
            raise ValueError('Detector grid shape mismatch')
        center = (values[0, :, :2] + grid) * stride
        size = np.exp(np.clip(values[0, :, 2:4], -20, 20)) * stride
        boxes = np.concatenate((center-size/2, center+size/2), axis=1) / ratio
        # HumanArt model is a person-only detector; class zero is person.
        scores = values[0, :, 4] * values[0, :, 5]
    valid = (np.isfinite(boxes).all(axis=1) & np.isfinite(scores)
             & (scores >= threshold) & ((boxes[:, 2:]-boxes[:, :2]) > 0).all(axis=1))
    boxes, scores = boxes[valid], scores[valid]
    keep = _nms(boxes, scores, iou)
    return boxes[keep], scores[keep]


class PersonAdmission:
    """Confirm current boxes across frames without exporting cached coordinates."""
    def __init__(self, required_hits=3, max_age=.8):
        self.required_hits = required_hits
        self.max_age = max_age
        self.tracks = []

    def update(self, boxes, now):
        previous = [t for t in self.tracks if 0 <= now-t['time'] <= self.max_age]
        used, current, admitted = set(), [], []
        for box in boxes:
            box = np.asarray(box, dtype=float)
            candidates = []
            for index, track in enumerate(previous):
                if index in used:
                    continue
                old = track['box']
                intersection = float(np.prod(np.maximum(0, np.minimum(box[2:], old[2:])-np.maximum(box[:2], old[:2]))))
                union = float(np.prod(box[2:]-box[:2])+np.prod(old[2:]-old[:2])-intersection)
                overlap = intersection/max(1, union)
                if overlap >= .3:
                    candidates.append((overlap, index))
            hits = 1
            if candidates:
                _, index = max(candidates)
                used.add(index)
                hits += previous[index]['hits']
            current.append(dict(box=box.copy(), time=now, hits=hits))
            admitted.append(hits >= self.required_hits)
        self.tracks = current
        return admitted


def body_ir(raw):
    """Log tone for body detection preserves dark people beside near bright IR."""
    image = np.log1p(np.asarray(raw, dtype=np.float32))
    lo, hi = np.percentile(image, (1, 99.5))
    image = np.clip((image-lo)*255/max(.01, hi-lo), 0, 255).astype('uint8')
    return cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)


class RtmwBody:
    def __init__(self, root=None, threshold=.25, max_people=4, required_hits=3):
        from rtmlib import YOLOX, RTMPose
        from gpu_runtime import create_session
        root = Path(root) if root else Path(__file__).parent/'body-gpu-models'
        self.det = YOLOX.__new__(YOLOX)
        self.pose = RTMPose.__new__(RTMPose)
        for model, name, size, mean, std in (
            (self.det, 'person', (640,640), None, None),
            (self.pose, 'wholebody', (288,384), (123.675,116.28,103.53), (58.395,57.12,57.375)),
        ):
            model.onnx_model = str(root/name/'model.onnx')
            model.model_input_size = size
            model.mean, model.std = mean, std
            model.backend, model.device = 'onnxruntime', 'selected'
            model.session = create_session(model.onnx_model)
        self.pose.to_openpose = False
        self.threshold, self.max_people = threshold, max_people
        self.admission = PersonAdmission(required_hits)
        self.last_metrics = {}

    def detect_raw(self, raw):
        return self._detect(body_ir(raw))

    def detect(self, rgb):
        return self._detect(cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))

    def _detect(self, image):
        tick = time.perf_counter()
        tensor, ratio = self.det.preprocess(image)
        outputs = self.det.inference(tensor)[0]
        boxes, scores = decode_person_boxes(outputs, self.det.model_input_size, ratio, self.threshold)
        boxes, scores = boxes[:self.max_people], scores[:self.max_people]
        boxes[:, 0::2] = np.clip(boxes[:, 0::2], 0, image.shape[1])
        boxes[:, 1::2] = np.clip(boxes[:, 1::2], 0, image.shape[0])
        accepted = self.admission.update(boxes, time.monotonic())
        current = [b.tolist() for b, ok in zip(boxes, accepted) if ok and min(b[2:]-b[:2]) >= 12]
        detector_ms = (time.perf_counter()-tick)*1000
        result = []
        if current:
            points, confidence = self.pose(image, bboxes=current)
            result = [to_body33(p, s, image.shape[1], image.shape[0]) for p,s in zip(points,confidence)]
        self.last_metrics = dict(pose_backend='rtmw133_body33', body_person_boxes=len(boxes),
                                 body_confirmed_boxes=len(current), body_detector_threshold=self.threshold,
                                 body_detector_ms=round(detector_ms,1), model_z_available=False,
                                 body_total_ms=round((time.perf_counter()-tick)*1000,1))
        return result
