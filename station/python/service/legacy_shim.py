"""Run the untouched 2026-10-29 legacy backend with only the SDK frame size fitted.

The legacy viewer rejects anything but 640x480; the camera negotiates 1280x960
planes. This shim resizes in memory (IR area sampling, depth/confidence nearest)
and leaves models, thresholds, drawing and output protocol untouched.
"""
import os
import runpy
import sys
from dataclasses import replace
from pathlib import Path

LEGACY = Path(sys.argv[1]).resolve()
args = sys.argv[2:]
sys.path[:0] = [str(LEGACY / 'app'), str(LEGACY / 'app/pose-win-deps'), str(LEGACY / 'app/hand21-deps')]

import cv2
import live_frames

_original_decode = live_frames.decode_frame


def decode_fitted(blob):
    frame = _original_decode(blob)
    if frame.ir.shape == (960, 1280):
        def fit(plane, interpolation):
            return cv2.resize(plane, (640, 480), interpolation=interpolation) if plane is not None else None
        return replace(frame,
                       ir=fit(frame.ir, cv2.INTER_AREA),
                       depth=fit(frame.depth, cv2.INTER_NEAREST),
                       confidence=fit(frame.confidence, cv2.INTER_NEAREST))
    return frame


live_frames.decode_frame = decode_fitted
print('LEGACY_SHIM 1280x960 -> 640x480 (IR area, depth/confidence nearest)', flush=True)
sys.argv = [str(LEGACY / 'app/ms01_detail_viewer_v4.py'), *args]
runpy.run_path(sys.argv[0], run_name='__main__')
