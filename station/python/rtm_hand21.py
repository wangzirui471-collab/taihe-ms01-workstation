"""Independent RTMDet + RTMPose hand detection, bounded per-frame articulation.

Body landmarks are used only for optional person ownership. A missing body or
ambiguous wrist never prevents drawing a separately numbered hand track.
"""
from pathlib import Path
import os,sys,time
import numpy as np
from detail_geometry import associate,hand_box


def nearest_person(point, people):
    """离手最近的人。返回 (距离, pid, pose)，pose 用来判左右。"""
    best = None
    for pid, arr, _ in people:
        if arr is None or len(arr) < 7:
            continue
        ls, rs = arr[5], arr[6]
        if ls[3] >= .2 and rs[3] >= .2:
            cx, cy = (ls[0] + rs[0]) * .5, (ls[1] + rs[1]) * .5
        else:
            vis = np.asarray(arr)[np.asarray(arr)[:, 3] >= .2]
            if len(vis) == 0:
                continue
            cx, cy = float(vis[:, 0].mean()), float(vis[:, 1].mean())
        d = float(np.hypot(point[0] - cx, point[1] - cy))
        if best is None or d < best[0]:
            best = (d, pid, arr)
    return best


def side_from_shoulders(point, arr):
    """用左肩 -> 右肩的向量判断手在身体哪一侧；画面旋转 180°、镜像都不影响。"""
    if arr is None or len(arr) < 7:
        return None
    ls, rs = arr[5], arr[6]
    if ls[3] < .2 or rs[3] < .2:
        return None
    vx, vy = float(rs[0] - ls[0]), float(rs[1] - ls[1])
    if abs(vx) + abs(vy) < 1e-6:
        return None
    dot = ((point[0] - (ls[0] + rs[0]) * .5) * vx
           + (point[1] - (ls[1] + rs[1]) * .5) * vy)
    return 'right' if dot >= 0 else 'left'


def same_hand_points(a,sa,b,sb):
    """Only near-identical reliable wrist/palm AND finger shapes are duplicates."""
    a,b=np.asarray(a),np.asarray(b)
    common=(np.asarray(sa)>=.5)&(np.asarray(sb)>=.5)
    palm=np.array([0,5,9,13,17]);good_palm=palm[common[palm]]
    if common.sum()<12 or len(good_palm)<4:return False
    span=min(float(np.max(np.ptp(a[common],axis=0))),float(np.max(np.ptp(b[common],axis=0))))
    tolerance=max(1.5,span*.04)
    delta=np.linalg.norm(a-b,axis=1)
    return np.max(delta[good_palm])<=tolerance and np.sqrt(np.mean(delta[common]**2))<=tolerance


def load_models():
    here=Path(__file__).resolve().parent
    asset_env=os.environ.get('MS01_ASSET_ROOT')
    roots=[Path(asset_env)] if asset_env else []
    if here not in roots:roots.append(here)
    for r in roots:
        deps=r/'hand21-deps'
        if deps.is_dir() and str(deps) not in sys.path:sys.path.insert(0,str(deps))
    import onnxruntime as ort
    from rtmlib import RTMDet,RTMPose
    folder=next((r/'hand21-models' for r in roots if (r/'hand21-models').is_dir()),here/'hand21-models')
    det_path=folder/'det/model.onnx'
    pose_path=folder/'pose/model.onnx'
    if not det_path.is_file():det_path=next((folder/'rtmdet_nano_8xb32-300e_hand-267f9c8f').rglob('*.onnx'))
    if not pose_path.is_file():pose_path=next((folder/'rtmpose-m_simcc-hand5_pt-aic-coco_210e-256x256-74fb594_20230320').rglob('*.onnx'))
    det=RTMDet(str(det_path),model_input_size=(320,320),backend='onnxruntime',device='cpu')
    pose=RTMPose(str(pose_path),model_input_size=(256,256),backend='onnxruntime',device='cpu')
    options=ort.SessionOptions();options.intra_op_num_threads=2;options.inter_op_num_threads=1
    for model in (det,pose):
        if os.environ.get('MS01_EXECUTION_PROVIDER'):
            from gpu_runtime import create_session
            model.session=create_session(model.onnx_model,ort)
        else:
            model.session=ort.InferenceSession(model.onnx_model,sess_options=options,providers=['CPUExecutionProvider'])
    return det,pose


