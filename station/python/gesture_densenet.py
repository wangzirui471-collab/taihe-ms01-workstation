"""DenseNet 手势分类器：输入 21 个手部关键点，输出 8 类手势概率。

为什么要它：原来的手势是几何规则（哪几根手指伸直），阈值是手调的，遇到
"拇指压住食指"这类边界动作只能返回"不确定"。DenseNet 在 HaGRID 的 21 点骨架
上学到的判据更细，且对红外/可见光的成像差异不敏感（输入是骨架图，不是原图）。

运行方式：模型缺失或加载失败时自动退回 gesture.classify 的规则，不影响主流程。
"""
import json
import math
from pathlib import Path

import cv2
import numpy as np

SIZE = 96
EXTENT = 2.2
BONES = [
    (0, 1, (180, 180, 180)), (1, 2, (255, 160, 60)), (2, 3, (255, 160, 60)), (3, 4, (255, 160, 60)),
    (0, 5, (180, 180, 180)), (5, 6, (80, 220, 80)), (6, 7, (80, 220, 80)), (7, 8, (80, 220, 80)),
    (5, 9, (180, 180, 180)), (9, 10, (60, 200, 255)), (10, 11, (60, 200, 255)), (11, 12, (60, 200, 255)),
    (9, 13, (180, 180, 180)), (13, 14, (255, 80, 255)), (14, 15, (255, 80, 255)), (15, 16, (255, 80, 255)),
    (13, 17, (180, 180, 180)), (17, 18, (255, 160, 80)), (18, 19, (255, 160, 80)), (19, 20, (255, 160, 80)),
    (0, 17, (180, 180, 180)),
]
JOINT_COLOR = (245, 245, 245)


def normalize(points):
    p = np.asarray(points, dtype=np.float32).reshape(-1, 2)[:21]
    if p.shape[0] < 21:
        return None
    wrist, mcp = p[0], p[9]
    v = mcp - wrist
    length = float(np.linalg.norm(v))
    if length < 1e-6:
        return None
    theta = -math.pi / 2 - math.atan2(float(v[1]), float(v[0]))
    c, s = math.cos(theta), math.sin(theta)
    rot = np.array([[c, -s], [s, c]], dtype=np.float32)
    return (p - wrist) @ rot.T / length


def render(points, size=SIZE):
    q = normalize(points)
    if q is None:
        return None
    xy = np.empty((21, 2), np.float32)
    xy[:, 0] = (q[:, 0] / (2 * EXTENT) + 0.5) * size
    xy[:, 1] = (0.5 - q[:, 1] / (2 * EXTENT)) * size
    img = np.zeros((size, size, 3), np.uint8)
    scale = size / 96.0
    for a, b, color in BONES:
        cv2.line(img, (int(round(xy[a, 0])), int(round(xy[a, 1]))),
                 (int(round(xy[b, 0])), int(round(xy[b, 1]))),
                 color, max(1, int(round(2 * scale))), cv2.LINE_AA)
    for i in range(21):
        cv2.circle(img, (int(round(xy[i, 0])), int(round(xy[i, 1]))),
                   max(1, int(round(2 * scale))), JOINT_COLOR, -1, cv2.LINE_AA)
    return img


class DenseNetGesture:
    def __init__(self, app_root):
        self.dir = Path(app_root) / "gesture-models"
        self.session = None
        self.labels = None
        self.failed = False
        self.last_error = ""

    def _load(self):
        if self.session is not None or self.failed:
            return
        try:
            meta = json.loads((self.dir / "gesture_densenet.labels.json").read_text(encoding="utf-8"))
            import onnxruntime as ort
            available = ort.get_available_providers()
            providers = [p for p in ("CUDAExecutionProvider", "CPUExecutionProvider") if p in available]
            opts = ort.SessionOptions()
            opts.log_severity_level = 3
            self.session = ort.InferenceSession(str(self.dir / "gesture_densenet.onnx"), opts,
                                                providers=providers)
            self.labels = list(meta["labels"])
            self.mean = np.array([0.485, 0.456, 0.406], np.float32).reshape(3, 1, 1)
            self.std = np.array([0.229, 0.224, 0.225], np.float32).reshape(3, 1, 1)
            print(f"GESTURE_DENSENET ready providers={self.session.get_providers()}", flush=True)
        except Exception as error:
            self.failed = True
            self.last_error = str(error)
            print("GESTURE_DENSENET unavailable: " + str(error), flush=True)

    def predict(self, points):
        """返回 (label, probability)；不可用时返回 None。"""
        self._load()
        if self.session is None:
            return None
        img = render(points)
        if img is None:
            return None
        x = img[:, :, ::-1].astype(np.float32) / 255.0          # BGR -> RGB
        x = (x.transpose(2, 0, 1) - self.mean) / self.std
        logits = self.session.run(None, {self.session.get_inputs()[0].name: x[None]})[0][0]
        logits = logits - logits.max()
        prob = np.exp(logits) / max(1e-9, np.exp(logits).sum())
        index = int(prob.argmax())
        return self.labels[index], float(prob[index])
