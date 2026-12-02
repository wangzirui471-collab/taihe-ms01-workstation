"""Fit complete aligned SDK planes to the existing 640x480 processing canvas.

The camera and original SDK packet are untouched. IR uses area sampling; depth
and confidence use nearest samples, so no interpolated physical ranges arise.
Normalized keypoint coordinates still refer to the complete input field of view.
"""
from dataclasses import replace
import cv2
import numpy as np
from live_frames import HEADER,PLANES


def fit_frame(frame):
    height,width=frame.ir.shape
    if width*3!=height*4:raise ValueError('Unsupported SDK aspect ratio; refusing to distort aligned planes')
    for plane in (frame.depth,frame.confidence):
        if plane is not None and plane.shape!=frame.ir.shape:
            raise ValueError('SDK planes must have matching shapes')
    if (height,width)==(480,640):return frame
    def resize(plane,mode):
        return cv2.resize(plane,(640,480),interpolation=mode) if plane is not None else None
    return replace(frame,ir=resize(frame.ir,cv2.INTER_AREA),depth=resize(frame.depth,cv2.INTER_NEAREST),
                   confidence=resize(frame.confidence,cv2.INTER_NEAREST))


def frame_packet(frame):
    height,width=frame.ir.shape
    ir=np.ascontiguousarray(frame.ir,dtype='<u2').tobytes()
    depth=np.ascontiguousarray(frame.depth,dtype='<u2').tobytes() if frame.depth is not None else b''
    confidence=np.ascontiguousarray(frame.confidence,dtype='<f4').tobytes() if frame.confidence is not None else b''
    planes=PLANES.pack(len(ir),len(depth),len(confidence),int(frame.depth_aligned),frame.depth_scale_m or 0.,0)
    data=planes+ir+depth+confidence
    return HEADER.pack(b'MSIR',2,width,height,len(data),frame.sequence,frame.timestamp,frame.captured_ns)+data
