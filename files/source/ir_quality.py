"""Inspect raw IR ceiling plateaus; never infer clipping from a bright display."""
import numpy as np


def ir_quality(raw):
    peak=int(np.max(raw))
    ceiling=peak if peak in (4095,65535) else None
    return dict(raw_max=peak,ceiling_value=ceiling,
                clipped_pixel_fraction=float(np.mean(raw==ceiling)) if ceiling is not None else 0.)


def clipped_joint_indices(raw,points):
    quality=ir_quality(raw)
    if quality['ceiling_value'] is None:return []
    mask=raw==quality['ceiling_value'];height,width=raw.shape
    rejected=[]
    for i,p in enumerate(points):
        x,y=int(p[0]*(width-1)),int(p[1]*(height-1))
        if not 0<=x<width or not 0<=y<height:continue
        patch=mask[max(0,y-2):min(height,y+3),max(0,x-2):min(width,x+3)]
        if patch.mean()>=.8:rejected.append(i)
    return rejected
