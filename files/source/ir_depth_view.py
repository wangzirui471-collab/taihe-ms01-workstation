"""One scene: IR texture, aligned same-packet SDK depth color and observations.

No depth hole filling, temporal depth reuse, pixel resizing or confidence guesses.
Callers must rotate/mirror both planes together and supply already aligned SDK
arrays. Colors use a fixed range, so scene changes do not change distance colors.
"""
import cv2
import numpy as np

def aligned_depth(frame):
    return frame.depth if frame.depth_aligned else None


def fuse_ir_depth(ir,depth,scale_m=None,alpha=.4):
    ir=np.asarray(ir)
    if ir.ndim!=3 or ir.shape[2]!=3 or ir.dtype!=np.uint8 or not 0<=alpha<=1:
        raise ValueError('Expected uint8 three-channel IR and alpha within 0..1')
    image=ir.copy()
    info=dict(valid_pixels=0,unit='cm' if scale_m is not None else 'SDK raw',
              maximum=500 if scale_m is not None else 5000,available=False)
    if depth is None:return image,info
    depth=np.asarray(depth)
    if depth.shape!=ir.shape[:2]:raise ValueError('Aligned IR/depth shapes must match')
    if scale_m is not None and (not np.isfinite(scale_m) or scale_m<=0):
        raise ValueError('Depth scale must be positive and finite')
    valid=np.isfinite(depth)&(depth>0)&(depth!=65535)
    value=depth.astype('float32')*(scale_m*100 if scale_m is not None else 1)
    value=np.nan_to_num(value,nan=0,posinf=0,neginf=0)
    gray=np.clip(value*255/info['maximum'],0,255).astype('uint8')
    color=cv2.applyColorMap(gray,cv2.COLORMAP_TURBO)
    blend=cv2.addWeighted(ir,1-alpha,color,alpha,0)
    image[valid]=blend[valid]
    info.update(valid_pixels=int(valid.sum()),available=bool(valid.any()))
    return image,info


def fused_scene(ir,depth,scale_m=None,skeleton=None,mirror=False):
    if mirror:
        ir=ir[:,::-1]
        if depth is not None:depth=depth[:,::-1]
    image,info=fuse_ir_depth(ir,depth,scale_m)
    if skeleton is not None:
        if skeleton.shape!=image.shape:raise ValueError('Skeleton must match the same input frame')
        mask=np.any(skeleton!=0,axis=2)
        image[mask]=skeleton[mask]
    return image,info


def fused_canvas(classic,ir,depth,scale_m=None,mirror=False,status=''):
    h,w=ir.shape[:2]
    image,info=fused_scene(ir,depth,scale_m,classic[32:32+h,w:2*w],mirror)
    canvas=np.zeros((h+112,w,3),dtype='uint8');canvas[32:32+h]=image
    cv2.putText(canvas,'IR texture + SDK depth + skeleton (same frame)',(10,22),
                cv2.FONT_HERSHEY_SIMPLEX,.48,(230,230,230),1,cv2.LINE_AA)
    cv2.putText(canvas,status[:110],(10,h+52),cv2.FONT_HERSHEY_SIMPLEX,.34,(235,235,235),1,cv2.LINE_AA)
    if info['available']:
        bar=np.linspace(0,255,240,dtype='uint8')[None].repeat(10,axis=0)
        canvas[h+64:h+74,12:252]=cv2.applyColorMap(bar,cv2.COLORMAP_TURBO)
        text='0 to '+str(info['maximum'])+' '+info['unit']
        if scale_m is not None:text+=' (scale check pending)'
        cv2.putText(canvas,text,(266,h+73),cv2.FONT_HERSHEY_SIMPLEX,.4,(235,235,235),1,cv2.LINE_AA)
    else:
        cv2.putText(canvas,'Depth unavailable: IR retained, no invented range',(12,h+73),
                    cv2.FONT_HERSHEY_SIMPLEX,.42,(200,210,240),1,cv2.LINE_AA)
    cv2.putText(canvas,'R rotate | M mirror | N numbers | Z ranges | Q / Esc exit',(12,h+101),
                cv2.FONT_HERSHEY_SIMPLEX,.39,(220,220,220),1,cv2.LINE_AA)
    return canvas
