"""Repair crossed ankle assignments only when the current IR supports both shins.

No x-order rule, cached limbs, new coordinates or altered confidence values.
An ambiguous silhouette leaves the model output unchanged.
"""
import cv2
import numpy as np

LEFT=(27,29,31)
RIGHT=(28,30,32)


def _intersects(a,b,c,d):
    def side(p,q,r):
        u,v=q-p,r-p
        return u[0]*v[1]-u[1]*v[0]
    return side(a,b,c)*side(a,b,d)<0 and side(c,d,a)*side(c,d,b)<0


def refine_legs(raw,pose):
    """Return a copy and auditable evidence for an optional whole-foot swap."""
    out=pose.copy()
    info={'corrected':False,'source':'pose'}
    h,w=raw.shape
    indices=[25,26,*LEFT,*RIGHT]
    values=pose[indices]
    if (not np.isfinite(values).all() or np.any(values[:,3]<.5)
            or np.any(values[:,:2]<0) or np.any(values[:,:2]>1)):
        return out,info
    xy=pose[:,:2]*[w-1,h-1]
    if (not _intersects(xy[25],xy[27],xy[26],xy[28])
            or np.linalg.norm(xy[25]-xy[26])<8):
        return out,info
    lo=np.maximum(np.floor(np.min(xy[25:33],axis=0)-20),0).astype(int)
    hi=np.minimum(np.ceil(np.max(xy[25:33],axis=0)+20),[w-1,h-1]).astype(int)
    roi=raw[lo[1]:hi[1]+1,lo[0]:hi[0]+1].astype(float)
    if roi.size<64:return out,info
    low,high=np.percentile(roi,(10,90))
    if high-low<5:return out,info
    gray=np.clip((raw.astype(float)-low)*255/(high-low),0,255).astype('uint8')
    threshold,_=cv2.threshold(gray[lo[1]:hi[1]+1,lo[0]:hi[0]+1],0,255,cv2.THRESH_BINARY+cv2.THRESH_OTSU)
    def support(k,j):
        if np.linalg.norm(xy[j]-xy[k])<12:return 0.
        p=np.rint(xy[k]+np.linspace(.15,.85,45)[:,None]*(xy[j]-xy[k])).astype(int)
        return float(np.mean(gray[p[:,1],p[:,0]]>threshold))
    direct=[support(25,27),support(26,28)]
    alternate=[support(25,28),support(26,27)]
    info.update(direct_support=direct,alternate_support=alternate)
    # Both replacement shins need strong evidence, each must improve, and the
    # aggregate improvement must be large. A crossing by itself never triggers it.
    if (min(alternate)>=.75 and min(np.array(alternate)-direct)>=.15
            and np.mean(alternate)-np.mean(direct)>=.30):
        out[list(LEFT+RIGHT)]=pose[list(RIGHT+LEFT)]
        info.update(corrected=True,source='IR_ankle_pairing',
                    original_foot_points=pose[list(LEFT+RIGHT)].tolist(),
                    foot_indices=list(LEFT+RIGHT))
    return out,info