class RTMHand21:
    def __init__(self,detector=None,pose_model=None,budget=1,local_search=True):
        self.det,self.pose=(detector,pose_model) if detector is not None else load_models()
        self.budget=max(1,int(budget));self.tracks={};self.next_id=1
        self.previous_gray=None;self.previous_at=None;self.metrics={}
        self.local_search=local_search;self.search_at=-float('inf');self.search_index=0;self.search_attempt=0
        self.flow_ttl=.9

    def clear(self):
        self.tracks.clear();self.previous_gray=None;self.previous_at=None
        self.search_at=-float('inf');self.search_index=0;self.search_attempt=0
        self.metrics=dict(hand_calls=0,hand_ms=0.,hand_mode='none',detected_hand_boxes=0)

    @staticmethod
    def match_cost(a,b):
        a,b=np.asarray(a),np.asarray(b)
        distance=np.linalg.norm((a[:2]+a[2:]-b[:2]-b[2:])/2)
        reach=max(32,float(max(a[2:]-a[:2]))*.55)
        return distance/reach if distance<reach else None

    def process(self,rgb,people,now,refresh=True):
        import cv2
        started=time.perf_counter();height,width=rgb.shape[:2]
        bgr=cv2.cvtColor(rgb,cv2.COLOR_RGB2BGR);gray=cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY)
        # Cadence applies to neural inference only. Every intervening image
        # still has to pass bidirectional optical flow and the original TTL.
        # Empty/expired tracks must not postpone discovery of a new hand.
        refresh=bool(refresh or not self.tracks)
        tick=time.perf_counter()
        boxes=np.asarray(self.det(bgr)).reshape(-1,4) if refresh else np.empty((0,4))
        det_ms=(time.perf_counter()-tick)*1000 if refresh else 0.
        # Reject boxes that cover most of the frame: the RTMDet hand model
        # fires on the whole IR scene in low-contrast rooms, which produced a
        # bogus 21-point "hand" with no body. A real hand is never ~97% wide.
        boxes=[box for box in boxes if np.isfinite(box).all() and min(box[2:]-box[:2])>=12
               and (box[2]-box[0])<=width*.6 and (box[3]-box[1])<=height*.6
               and (box[2]-box[0])*(box[3]-box[1])<=width*height*.3]
        detected_count=len(boxes)
        detector_calls=int(refresh)
        sources=['hand_detector']*len(boxes)
        def covered(candidate):
            for box in boxes:
                sizes=[max(1,float(np.prod(b[2:]-b[:2]))) for b in (candidate,box)]
                if max(sizes)>4*min(sizes):continue
                intersection=np.prod(np.maximum(0,np.minimum(candidate[2:],box[2:])-np.maximum(candidate[:2],box[:2])))
                if intersection/max(1,min(np.prod(candidate[2:]-candidate[:2]),np.prod(box[2:]-box[:2])))>.35:
                    return True
            return False
        # A small current-frame search improves scale without weakening score
        # thresholds. One extra detector call per .35s, never all tiles per frame.
        if refresh and self.local_search and now-self.search_at>=.35:
            self.search_at=now;tw=min(width,round(width*.6));th=min(height,round(height*2/3))
            tiles=((0,0),(width-tw,0),(0,height-th),(width-tw,height-th))
            hints=[t for t in self.tracks.values() if now-t['fresh']<=.45
                   and not any(self.match_cost(t['box'],b) is not None for b in boxes)]
            if hints and self.search_attempt%2:
                hint=min(hints,key=lambda t:t['seen']);box=hint.get('pose_box',hint['box'])
                center=(box[:2]+box[2:])/2
                x=int(np.clip(center[0]-tw/2,0,width-tw));y=int(np.clip(center[1]-th/2,0,height-th))
            else:
                x,y=tiles[self.search_index%len(tiles)];self.search_index+=1
            self.search_attempt+=1
            tick=time.perf_counter();local=np.asarray(self.det(bgr[y:y+th,x:x+tw])).reshape(-1,4)
            det_ms+=(time.perf_counter()-tick)*1000;detector_calls+=1
            for candidate in local:
                candidate=candidate+[x,y,x,y]
                if (np.isfinite(candidate).all() and min(candidate[2:]-candidate[:2])>=12
                        and (candidate[2]-candidate[0])<=width*.6 and (candidate[3]-candidate[1])<=height*.6
                        and not covered(candidate)):
                    boxes.append(candidate);sources.append('local_hand_detector')
        # RGB-trained palm detection misses curled/side-facing IR hands. A
        # body wrist supplies a proposal, not artificial finger coordinates:
        # RTMPose still has to estimate the current 21 joints and pass scores.
        for _,arr,_ in people if refresh else []:
            for side in ('left','right'):
                candidate=hand_box(arr,side,width,height)
                if candidate:
                    candidate=np.asarray(candidate,dtype=float)
                    box_w=candidate[2]-candidate[0];box_h=candidate[3]-candidate[1]
                    if (not covered(candidate) and box_w<=width*.6 and box_h<=height*.6
                            and box_w*box_h<=width*height*.3):
                        boxes.append(candidate);sources.append('body_wrist_proposal')
        # Limit total per-frame work and retained independent hand tracks.
        boxes=boxes[:8];sources=sources[:8]
        self.tracks={i:t for i,t in self.tracks.items()
                     if now-max(t['seen'],t['fresh'],t.get('position_at',-float('inf')))<=.45}
        pairs=[]
        for i,track in self.tracks.items():
            for j,box in enumerate(boxes):
                cost=self.match_cost(track['box'],box)
                if cost is not None:pairs.append((cost,i,j))
        used_ids=set();used_boxes=set();active=[]
        for cost,i,j in sorted(pairs):
            if i in used_ids or j in used_boxes:continue
            used_ids.add(i);used_boxes.add(j)
            track=self.tracks[i];track.update(box=boxes[j],proposal_source=sources[j])
            if sources[j]!='recent_hand_roi':track['seen']=now
            active.append(track)
        # A recent pose ROI belongs to its original track. Only add one after
        # matching current detections, so it cannot become a second hand ID.
        for i,track in self.tracks.items():
            if i in used_ids or track['points'] is None or len(boxes)>=8:continue
            candidate=np.asarray(track.get('pose_box',track['box']),dtype=float)
            if covered(candidate):continue
            j=len(boxes);boxes.append(candidate);sources.append('recent_hand_roi')
            track.update(box=candidate,proposal_source='recent_hand_roi')
            used_ids.add(i);used_boxes.add(j);active.append(track)
        for j,box in enumerate(boxes):
            if j not in used_boxes:
                i=self.next_id;self.next_id+=1
                track=dict(id=i,box=box,seen=now,fresh=-float('inf'),attempt=-float('inf'),points=None,
                           proposal_source=sources[j])
                self.tracks[i]=track;active.append(track)
        selected=sorted(active,key=lambda t:(t['attempt'],t['id']))[:self.budget] if refresh else []
        selected_ids={t['id'] for t in selected};details=[];pose_ms=0.;pose_calls=0
        anchors=[]
        for pid,arr,_ in people:
            for side,i in (('left',15),('right',16)):
                if arr[i,3]>=.3 and 0<=arr[i,0]<=1 and 0<=arr[i,1]<=1:
                    anchors.append((pid,side,float(arr[i,0]),float(arr[i,1]),.18))
        for track in active:
            tracked=False;refreshed=False;old=track['points']
            if track['id'] in selected_ids:
                track['attempt']=now
                if os.environ.get('MS01_DEBUG_HAND_BOXES')=='1':
                    print('HAND_BOX',track['id'],track['proposal_source'],track['box'].tolist(),flush=True)
                tick=time.perf_counter();keypoints,scores=self.pose(bgr,bboxes=[track['box'].tolist()])
                pose_ms+=(time.perf_counter()-tick)*1000;pose_calls+=1
                points=np.asarray(keypoints[0],dtype=float);score=np.asarray(scores[0],dtype=float)
                rejected=(points.shape!=(21,2) or score.shape!=(21,) or not np.isfinite(points).all()
                        or not np.isfinite(score).all() or np.count_nonzero(score>=.3)<12
                        or (track['proposal_source']!='hand_detector' and score.mean()<.4))
                if not rejected:
                    low=points.min(0);high=points.max(0);center=(low+high)/2;span=max(36,float(max(high-low))*1.5)
                    pose_box=np.concatenate([np.maximum(0,center-span/2),np.minimum([width,height],center+span/2)])
                    track.update(points=points.copy(),scores=score.copy(),flow_scores=score.copy(),
                                 fresh=now,position_at=now,pose_box=pose_box)
                    refreshed=True
            if not refreshed and (old is not None and now-track['fresh']<=self.flow_ttl and self.previous_gray is not None
                  and track.get('position_at')==self.previous_at):
                # Image-based short tracking, not translating a frozen shape
                # using an unreliable body-model wrist.
                p=old.astype('float32').reshape(-1,1,2)
                q,status,_=cv2.calcOpticalFlowPyrLK(self.previous_gray,gray,p,None,
                                                  winSize=(21,21),maxLevel=3)
                if q is None:continue
                back,back_ok,_=cv2.calcOpticalFlowPyrLK(gray,self.previous_gray,q,None,
                                                      winSize=(21,21),maxLevel=3)
                if back is None:continue
                valid=(status.ravel()>0)&(back_ok.ravel()>0)&(np.linalg.norm(back-p,axis=2).ravel()<2.5)
                points=q.reshape(-1,2).astype(float)
                valid &= np.isfinite(points).all(axis=1)
                valid &= (points[:,0]>=0)&(points[:,0]<width)&(points[:,1]>=0)&(points[:,1]<height)
                # Keep only individually verified optical-flow points visible.
                score=track['flow_scores'].copy();score[~valid]=0
                if np.count_nonzero(score>=.3)<15:continue
                track.update(points=points.copy(),position_at=now,flow_scores=score.copy());tracked=True
            elif not refreshed:continue
            normalized=points/[width,height]
            owner=associate(normalized[0],anchors) if score[0]>=.3 else None
            if owner:
                pid,side=owner
            else:
                # 手腕锚点缺失（红外里手贴身体时最常见）也要给手一个主人和左右，
                # 否则下游按 unassigned 丢弃：画面里画了手，游戏里一只都收不到。
                near=nearest_person(normalized[0],people)
                limit=9. if len(people)<=1 else .55
                if near and near[0]<=limit:
                    pid=near[1]
                    side=side_from_shoulders(normalized[0],near[2]) or 'unassigned'
                else:
                    pid,side=None,'unassigned'
            detail=dict(kind='hand',hand_id=track['id'],person_id=pid,part=side,
                        points=np.column_stack([normalized,np.zeros(21)]).tolist(),
                        point_scores=score.tolist(),point_score_threshold=.3,
                        z_available=False,model='RTMDet nano + RTMPose Hand5',
                        detection_source=track['proposal_source'],
                        source='IR_optical_flow' if tracked else 'RTMPose_hand21',
                        age_ms=round((now-track['fresh'])*1000,1),roi=track['box'].astype(int).tolist())
            if tracked:detail.update(tracking='hand_tracked',tracking_ttl_ms=self.flow_ttl*1000)
            details.append(detail)
        # Merge only after ALL current inferences finish. An older pose must
        # never steal an ID from another hand about to move in this frame.
        current={d['hand_id']:d for d in details};removed=set()
        for detail in sorted(details,key=lambda d:d['hand_id']):
            if id(detail) in removed:continue
            original_id=detail['hand_id'];canonical=None
            points=np.asarray(detail['points'])[:,:2]*[width,height]
            for other_id in sorted(self.tracks):
                if other_id>=original_id:continue
                other=self.tracks[other_id];observed=current.get(other_id)
                if observed is not None:
                    other_points=np.asarray(observed['points'])[:,:2]*[width,height]
                    other_scores=observed['point_scores']
                elif other['points'] is not None and 0<=now-other['fresh']<=.3:
                    other_points=other['points'];other_scores=other['scores']
                else:continue
                if same_hand_points(points,detail['point_scores'],other_points,other_scores):
                    canonical=other_id;break
            if canonical is None:continue
            prior=current.get(canonical)
            if prior is None or detail['age_ms']<prior['age_ms']:
                winner=self.tracks[original_id];winner['id']=canonical
                self.tracks[canonical]=winner;detail['hand_id']=canonical
                current[canonical]=detail
                if prior is not None:removed.add(id(prior))
            else:removed.add(id(detail))
            self.tracks.pop(original_id,None);current.pop(original_id,None)
        details=[d for d in details if id(d) not in removed]
        # Overlapping proposals can regress the exact same hand twice. Keep
        # one output only when the wrist/palm AND the complete reliable shape
        # agree within a small pixel tolerance; touching hands alone do not.
        unique=[]
        for detail in sorted(details,key=lambda d:(d['hand_id'],d['age_ms'],-float(np.mean(d['point_scores'])))):
            duplicate=False
            for prior in unique:
                if detail['hand_id']==prior['hand_id']:
                    duplicate=True;break
                a=np.asarray(detail['points'])[:,:2]*[width,height]
                b=np.asarray(prior['points'])[:,:2]*[width,height]
                if same_hand_points(a,detail['point_scores'],b,prior['point_scores']):
                    duplicate=True;break
            if not duplicate:unique.append(detail)
        details=unique
        # Each anatomical wrist may own at most one hand in a frame. Resolve
        # after all independent tracks are inferred, not first-come by loop order.
        owners={}
        for detail in details:
            key=(detail['person_id'],detail['part'])
            if key[0] is None or key[1] not in ('left','right'):continue
            # 独立检测出的手可能没有腕点锚（身体模型丢了手臂），这时不做重复腕点裁决。
            anchor=next((a for a in anchors if a[:2]==key),None)
            if anchor is None:continue
            distance=float(np.linalg.norm(np.asarray(detail['points'][0][:2])-anchor[2:4]))
            cost=(distance,-detail['point_scores'][0],detail['hand_id'])
            if key not in owners or cost<owners[key][0]:owners[key]=(cost,detail)
        for detail in details:
            key=(detail['person_id'],detail['part'])
            if key in owners and owners[key][1] is not detail:
                detail.update(person_id=None,part='unassigned',ownership='duplicate_wrist_rejected')
        self.previous_gray=gray.copy()
        self.previous_at=now
        self.metrics=dict(hand_detector_ms=round(det_ms,1),hand_pose_ms=round(pose_ms,1),
                          hand_calls=detector_calls+pose_calls,hand_ms=round(det_ms+pose_ms,1),
                          hand_mode='independent_RTM',detected_hand_boxes=detected_count,
                          hand_detector_calls=detector_calls,local_search=detector_calls>1,
                          hand_proposals=len(boxes),
                          hand_pose_calls=pose_calls,hand_deferred=not refresh,
                          hand_flow_tracks=sum(d.get('tracking')=='hand_tracked' for d in details),
                          hand_total_ms=round((time.perf_counter()-started)*1000,1))
        return details
