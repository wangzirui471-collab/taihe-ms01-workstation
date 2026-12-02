"""SDK surface-range integration; does not turn inferred landmarks into truth."""
import numpy as np
from depth_fusion import annotate_points,sample_depth
from person_tracker import Detection
from person_features import extract_torso_descriptor
import partial_body


def body_ranges(pose,depth,scale_m=None,confidence=None,excluded_indices=()):
    if depth is None:
        return [dict(valid=False,raw_value=None,meters=None,source='MS01 SDK',reason='depth_not_available') for _ in pose]
    allowed=set(range(len(pose)))-set(excluded_indices)
    return annotate_points(pose,depth,valid_indices=allowed,visibility_threshold=.6,scale_m=scale_m,confidence=confidence)


def torso_range(pose,depth,scale_m=None):
    if depth is None or scale_m is None:return None
    values=[]
    for index in (11,12,23,24):
        if pose[index,3]<.65:continue
        result=sample_depth(depth,pose[index,:2],scale_m=scale_m)
        if result['valid']:values.append(result['meters'])
    if len(values)<2 or max(values)-min(values)>.3:return None
    return float(np.median(values))


def tracking_detection(ir,pose,depth_m=None):
    valid=np.isfinite(pose).all(axis=1)&(pose[:,3]>=.5)&((pose[:,:2]>=0)&(pose[:,:2]<=1)).all(axis=1)
    # A near-field upper body may leave only the two shoulders observed. That is
    # still one real person: dropping it turns the viewer blank exactly when the
    # user is closest. Two torso anchors or four head joints are the minimum.
    if valid.sum()<2:return None
    anchors=[i for i in (11,12,23,24) if valid[i]]
    if len(anchors)<2:
        # A close-up can show only the head. Four consistent head points are
        # enough to keep one stable ID instead of emitting nothing (or a new
        # ID every time the detector flickers). Confidence alone is not used.
        head=[i for i in range(11) if valid[i]]
        # Four points on furniture texture were enough to become a "person".
        # Require most of the head cluster and a real spatial extent instead.
        if len(head)<8:return None
        low=pose[head,:2].min(axis=0);high=pose[head,:2].max(axis=0)
        if np.linalg.norm(high-low)<.06:return None
        center=tuple(float(v) for v in pose[head,:2].mean(axis=0))
        return Detection((max(0.,low[0]-.025),max(0.,low[1]-.025),
                          min(1.,high[0]+.025),min(1.,high[1]+.025)),center,depth_m,())
    # In a close upper-body view, inferred/offscreen hips must not drag the
    # tracking center across the image when the visible shoulders stay still.
    stable=[11,12] if valid[11] and valid[12] else anchors
    center=tuple(float(v) for v in pose[stable,:2].mean(axis=0))
    low=pose[valid,:2].min(axis=0);high=pose[valid,:2].max(axis=0)
    box=(max(0.,low[0]-.025),max(0.,low[1]-.025),min(1.,high[0]+.025),min(1.,high[1]+.025))
    return Detection(box,center,depth_m,extract_torso_descriptor(ir,pose))


def renderable_pose(pose,aspect=4/3):
    """Hide joints that cannot belong to the person the model claims to see."""
    return partial_body.apply(pose,partial_body.analyse(pose,aspect))


def draw_ranges(canvas,points,records,prefix,color,mirror=False,occupied=None,indices=None,provisional=False):
    """Short labels in the existing black pane; Z lets the user hide clutter."""
    import cv2
    occupied=[] if occupied is None else occupied
    height,width=canvas.shape[:2]
    for index in (range(len(points)) if indices is None else indices):
        point=points[index]
        if not np.isfinite(point[:2]).all() or not (0<=point[0]<=1 and 0<=point[1]<=1):continue
        result=records[index]
        value=('--' if not result['valid'] else f"{'~' if provisional else ''}{result['meters']*100:.1f}cm" if result['meters'] is not None
               else f"{result['raw_value']:.0f}u")
        label=f'{prefix}{index}:{value}'
        x=int((1-point[0] if mirror else point[0])*(width-1));y=int(point[1]*(height-1))
        (tw,th),baseline=cv2.getTextSize(label,cv2.FONT_HERSHEY_SIMPLEX,.28,1)
        selected=None
        for dx,dy in ((5,-5),(5,13),(-tw-5,-5),(-tw-5,13)):
            tx=int(np.clip(x+dx,0,max(0,width-tw-1)));ty=int(np.clip(y+dy,th+1,height-baseline-1))
            box=(tx,ty-th-1,tx+tw,ty+baseline+1)
            if not any(min(box[2],b[2])>max(box[0],b[0]) and min(box[3],b[3])>max(box[1],b[1]) for b in occupied):
                selected=(tx,ty,box);break
        if selected is None:continue  # all values remain in JSON; do not overwrite another label
        tx,ty,box=selected;occupied.append(box)
        tone=color if result['valid'] else (130,130,130)
        cv2.putText(canvas,label,(tx,ty),cv2.FONT_HERSHEY_SIMPLEX,.28,tone,1,cv2.LINE_AA)
    return occupied
