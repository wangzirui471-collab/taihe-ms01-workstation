"""Render body/hand observations and same-frame SDK surface ranges."""
import time
import cv2,numpy as np

def skeleton(result,frame,rotation,hand_filter):
    from ms01_detail_viewer_v4 import CLASSIC_EDGES,PERSON_COLORS
    from full_hand21 import draw_hand21
    from pose_ranges import body_ranges,draw_ranges
    from depth_fusion import annotate_points
    from ir_depth_view import aligned_depth
    pane=np.zeros((480,640,3),dtype='uint8');raw=frame.ir;depth=aligned_depth(frame);confidence=frame.confidence
    if rotation:
        raw=np.rot90(raw,2)
        if depth is not None:depth=np.rot90(depth,2)
        if confidence is not None:confidence=np.rot90(confidence,2)
    people=[(p['id'],np.asarray(p['pose33'],dtype=float),None) for p in result['people']]
    hands=hand_filter.update(people,result['details'],time.monotonic(),raw=raw)
    occupied=[];exports=[]
    for pid,arr,_ in people:
        good=(arr[:,3]>=.6)&np.isfinite(arr).all(axis=1)&((arr[:,:2]>=0)&(arr[:,:2]<=1)).all(axis=1)
        good[17:23]=False;color=PERSON_COLORS[(pid-1)%len(PERSON_COLORS)]
        xy=(arr[:,:2]*[639,479]).astype(int)
        for a,b in CLASSIC_EDGES:
            if good[a] and good[b]:cv2.line(pane,tuple(xy[a]),tuple(xy[b]),color,2,cv2.LINE_AA)
        for i in np.flatnonzero(good):cv2.circle(pane,tuple(xy[i]),3,color,-1)
        if good.any():
            x,y=xy[np.flatnonzero(good)[0]];cv2.putText(pane,'ID '+str(pid),(min(540,max(0,x)),max(18,y-12)),cv2.FONT_HERSHEY_SIMPLEX,.55,color,1,cv2.LINE_AA)
        stability=result.get('body_stability',{});changed=stability.get(str(pid),stability.get(pid,{})).get('changed_indices',[])
        ranges=body_ranges(arr,depth,frame.depth_scale_m,confidence,excluded_indices=changed)
        occupied=draw_ranges(pane,arr,ranges,'B',color,occupied=occupied,indices=np.flatnonzero(good),provisional=True)
        exports.append(dict(id=pid,pose33=arr.tolist(),range33=ranges))
    for hand in hands:
        draw_hand21(pane,hand)
        hand['ranges21']=annotate_points(hand['points'],depth,valid_indices=hand['valid_indices'],scale_m=frame.depth_scale_m,confidence=confidence) if depth is not None else []
        if hand['ranges21']:occupied=draw_ranges(pane,hand['points'],hand['ranges21'],'H',(100,240,130),occupied=occupied,indices=hand['valid_indices'],provisional=True)
    return pane,exports,hands

