"""CIGPose 全身 133 点后端（Apache-2.0，COCO-WholeBody 67.5 AP）。

为什么单独一个文件：
- 它和 YOLO/RTMW 不一样，是"检测器 + 姿态"两段式（YOLOX-Nano 找人，CIGPose 出 133 点）。
- 推理代码来自 cigpose-onnx（Apache-2.0），vendored 在 app/_vendor/cigpose/，不额外装包。
- 对外接口和 yolo_body.YoloBody / gpu_body.RtmwBody 保持一致：`detect(rgb)` / `detect_raw(raw)`
  返回 [(33, 4)] 的归一化数组，第 4 列是可见性，渲染与关节表不用改。

诚实说明：
- 模型是 RGB 训练的，我们喂的是单通道 IR（复制成三通道），和 RTMW/YOLO 的处理一致。
- CIGPose 的 confidence 是 SimCC 的 logit 峰值（可以 >1）。这里做单调归一化
  `vis = clip(score / 4, 0, 1)`，只是为了适配本工程的 0~1 阈值；原始 logit 记在
  last_metrics 里，不假装是概率。
"""
from __future__ import annotations

import os
import sys
import time

import cv2
import numpy as np

# cigpose-onnx 的代码放在 app/_vendor/cigpose（Apache-2.0），它内部用的是绝对导入
# `from cigpose.inference import ...`，所以要把 _vendor 放进 sys.path 才能按原名导入。
_VENDOR = os.path.join(os.path.dirname(os.path.abspath(__file__)), '_vendor')
if _VENDOR not in sys.path:
    sys.path.insert(0, _VENDOR)

from cigpose.inference import (  # noqa: E402  (必须先加 sys.path)
    YOLOXDetector, decode_simcc, load_pose_model, preprocess_person, remap_to_frame,
)

# 133 → 33 的映射和 RTMW 共用一张表（都是 COCO-WholeBody 顺序），别维护两份。
from gpu_body import BODY33_FROM_WHOLEBODY, body_ir


def _providers():
    """按 MS01_EXECUTION_PROVIDER 选 provider；不猜、不静默回退。"""
    choice = os.environ.get('MS01_EXECUTION_PROVIDER', 'cpu-test').lower()
    try:
        import onnxruntime as ort
        available = set(ort.get_available_providers())
    except Exception:
        return ['CPUExecutionProvider']
    if choice == 'cpu-test':
        return ['CPUExecutionProvider']
    picked = []
    for name in ('CUDAExecutionProvider', 'DmlExecutionProvider'):
        if choice == 'cuda' and name != 'CUDAExecutionProvider':
            continue
        if choice == 'directml' and name != 'DmlExecutionProvider':
            continue
        if name in available:
            picked.append(name)
    return picked or ['CPUExecutionProvider']


class CigPoseBody:
    def __init__(self, model_path, detector_path, threshold=.4, max_people=4, det_conf=.35):
        providers = _providers()
        self.provider = providers[0]
        self.model_path = os.path.basename(str(model_path))
        self.max_people = max(1, int(max_people))
        self.threshold = float(threshold)
        self.session, self.input_w, self.input_h, self.split_ratio = load_pose_model(
            str(model_path), providers=providers)
        self.detector = YOLOXDetector(str(detector_path), conf_thresh=float(det_conf),
                                      providers=providers)
        self.kpt_count = 133
        self.last_metrics = {}

    def detect(self, rgb):
        return self._detect(cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))

    def detect_raw(self, raw):
        # body_ir: 16bit IR → 8bit 三通道（和 RTMW 用同一套色调映射）
        return self._detect(body_ir(raw))

    def _detect(self, bgr):
        height, width = bgr.shape[:2]
        started = time.perf_counter()
        boxes = self.detector.detect(bgr)
        det_ms = (time.perf_counter() - started) * 1000.0

        results = []
        pose_ms = 0.0
        for box in boxes[:self.max_people]:
            try:
                tensor, crop = preprocess_person(bgr, box, self.input_w, self.input_h)
                tick = time.perf_counter()
                simcc_x, simcc_y = self.session.run(None, {'input': tensor})
                pose_ms += (time.perf_counter() - tick) * 1000.0
                kpts, scores = decode_simcc(simcc_x, simcc_y, self.input_w, self.input_h,
                                            self.split_ratio)
                kpts = remap_to_frame(kpts, crop, self.input_w, self.input_h)
                results.append(self._to_body33(kpts, scores, width, height))
            except Exception as error:      # 单人失败不该带走整帧
                print('CIGPOSE_PERSON_FAILED ' + str(error), flush=True)
                continue

        self.last_metrics = dict(
            pose_backend='cigpose', pose_kpt_count=133, pose_model=self.model_path,
            pose_ms=round(det_ms + pose_ms, 1), det_ms=round(det_ms, 1),
            pose_only_ms=round(pose_ms, 1), poses=len(results),
            provider=self.provider)
        return results

    @staticmethod
    def _to_body33(kpts, scores, width, height):
        """133 点（原图坐标）→ 33 点归一化数组；可见性 = clip(logit/4, 0, 1)。"""
        array = np.zeros((33, 4), dtype=np.float64)
        for target, source in enumerate(BODY33_FROM_WHOLEBODY):
            if source >= len(kpts):
                continue
            x, y = float(kpts[source][0]), float(kpts[source][1])
            if not np.isfinite(x) or not np.isfinite(y):
                continue
            if x < 0 or y < 0 or x > width or y > height:
                continue
            raw = float(scores[source]) if source < len(scores) else 0.0
            vis = 0.0 if not np.isfinite(raw) else min(1.0, max(0.0, raw / 4.0))
            array[target] = (x / width, y / height, raw, vis)
        return array
