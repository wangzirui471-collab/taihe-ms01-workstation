"""RTMPose 26 点（Halpe26）人体检测与骨骼推理后端。

复用便携运行包中的 rtmlib（YOLOX + RTMPose）与 ONNX Runtime：
- 同时产出兼容下游 17 点/乒乓/区域计数的 (33, 4) MediaPipe 映射数组；
- 同时保留完整的官方 Halpe26 26 点归一化数组 (26, 4)，供上位机 26 点渲染与关节深度表展示。
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import cv2
import numpy as np

from gpu_body import PersonAdmission, body_ir, decode_person_boxes

_ROOT = Path(__file__).resolve().parent
for _name in ('hand21-deps', 'pose-win-deps', 'detail-win-deps'):
    _candidate = _ROOT / _name
    if _candidate.is_dir() and str(_candidate) not in sys.path:
        sys.path.append(str(_candidate))

# Halpe26 下标 -> MediaPipe 33 点下标（不虚构不存在的眼角/嘴角点）
HALPE26_TO_MEDIA_PIPE = {
    0: 0,    # 鼻子
    1: 2,    # 左眼
    2: 5,    # 右眼
    3: 7,    # 左耳
    4: 8,    # 右耳
    5: 11,   # 左肩
    6: 12,   # 右肩
    7: 13,   # 左肘
    8: 14,   # 右肘
    9: 15,   # 左腕
    10: 16,  # 右腕
    11: 23,  # 左髋
    12: 24,  # 右髋
    13: 25,  # 左膝
    14: 26,  # 右膝
    15: 27,  # 左脚踝
    16: 28,  # 右脚踝
    20: 31,  # 左大脚趾 -> foot_index
    21: 32,  # 右大脚趾 -> foot_index
    24: 29,  # 左脚跟
    25: 30,  # 右脚跟
}


def to_body33_and_26(points, scores, width: int, height: int):
    """将 Halpe26 像素坐标 (26, 2) 与置信度 (26,) 同步转为 (33, 4) 与 (26, 4) 归一化数组。"""
    pts = np.asarray(points, dtype=np.float64)
    sc = np.asarray(scores, dtype=np.float64)
    if (
        pts.shape != (26, 2)
        or sc.shape != (26,)
        or width <= 0
        or height <= 0
        or not np.isfinite(pts).all()
        or not np.isfinite(sc).all()
    ):
        raise ValueError(f'期望输入 (26, 2) 坐标与 (26,) 有限置信度，实际收到 {pts.shape} / {sc.shape}')

    nx = np.clip(pts[:, 0], 0.0, float(width)) / float(width)
    ny = np.clip(pts[:, 1], 0.0, float(height)) / float(height)
    conf = np.clip(sc, 0.0, 1.0)

    pose26 = np.zeros((26, 4), dtype=np.float64)
    pose26[:, 0] = nx
    pose26[:, 1] = ny
    pose26[:, 2] = 0.0
    pose26[:, 3] = conf

    pose33 = np.zeros((33, 4), dtype=np.float64)
    for src, dst in HALPE26_TO_MEDIA_PIPE.items():
        pose33[dst, 0] = nx[src]
        pose33[dst, 1] = ny[src]
        pose33[dst, 2] = 0.0
        pose33[dst, 3] = conf[src]
    return pose33, pose26


def _resolve_model_root(root) -> Path:
    if root:
        candidate = Path(root)
        if candidate.is_dir():
            return candidate
    asset_env = os.environ.get('MS01_ASSET_ROOT')
    candidates = []
    if asset_env:
        candidates.append(Path(asset_env) / 'body26-models')
    candidates.extend([
        _ROOT / 'body26-models',
        _ROOT.parent / 'models' / 'body26-models',
    ])
    for cand in candidates:
        if (cand / 'det' / 'model.onnx').is_file() and (cand / 'pose' / 'model.onnx').is_file():
            return cand
    for cand in candidates:
        if cand.is_dir():
            return cand
    return _ROOT.parent / 'models' / 'body26-models'


def _build_session(onnx_path: str, ort):
    if os.environ.get('MS01_EXECUTION_PROVIDER'):
        try:
            from gpu_runtime import create_session
            return create_session(onnx_path, ort)
        except ImportError:
            pass
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    return ort.InferenceSession(onnx_path, sess_options=options, providers=['CPUExecutionProvider'])


class RtmBody26:
    """YOLOX 人体检测 + RTMPose Halpe26 26 点骨骼推理后端。"""

    def __init__(self, root=None, threshold: float = 0.25, max_people: int = 4, required_hits: int = 1):
        import onnxruntime as ort
        from rtmlib import RTMPose, YOLOX

        model_root = _resolve_model_root(root)
        det_path = model_root / 'det' / 'model.onnx'
        pose_path = model_root / 'pose' / 'model.onnx'
        if not det_path.is_file():
            det_path = next(model_root.rglob('*yolox*.onnx'), det_path)
        if not pose_path.is_file():
            pose_path = next(model_root.rglob('*halpe26*.onnx'), pose_path)
        if not det_path.is_file() or not pose_path.is_file():
            raise ValueError(f'缺少 RTMPose 26 点模型文件：{det_path} / {pose_path}')

        self.det = YOLOX.__new__(YOLOX)
        self.det.onnx_model = str(det_path)
        self.det.model_input_size = (416, 416)
        self.det.mean = None
        self.det.std = None
        self.det.det_mode = 'human'
        self.det.nms_thr = 0.45
        self.det.score_thr = float(threshold)
        self.det.backend = 'onnxruntime'
        self.det.device = 'selected'
        self.det.session = _build_session(self.det.onnx_model, ort)

        self.pose = RTMPose.__new__(RTMPose)
        self.pose.onnx_model = str(pose_path)
        self.pose.model_input_size = (192, 256)
        self.pose.mean = (123.675, 116.28, 103.53)
        self.pose.std = (58.395, 57.12, 57.375)
        self.pose.to_openpose = False
        self.pose.backend = 'onnxruntime'
        self.pose.device = 'selected'
        self.pose.session = _build_session(self.pose.onnx_model, ort)

        self.threshold = float(threshold)
        self.max_people = max(1, int(max_people))
        self.admission = PersonAdmission(required_hits=required_hits)
        self.last_metrics = {}
        self.last_pose26_by_array_id = {}

    def detect_raw(self, raw):
        return self._detect(body_ir(raw))

    def detect(self, rgb):
        return self._detect(cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))

    def _detect(self, image):
        tick = time.perf_counter()
        self.last_pose26_by_array_id = {}
        tensor, ratio = self.det.preprocess(image)
        outputs = self.det.inference(tensor)[0]
        boxes, _scores = decode_person_boxes(outputs, self.det.model_input_size, ratio, self.threshold)
        boxes = boxes[:self.max_people]
        if len(boxes):
            boxes[:, 0::2] = np.clip(boxes[:, 0::2], 0, image.shape[1])
            boxes[:, 1::2] = np.clip(boxes[:, 1::2], 0, image.shape[0])
        accepted = self.admission.update(boxes, time.monotonic())
        current = [b.tolist() for b, ok in zip(boxes, accepted) if ok and min(b[2:] - b[:2]) >= 12]
        detector_ms = (time.perf_counter() - tick) * 1000.0
        result = []
        if current:
            points, confidence = self.pose(image, bboxes=current)
            h, w = image.shape[:2]
            for pts, sc in zip(points, confidence):
                arr33, arr26 = to_body33_and_26(pts, sc, w, h)
                self.last_pose26_by_array_id[id(arr33)] = arr26
                result.append(arr33)
        self.last_metrics = dict(
            pose_backend='rtmpose26_halpe',
            pose_kpt_count=26,
            body_person_boxes=len(boxes),
            body_confirmed_boxes=len(current),
            body_detector_threshold=self.threshold,
            body_detector_ms=round(detector_ms, 1),
            model_z_available=False,
            body_total_ms=round((time.perf_counter() - tick) * 1000.0, 1),
        )
        return result
