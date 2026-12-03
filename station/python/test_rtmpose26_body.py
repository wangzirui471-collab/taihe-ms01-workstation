"""RTMPose 26 点（Halpe26）后端模块单元测试与真实 ONNX 模型推理验证。"""

import os
from pathlib import Path
import sys
import unittest

import numpy as np

PYTHON_DIR = Path(__file__).resolve().parent
if str(PYTHON_DIR) not in sys.path:
    sys.path.insert(0, str(PYTHON_DIR))

from rtmpose26_body import HALPE26_TO_MEDIA_PIPE, RtmBody26, to_body33_and_26

REPO_MODELS = PYTHON_DIR.parent / "models" / "body26-models"
ARCHIVE_MODELS = Path(
    r"D:\CodexArchive\2026-10-22\https-github-com-ultralytics-ultralytics-https\outputs\windows_delivery\MS01_Windows_Portable\app\body26-models"
)
MODEL_ROOT = REPO_MODELS if (REPO_MODELS / "pose" / "model.onnx").is_file() else ARCHIVE_MODELS


class RtmBody26Tests(unittest.TestCase):
    def test_to_body33_and_26_mapping(self):
        pts = np.zeros((26, 2), dtype=np.float32)
        sc = np.full((26,), 0.85, dtype=np.float32)
        # 设置头顶(17)、左肩(5)、右脚跟(25)
        pts[17] = [320.0, 48.0]
        pts[5] = [256.0, 144.0]
        pts[25] = [384.0, 432.0]

        arr33, arr26 = to_body33_and_26(pts, sc, 640, 480)
        self.assertEqual(arr33.shape, (33, 4))
        self.assertEqual(arr26.shape, (26, 4))
        self.assertAlmostEqual(float(arr26[17, 0]), 0.5, places=4)
        self.assertAlmostEqual(float(arr26[17, 1]), 0.1, places=4)
        self.assertAlmostEqual(float(arr33[HALPE26_TO_MEDIA_PIPE[5], 0]), 0.4, places=4)
        self.assertAlmostEqual(float(arr33[HALPE26_TO_MEDIA_PIPE[25], 1]), 0.9, places=4)
        # 33 点里未映射的眼角/嘴角保持 0 置信度
        self.assertEqual(float(arr33[9, 3]), 0.0)

    def test_real_onnx_blank_returns_empty_without_ghost(self):
        if not (MODEL_ROOT / "pose" / "model.onnx").is_file():
            self.skipTest("缺少 body26-models 权重目录")
        os.environ.pop("MS01_EXECUTION_PROVIDER", None)
        backend = RtmBody26(root=MODEL_ROOT, threshold=0.30, max_people=4, required_hits=1)
        blank = np.zeros((480, 640, 3), dtype=np.uint8)
        res = backend.detect(blank)
        self.assertEqual(res, [])
        self.assertEqual(backend.last_metrics.get("pose_backend"), "rtmpose26_halpe")
        self.assertEqual(backend.last_metrics.get("pose_kpt_count"), 26)


if __name__ == "__main__":
    unittest.main()
