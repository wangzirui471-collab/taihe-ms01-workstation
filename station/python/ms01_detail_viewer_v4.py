"""Live MS01 IR: original pose points with dedicated hand refinement.

Windows uses its native SDK with --native-capture. Linux can start its own SDK
with --capture; --shared-frame consumes an external producer. Model z is not ToF depth.
"""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parent
if os.name == 'nt':
    deps = ROOT / ('pose-win-deps' if sys.version_info[:2] == (3, 13) else 'detail-win-deps')
    sys.path.insert(0, str(deps))
# 自己的模块（gpu_runtime、annotation_db …）在 thview_station 目录。正常由启动脚本
# 通过 PYTHONPATH 指过来；但环境块里有大小写重复变量时 PYTHONPATH 设不上，现场就会
# 报 No module named 'gpu_runtime'。这里显式补上，不再依赖外部环境。
sys.path.insert(0, str(ROOT / 'thview_station'))
os.environ.setdefault('MPLCONFIGDIR', str(ROOT / 'mpl-cache'))
import cv2
import mediapipe as mp
from mediapipe.tasks import python
from mediapipe.tasks.python import vision
import numpy as np
from detail_geometry import hand_box, face_box, map_points, associate, square_box, associate_hand, hand_category
from live_frames import decode_frame
from person_tracker import PersonTracker, PersonJournal
from ms01_live_v2 import draw_views, pose_geometry, to_array, PERSON_COLORS
from classic_hands_v4 import HandRefiner
from performance_runtime import HandSchedule, HandDetailCache, ResponsiveInference, LivePreview
from atomic_json import publish_json
from leg_refinement import refine_legs
from full_hand21 import Hand21Filter, draw_hand21
from camera_session import CameraSession
from capture_status import capture_failure
from ir_quality import ir_quality
from body_acquisition import BodyAcquirer
from body_stability import BodyStability
from person_features import deduplicate_poses
from pose_ranges import body_ranges,torso_range,tracking_detection,renderable_pose,draw_ranges
from depth_fusion import annotate_points,sample_depth
from session_recorder import SessionRecorder, control_wanted
import gesture
import pose_metrics
import roi_counter
import partial_body

OUT = ROOT.parent / 'outputs/hand_face_viewer'
TITLE = 'MS01 | HAND 21 + Body + IDs'
CLASSIC_EDGES = [(c.start,c.end) for c in vision.PoseLandmarksConnections.POSE_LANDMARKS
                 if frozenset((c.start,c.end)) not in (frozenset((17,19)),frozenset((18,20)))]
# Fallback face chain. Every MediaPipe face segment above goes through an eye corner
# (slots 1/3/4/6); a 25-point YOLO model leaves those at 0, so the face rendered as
# loose dots. These skip the corners: nose -> eye centre -> ear.
CLASSIC_EDGES = CLASSIC_EDGES + [(0,2),(2,7),(0,5),(5,8)]
# ...but the operating staff found a traced face outline unsettling, so face joints
# are drawn as dots only. Keep the joints, drop the lines (slots 0-10 are the face).
CLASSIC_EDGES = [(a, b) for (a, b) in CLASSIC_EDGES if not (a <= 10 and b <= 10)]
HAND_EDGES = [(c.start, c.end) for c in vision.HandLandmarksConnections.HAND_CONNECTIONS]
FACE_EDGES = [(c.start, c.end) for c in vision.FaceLandmarksConnections.FACE_LANDMARKS_CONTOURS]
for name in ('FACE_LANDMARKS_LEFT_IRIS', 'FACE_LANDMARKS_RIGHT_IRIS'):
    FACE_EDGES.extend((c.start, c.end) for c in getattr(vision.FaceLandmarksConnections, name))


def rgb_ir(raw):
    # Close-range IR saturates most of the frame. Stretching over the
    # saturated ceiling would compress the person into a few grey levels, so
    # in that case the display/input range comes from unscaled pixels only.
    values = raw.reshape(-1)
    peak = int(values.max()) if values.size else 0
    if peak in (4095, 65535):
        unclipped = values[values < peak]
        source = unclipped if unclipped.size >= .05*values.size else values
    else:
        source = values
    low, high = np.percentile(source, (1, 99.5))
    gray = np.clip((raw.astype(np.float32)-low) * (255/max(1, high-low)), 0, 255).astype(np.uint8)
    gray = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(gray)
    return cv2.cvtColor(gray, cv2.COLOR_GRAY2RGB)


def pose_box(pose, threshold=.5):
    """Normalized bounding box of the confident points, or None when too few."""
    arr = np.asarray(pose, dtype=float)
    valid = (np.isfinite(arr).all(axis=1) & (arr[:, 3] >= threshold)
             & ((arr[:, :2] >= 0) & (arr[:, :2] <= 1)).all(axis=1))
    if valid.sum() < 3:
        return None
    low, high = arr[valid, :2].min(axis=0), arr[valid, :2].max(axis=0)
    return (float(low[0]), float(low[1]), float(high[0]), float(high[1]))


def box_overlap(first, second):
    """IoU of two normalized boxes; 0 when either is missing."""
    if first is None or second is None:
        return 0.
    x1, y1 = max(first[0], second[0]), max(first[1], second[1])
    x2, y2 = min(first[2], second[2]), min(first[3], second[3])
    if x2 <= x1 or y2 <= y1:
        return 0.
    inter = (x2 - x1) * (y2 - y1)
    area = lambda box: max(0., box[2] - box[0]) * max(0., box[3] - box[1])
    union = area(first) + area(second) - inter
    return inter / union if union > 0 else 0.


def merge_same_person_poses(poses, threshold=.45):
    """Remove a second detection of the same person before it gets its own ID.

    MediaPipe can return two poses for one person (partial body, strong overlap).
    Both then feed the tracker, so the screen shows two skeletons and the ID
    counter climbs every frame. Only strongly overlapping boxes are merged and the
    pose with more confident points wins, so a second person standing apart or
    behind is not silently deleted - their boxes do not overlap that much.
    """
    if len(poses) < 2 or threshold <= 0:
        return list(poses)
    quality = []
    for index, pose in enumerate(poses):
        arr = np.asarray(pose, dtype=float)
        valid = np.isfinite(arr).all(axis=1) & (arr[:, 3] >= .5)
        quality.append((int(valid.sum()), float(arr[valid, 3].sum()) if valid.any() else 0., index))
    kept = []
    for _, _, index in sorted(quality, reverse=True):
        box = pose_box(poses[index])
        if any(box_overlap(box, pose_box(poses[other])) >= threshold for other in kept):
            continue
        kept.append(index)
    return [poses[index] for index in sorted(kept)]


def landmarks_array(points):
    return [[float(p.x), float(p.y), float(p.z)] for p in points]


def prepare_detail_crop(rgb, raw, box, kind):
    a,b,c,d = box
    # A second local CLAHE pass suppresses the visible fingers in the reported
    # close-up. Preserve the already normalized frame's hand texture/contrast.
    crop = rgb[b:d,a:c] if kind == 'hand' else rgb_ir(raw[b:d,a:c])
    return cv2.resize(crop,(256,256),interpolation=cv2.INTER_CUBIC)


def label(canvas, text, xy, color=(235, 235, 235), scale=.48):
    cv2.putText(canvas, text, xy, cv2.FONT_HERSHEY_SIMPLEX, scale, color, 1, cv2.LINE_AA)


def bounding_box(points, w, h):
    xs, ys = [p[0]*w for p in points], [p[1]*h for p in points]
    return square_box((min(xs)+max(xs))/2, (min(ys)+max(ys))/2,
                      max(max(xs)-min(xs), max(ys)-min(ys))*1.5, w, h)


class DetailEngine:
    def __init__(self, max_people=4, hands_only=False, hand_budget=1, hand_backend='mediapipe',
                 pose_backend='mediapipe', pose_model=None, pose_landmarker='full',
                 pose_detection_conf=.4, pose_presence_conf=.4, pose_tracking_conf=.3,
                 hand_detection_conf=.3, hand_presence_conf=.3,
                 duplicate_iou=.45, hand_every=1, enable_hands=True, pose_scale=1.0):
        self.hand_budget=int(hand_budget)
        self.duplicate_iou=float(duplicate_iou)
        self.hand_every=max(1,int(hand_every))
        self._frame_index=0
        self._last_hand_details=[]
        self.enable_hands=bool(enable_hands)
        self.pose_scale=float(pose_scale)
        self.last_counts={}
        self.pose_landmarker=pose_landmarker
        self.hand_schedule=HandSchedule(budget=hand_budget) if hands_only and hand_budget>0 else None
        self.hand_cache=HandDetailCache(ttl=.45)
        self.last_metrics={}
        self.pose_backend=pose_backend
        self.yolo_body=None
        self.body_ir_tone=False
        self.last_pose26_by_id={}
        self.hand21_backend=None
        if hand_backend=='rtmpose' and self.enable_hands:
            from rtm_hand21 import RTMHand21
            self.hand21_backend=RTMHand21(budget=max(1,hand_budget))
        elif hand_backend=='from_body' and self.enable_hands:
            # Hands come out of the 71-point body model already; no second network.
            # owner is wired after yolo_body is built (see below).
            from body_hands import BodyHands
            self.hand21_backend=BodyHands(self)
        elif hand_backend=='yolo_thermal' and self.enable_hands:
            # Close-range thermal hand model. Same detail contract as RTMHand21, so
            # the drawing path is untouched; it only differs in what it sees.
            from yolo_hand21 import YoloHand21, resolve_model
            self.hand21_backend=YoloHand21(resolve_model('hand_thermal.onnx'),
                                          conf=.30, iou=.45, owner=self)
        def base(name):
            return python.BaseOptions(model_asset_buffer=(ROOT/name).read_bytes(),
                                      delegate=python.BaseOptions.Delegate.CPU)
        if pose_backend in ('yolo','rtmw','rtmpose26'):
            # Body points come from an exported ONNX model; MediaPipe pose is not
            # loaded at all, so a missing/failed model cannot silently fall back.
            if pose_backend=='rtmw':
                from gpu_body import RtmwBody
                self.yolo_body=RtmwBody(max_people=max_people,required_hits=1,threshold=pose_detection_conf)
                self.body_ir_tone=True
            elif pose_backend=='rtmpose26':
                from rtmpose26_body import RtmBody26
                self.yolo_body=RtmBody26(root=pose_model,threshold=pose_detection_conf,max_people=max_people,required_hits=1)
                self.body_ir_tone=True
            else:
                from yolo_body import YoloBody
                # The UI confidence must apply to the ONNX body too; the old
                # default .25 let furniture detections through in 流畅 mode.
                self.yolo_body=YoloBody(pose_model,conf=pose_detection_conf)
            self.pose=None
            self.pose_search=None
            self.body_acquirer=None
        else:
            self.pose = vision.PoseLandmarker.create_from_options(vision.PoseLandmarkerOptions(
                base_options=base(f'pose_landmarker_{pose_landmarker}.task'),
                running_mode=vision.RunningMode.VIDEO, num_poses=max_people,
                min_pose_detection_confidence=pose_detection_conf,
                min_pose_presence_confidence=pose_presence_conf,
                min_tracking_confidence=pose_tracking_conf))
            self.pose_search = vision.PoseLandmarker.create_from_options(vision.PoseLandmarkerOptions(
                base_options=base(f'pose_landmarker_{pose_landmarker}.task'),
                running_mode=vision.RunningMode.IMAGE,num_poses=max_people,
                min_pose_detection_confidence=pose_detection_conf,
                min_pose_presence_confidence=pose_presence_conf))
            self.body_acquirer=BodyAcquirer(lambda crop:[to_array(group) for group in
                self.pose_search.detect(self.image(crop)).pose_landmarks],max_people=max_people)
        # Whole-body BlazePose needs most of the body in frame. At arm's length
        # and beyond ~2 m it reports nothing at all, so a COCO-17 YOLO pose model
        # is kept as a fallback; it still sees a person who is cropped by the
        # sensor edge or standing across the room, and its unmapped joints stay
        # hidden instead of invented. .2 keeps margin for dim far bodies: on the
        # 30-frame 2.5-3 m recording the person scores .37-.88, while MediaPipe
        # returns no pose at .4/.4.
        self.close_range=None
        close_model=ROOT/'yolo26n-pose.onnx'
        if self.pose is not None and close_model.is_file():
            from yolo_body import YoloBody
            self.close_range=YoloBody(close_model,conf=.2)
        self.body_stability=BodyStability()
        self.last_body_stability={};self.last_body_sources={}
        self.last_body_states={};self.last_hand_dominated=0
        self.last_body_backend='mediapipe'
        self._last_hand_boxes=[]
        self.hand = None if not self.enable_hands or self.hand21_backend is not None else vision.HandLandmarker.create_from_options(vision.HandLandmarkerOptions(
            base_options=base('hand_landmarker.task'), num_hands=2 if self.hand_schedule else max_people*2,
            min_hand_detection_confidence=hand_detection_conf, min_hand_presence_confidence=hand_presence_conf))
        # face_landmarker.task is not part of every delivery. Crashing the whole
        # engine for an optional panel is wrong: the body and hand paths do not
        # need it, and the detail panel already handles self.face being None.
        self.face = None
        if not hands_only:
            try:
                self.face = vision.FaceLandmarker.create_from_options(vision.FaceLandmarkerOptions(
                    base_options=base('face_landmarker.task'), num_faces=max_people,
                    min_face_detection_confidence=.35, min_face_presence_confidence=.35))
            except (FileNotFoundError, RuntimeError, ValueError) as error:
                print('FACE_MODEL_MISSING ' + str(error), flush=True)
                self.face = None
        self.tracker = PersonTracker(keep_seconds=2.0)
        self.timestamp = 0

    def close(self):
        for model in (self.pose, self.hand, self.face,getattr(self,'pose_search',None)):
            if model:
                model.close()

    @staticmethod
    def image(rgb):
        return mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb))

    def _gate(self, arrays, depths, raw, width, height, min_visibility=partial_body.VISIBLE):
        """Keep only poses that can be a real, currently visible person."""
        entries=[];rejected=dominated=0
        for array,depth_m in zip(arrays,depths):
            analysis=partial_body.analyse(array,aspect=width/height,raw=raw,
                                          min_visibility=min_visibility)
            if analysis['state']=='reject':
                rejected+=1
                continue
            if partial_body.hand_dominated(array,getattr(self,'_last_hand_boxes',()),width/height):
                dominated+=1
                continue
            entries.append((array,depth_m,analysis))
        return entries,rejected,dominated

    def _remember_hand_boxes(self, details, width, height):
        """Cache current hand boxes so the next frame can veto a fake body.

        A hand filling the camera is reported by the pose model as a person;
        the boxes are normalized here because the veto works in image space.
        """
        self._last_hand_boxes=[(d['roi'][0]/width,d['roi'][1]/height,
                                d['roi'][2]/width,d['roi'][3]/height)
                               for d in details if d.get('kind')=='hand' and d.get('roi')]

    def process(self, raw, refine=True, depth=None, depth_scale_m=None, confidence=None):
        process_start=time.perf_counter()
        self._frame_index+=1
        # 三通道输入来自 RGB 摄像头：原样当 RGB 用，不再走灰度拉伸；
        # 单通道仍按原来的红外处理。
        if raw.ndim == 3 and raw.shape[2] == 3:
            rgb = np.ascontiguousarray(raw)
            h, w = rgb.shape[:2]
            # 下游（腿部精修、深度、角点）仍按单通道处理，这里保留一份灰度。
            raw = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        else:
            h, w = raw.shape
            rgb = rgb_ir(raw)
        pose_start=time.perf_counter()
        if getattr(self,'yolo_body',None) is not None:
            # RTMW's person detector was built around the log IR tone
            # (body_ir); feeding it the plain stretch used for display found
            # zero boxes on every frozen frame, so the whole 高精度 mode would
            # have reported nobody.
            arrays=(self.yolo_body.detect_raw(raw) if (self.body_ir_tone and raw.ndim==2)
                    else self.yolo_body.detect(rgb))
        else:
            # MediaPipe keypoints are normalized, so the detector can run on a
            # smaller copy of the same frame without touching the coordinates.
            if self.pose_scale<.999:
                small=cv2.resize(raw,None,fx=self.pose_scale,fy=self.pose_scale,interpolation=cv2.INTER_AREA)
                pose_rgb=rgb_ir(small)
            else:
                pose_rgb=rgb
            self.timestamp = max(self.timestamp + 1, int(time.monotonic()*1000))
            result = self.pose.detect_for_video(self.image(pose_rgb), self.timestamp)
            arrays=[to_array(group) for group in result.pose_landmarks]
        now=time.monotonic()
        raw_poses=len(arrays)
        if getattr(self,'body_acquirer',None):
            arrays=self.body_acquirer.process(rgb,arrays,now,
                depth_lookup=lambda a:torso_range(a,depth,depth_scale_m))
        acquired=len(arrays)
        depths=[torso_range(a,depth,depth_scale_m) for a in arrays]
        # Geometry before identity: a hand filling the camera or a displaced
        # partial body must not become a tracked person. Points that cannot
        # belong to the claimed body are hidden before deduplication, so a
        # hallucinated hip cannot block a duplicate merge either.
        entries,rejected,dominated=self._gate(arrays,depths,raw,w,h)
        body_backend=getattr(self,'pose_backend','mediapipe')
        close_poses=0
        # A sparse BlazePose result invents out-of-view limbs to fill in the
        # body. When every surviving pose is partial and even the best one has
        # fewer than eight joints in frame, prefer the detector pose instead: it
        # reports only joints it saw, and it does not alternate with BlazePose
        # from frame to frame (which would churn person IDs). A real half body
        # (ten or more torso/head joints) is kept from BlazePose.
        partial_only=bool(entries) and all(analysis['state']!='full'
                                           for _,_,analysis in entries)
        best_in_frame=max((len(analysis['visible']) for _,_,analysis in entries), default=0)
        if (not entries or (partial_only and best_in_frame < 8)) and getattr(self,'close_range',None) is not None:
            close=self.close_range.detect(rgb)
            close_poses=len(close)
            if close:
                close_depths=[torso_range(a,depth,depth_scale_m) for a in close]
                # Saturation masking protects against BlazePose placeholders on
                # a blown-out blob. A detector's box/keypoints are checked by
                # geometry instead, so the near-field white shirt is not erased.
                close_entries,close_rejected,close_dominated=self._gate(
                    close,close_depths,None,w,h,min_visibility=.5)
                # Counted even when nothing survives: a rejected detector pose is
                # still a rejection the operator should see in the record.
                rejected+=close_rejected
                dominated+=close_dominated
                if close_entries:
                    body_backend='yolo_close_range'
                    entries=close_entries
        self.last_hand_dominated=dominated
        self.last_body_backend=body_backend
        gated=[partial_body.apply(array,analysis) for array,_,analysis in entries]
        source_by_gated={id(gated_array):(raw_array,analysis)
                         for gated_array,(raw_array,_,analysis) in zip(gated,entries)}
        arrays=deduplicate_poses(gated,[depth_m for _,depth_m,_ in entries],aspect=w/h)
        deduped=len(arrays)
        self.last_counts=dict(raw_poses=raw_poses,after_acquirer=acquired,close_range_poses=close_poses,
                              after_dedup=deduped,
                              after_merge=len(arrays),duplicates_merged=len(entries)-deduped,
                              rejected_geometry=rejected,hand_dominated=dominated)
        pose_ms=(time.perf_counter()-pose_start)*1000
        candidates = []
        leg_info = []
        model_poses=[]
        raw_source_ids=[]
        source_names=[]
        state_names=[]
        for index,array in enumerate(arrays):
            arr, info = refine_legs(raw, array)
            detection = tracking_detection(raw,arr,torso_range(arr,depth,depth_scale_m))
            if detection is not None:
                raw_array,analysis=source_by_gated[id(array)]
                candidates.append((arr, detection))
                leg_info.append(info)
                model_poses.append(raw_array.copy())
                raw_source_ids.append(id(raw_array))
                source_names.append(self.last_body_backend)
                state_names.append(analysis['state'])
        ids = self.tracker.update([d for _, d in candidates], time.monotonic())
        self.last_leg_refinement = dict(zip(ids, leg_info))
        self.last_model_poses=dict(zip(ids,model_poses))
        pose26_map=getattr(getattr(self,'yolo_body',None),'last_pose26_by_array_id',None) or {}
        self.last_pose26_by_id={pid:pose26_map[src_id].copy()
                                 for pid,src_id in zip(ids,raw_source_ids) if src_id in pose26_map}
        people = [(pid, arr, det) for pid, (arr, det) in zip(ids, candidates)]
        self.last_body_sources=dict(zip(ids,source_names))
        self.last_body_states=dict(zip(ids,state_names))
        if getattr(self,'body_stability',None):
            people,self.last_body_stability=self.body_stability.update(people,now)
        else:self.last_body_stability={}
        hand_anchors, face_anchors, rois = [], [], []
        for pid, arr, det in people:
            radius = max(.07, min(.22, (det.bbox[3]-det.bbox[1])*.22))
            for side, i in (('left', 15), ('right', 16)):
                box = hand_box(arr, side, w, h)
                if box:
                    hand_anchors.append((pid, side, float(arr[i, 0]), float(arr[i, 1]), radius))
                    rois.append(('hand', pid, side, box))
            box = face_box(arr, w, h)
            if box and self.face:
                face_anchors.append((pid, 'face', float(arr[0, 0]), float(arr[0, 1]), radius))
                rois.append(('face', pid, 'face', box))

        if getattr(self,'hand21_backend',None) is not None:
            deferred = self.hand_every > 1 and ((self._frame_index-1) % self.hand_every) != 0
            details=self.hand21_backend.process(rgb,people,time.monotonic(),refresh=not deferred) if refine else []
            if not refine:self.hand21_backend.clear()
            self._last_hand_details=details
            metrics=dict(pose_ms=round(pose_ms,1),**self.hand21_backend.metrics,
                         total_ms=round((time.perf_counter()-process_start)*1000,1))
            if getattr(self,'yolo_body',None) is not None:
                metrics.update(self.yolo_body.last_metrics)
            else:
                metrics['pose_backend']='mediapipe'
            self.last_metrics=metrics
            if getattr(self,'body_acquirer',None):
                self.last_metrics['body_search']=self.body_acquirer.last_metrics
            self._remember_hand_boxes(details,w,h)
            return rgb,people,details,rois
        details, occupied = [], set()
        hand_calls,hand_ms=0,0.
        if self.hand_every > 1 and (self._frame_index % self.hand_every) != 0 and self._last_hand_details:
            metrics=dict(pose_ms=round(pose_ms,1),hand_ms=0.,hand_calls=0,hand_mode='deferred',
                         total_ms=round((time.perf_counter()-process_start)*1000,1),hand_deferred=True)
            if getattr(self,'yolo_body',None) is not None:
                metrics.update(self.yolo_body.last_metrics)
            else:
                metrics['pose_backend']='mediapipe'
            self.last_metrics=metrics
            return rgb,people,[dict(item) for item in self._last_hand_details],rois
        mode,selected='all',[]
        if self.hand_schedule:
            keys=self.hand_cache.scheduled_keys(hand_anchors,time.monotonic())
            mode,selected=self.hand_schedule.plan(keys) if refine else ('none',[])
            # No wrist anchor means no scheduled ROI, but a hand can still be
            # the only thing in view (close-up). Scan the frame periodically.
            if refine and not keys and self._frame_index % 2 == 0:
                mode='global'
        selected=set(selected)
        def detect(kind,model,crop):
            nonlocal hand_calls,hand_ms
            tick=time.perf_counter()
            result=model.detect(self.image(crop))
            if kind=='hand':
                hand_calls+=1
                hand_ms+=(time.perf_counter()-tick)*1000
            return result
        # Whole-frame detectors also work when only a close-up hand/face is in view.
        for kind, model, anchors in (('hand', self.hand, hand_anchors), ('face', self.face, face_anchors)):
            if model is None:
                continue
            if kind=='hand' and self.hand_schedule and mode!='global':
                continue
            detected = detect(kind,model,rgb)
            groups = detected.hand_landmarks if kind == 'hand' else detected.face_landmarks
            for group_index,landmarks in enumerate(groups):
                points = landmarks_array(landmarks)
                center = points[0] if kind == 'hand' else points[1]
                side_name,side_score=hand_category(detected,group_index) if kind=='hand' else ('',0.)
                match = associate_hand(center[:2],anchors,side_name,side_score) if kind=='hand' else associate(center[:2],anchors)
                if match and (kind, *match) in occupied:
                    continue
                pid, part = match if match else (None, 'unassigned')
                if match:
                    occupied.add((kind, pid, part))
                details.append(dict(kind=kind, person_id=pid, part=part, points=points,
                                    source='full_frame', roi=bounding_box(points, w, h),
                                    hand_side=side_name,hand_side_score=side_score))

        if refine:
            for kind, pid, part, box in rois:
                if kind=='hand' and self.hand is None:
                    continue  # --no-hands: no hand model loaded at all
                if kind=='hand' and self.hand_schedule and (mode!='roi' or (pid,part) not in selected):
                    continue
                if (kind, pid, part) in occupied:
                    continue
                if kind=='hand' and self.hand_schedule:
                    box=self.hand_cache.roi(people,(pid,part),w,h,time.monotonic()) or box
                x0, y0, x1, y1 = box
                crop = prepare_detail_crop(rgb, raw, box, kind)
                detected = detect(kind,self.hand if kind == 'hand' else self.face,crop)
                groups = detected.hand_landmarks if kind == 'hand' else detected.face_landmarks
                anchors = hand_anchors if kind == 'hand' else face_anchors
                target = next(a for a in anchors if a[:2] == (pid, part))
                choices = []
                for group_index,landmarks in enumerate(groups):
                    points = map_points(landmarks_array(landmarks), box, w, h)
                    center = points[0] if kind == 'hand' else points[1]
                    side_name,side_score=hand_category(detected,group_index) if kind=='hand' else ('',0.)
                    match=associate_hand(center[:2],anchors,side_name,side_score) if kind=='hand' else associate(center[:2],anchors)
                    if match == (pid, part):
                        distance = (center[0]-target[2])**2 + (center[1]-target[3])**2
                        choices.append((distance, points,side_name,side_score))
                if choices:
                    _, points,side_name,side_score = min(choices, key=lambda item: item[0])
                    details.append(dict(kind=kind, person_id=pid, part=part, points=points,
                                        source='local_IR_ROI', roi=box,hand_side=side_name,hand_side_score=side_score))
                    occupied.add((kind, pid, part))
        if self.hand_schedule:
            fresh=[(d['person_id'],d['part']) for d in details if d['kind']=='hand' and d['person_id'] is not None]
            self.hand_schedule.mark(fresh)
            if refine:
                details=self.hand_cache.resolve(people,details,time.monotonic(),attempted=selected)
            else:
                self.hand_cache.entries.clear()
        self._last_hand_details=details
        metrics=dict(pose_ms=round(pose_ms,1),hand_ms=round(hand_ms,1),hand_calls=hand_calls,
                     hand_mode=mode,total_ms=round((time.perf_counter()-process_start)*1000,1))
        if getattr(self,'yolo_body',None) is not None:
            metrics.update(self.yolo_body.last_metrics)
        else:
            metrics['pose_backend']='mediapipe'
        self.last_metrics=metrics
        self._remember_hand_boxes(details,w,h)
        return rgb, people, details, rois


def draw_detail(canvas, detail, mirror=False, crop_box=None):
    h, w = canvas.shape[:2]
    points = detail['points']
    if crop_box:
        x0, y0, x1, y1 = crop_box
        source_w, source_h = 640, 480
        xy = [((p[0]*source_w-x0)/(x1-x0), (p[1]*source_h-y0)/(y1-y0)) for p in points]
    else:
        xy = [(1-p[0] if mirror else p[0], p[1]) for p in points]
    positions = [(int(x*(w-1)), int(y*(h-1))) for x, y in xy]
    valid = [0 <= x <= 1 and 0 <= y <= 1 for x, y in xy]
    pid = detail['person_id']
    color = PERSON_COLORS[(pid-1) % len(PERSON_COLORS)] if pid else (120, 220, 240)
    edges = HAND_EDGES if detail['kind'] == 'hand' else FACE_EDGES
    for a, b in edges:
        if a < len(points) and b < len(points) and valid[a] and valid[b]:
            cv2.line(canvas, positions[a], positions[b], color, 1, cv2.LINE_AA)
    indices = range(len(points)) if detail['kind'] == 'hand' or crop_box else set(i for e in edges for i in e)
    for i in indices:
        if valid[i]:
            cv2.circle(canvas, positions[i], 2 if detail['kind'] == 'hand' else 1, color, -1, cv2.LINE_AA)


def render(rgb, people, details, rois, mirror=False, numbers=False, status=''):
    ir, skeleton, observations = draw_views(rgb, people, mirror, numbers, 'off', 'wrist')
    skeleton[:] = 0
    # Reuse body renderer on a true black background.
    _, body, _ = draw_views(rgb, people, mirror, numbers, 'off', 'wrist')
    mask = np.any(body != (28, 20, 16), axis=2)
    skeleton[mask] = body[mask]
    for detail in details:
        draw_detail(ir, detail, mirror)
        draw_detail(skeleton, detail, mirror)
    canvas = np.zeros((792, 1280, 3), np.uint8)
    canvas[36:516, :640], canvas[36:516, 640:] = ir, skeleton
    label(canvas, 'IR + current-frame landmarks', (12, 25))
    label(canvas, 'Body IDs / hands 21 each / face 478', (652, 25))
    for n, part in enumerate(('face', 'left', 'right')):
        matches = [d for d in details if d['part'] == part]
        if not matches:
            matches = [d for d in details if d['person_id'] is None and d['kind'] == ('face' if part == 'face' else 'hand')]
            if part == 'right':
                matches = matches[1:]
        detail = matches[0] if matches else None
        fallback = next((r for r in rois if r[2] == part), None)
        box = detail['roi'] if detail else (fallback[3] if fallback else None)
        x = n*426
        label(canvas, part.upper(), (x+10, 538))
        if box:
            a, b, c, d = box
            # A predicted box can sit on (or past) the frame edge; slicing then
            # returns an empty array and cvtColor raises, taking the whole render
            # down. Clamp first and skip the tile when nothing is left.
            a = max(0, min(int(a), rgb.shape[1] - 1)); c = max(0, min(int(c), rgb.shape[1]))
            b = max(0, min(int(b), rgb.shape[0] - 1)); d = max(0, min(int(d), rgb.shape[0]))
            if c - a < 4 or d - b < 4:
                box = None
        if box:
            tile = cv2.resize(cv2.cvtColor(rgb[b:d, a:c], cv2.COLOR_RGB2BGR), (240, 200))
            if detail:
                draw_detail(tile, detail, crop_box=box)
            canvas[546:746, x+8:x+248] = tile
            label(canvas, f'Source {c-a}x{d-b}px', (x+255, 605), scale=.4)
        if detail:
            label(canvas, f"{len(detail['points'])} points", (x+255, 570), (100, 240, 130), .42)
            label(canvas, f"ID {detail['person_id'] or '-'}", (x+255, 590), scale=.42)
        else:
            label(canvas, 'NOT DETECTED', (x+255, 570), (80, 130, 255), .39)
    label(canvas, status, (10, 765), scale=.43)
    label(canvas, 'R rotate | M mirror | N body numbers | D ROI refine | Q / Esc exit', (10, 786), scale=.43)
    return canvas, observations


def write_json(path, data):
    return publish_json(path,data)


def hand_render_people(people, hand_sources):
    """A current accepted hand detection has its own validity, separate from
    the body model's visibility. Keep exported body visibility unchanged."""
    rendered = []
    for pid, arr, detection in people:
        display_arr = arr.copy()
        for part, indices in (('left',(15,17,19,21)),('right',(16,18,20,22))):
            if hand_sources.get(pid,{}).get(part) in ('hand_refined','hand_tracked'):
                display_arr[list(indices),3] = 1
            else:
                display_arr[list(indices[1:]),3] = 0
        rendered.append((pid,display_arr,detection))
    return rendered


def render_classic(rgb, people, mirror, numbers, status, hand_sources=None, hands21=None):
    people=[(pid,renderable_pose(arr),det) for pid,arr,det in people]
    rendered=hand_render_people(people,hand_sources or {})
    edges = CLASSIC_EDGES
    if hands21 is not None:
        # Coarse body fingertips must not form an extra three-prong hand.
        rendered = hand_render_people(people, {})
        edges = [(a,b) for a,b in CLASSIC_EDGES if a not in range(17,23) and b not in range(17,23)]
    ir, skeleton, observations = draw_views(rgb, rendered, mirror, numbers, 'points', 'points', edges)
    background = np.all(skeleton == (28,20,16), axis=2)
    skeleton[background] = 0
    for hand in hands21 or []:
        color = PERSON_COLORS[((hand['person_id'] or hand.get('hand_id',1))-1) % len(PERSON_COLORS)]
        draw_hand21(ir, hand, mirror, numbers, color)
        draw_hand21(skeleton, hand, mirror, numbers, color)
    canvas = np.zeros((552,1280,3), np.uint8)
    canvas[32:512,:640], canvas[32:512,640:] = ir, skeleton
    label(canvas, 'IR + body / hands 21 each' if hands21 is not None else 'IR + original pose landmarks', (12,23))
    label(canvas, 'Body + full hand skeleton / person IDs' if hands21 is not None else 'Skeleton + person IDs', (652,23))
    label(canvas, status, (12,531), scale=.43)
    label(canvas, 'R rotate | M mirror | N numbers | Z ranges | D hand refinement | Q / Esc exit', (12,549), scale=.43)
    return canvas, observations


def find_frame():
    root = Path(r'\\wsl$\Ubuntu\tmp') if os.name == 'nt' else Path('/tmp')
    paths = list(root.glob('ms01-live-*/latest.bin'))
    return max(paths, key=lambda p: p.stat().st_mtime) if paths else None


def clear_live_landmarks(stats):
    stats.update(stale=True,hands=0,faces=0,person_ids=[],hand_sources={},
                 hands21_count=0,hands21_states=[],leg_corrected_ids=[],body_sources={},body_stabilized_ids=[],
                 sdk_depth_available=False,sdk_depth_scale_m=None)


def resolve_frame_path(current, managed=False, explicit=False):
    # Owned producers need time to create their first file. Do not switch away
    # from that destination to an unrelated /tmp or UNC capture session.
    if managed or explicit:
        return current
    if current is None or not current.exists():
        return find_frame()
    return current


def resolve_auto_body():
    """GPU-first body, but only when the ONNX model keeps up with the display.

    Measured here: MediaPipe 204 ms, RTMW+DML 582 ms, RTMW CPU 640 ms; results
    older than 500 ms are hidden, so a slower body would look like "no skeleton".
    With no GPU provider the ONNX body is never tried.
    """
    provider = os.environ.get('MS01_EXECUTION_PROVIDER', 'cpu-test')
    if provider == 'cpu-test':
        from gpu_policy import refuse_cpu_fallback
        refuse_cpu_fallback('execution device is cpu-test', where='body_backend')
        print('BODY_AUTO provider=cpu-test -> mediapipe', flush=True)
        return 'mediapipe'
    try:
        from portable_start import probe_onnx_body_ms, decide_body_backend, BODY_BUDGET_MS
        measured = probe_onnx_body_ms()
        choice = decide_body_backend(True, measured)
        print(f'BODY_AUTO provider={provider} body_median_ms={measured:.1f} budget_ms={BODY_BUDGET_MS:.0f} -> {choice}', flush=True)
        return choice
    except Exception as error:
        from gpu_policy import refuse_cpu_fallback
        refuse_cpu_fallback(error, where='body_probe')
        print(f'BODY_AUTO probe failed ({error}); using mediapipe', flush=True)
        return 'mediapipe'


def main():
    global OUT,TITLE
    parser = argparse.ArgumentParser()
    parser.add_argument('--shared-frame', type=Path)
    parser.add_argument('--image', type=Path)
    parser.add_argument('--camera',type=int,default=None,help='USB 摄像头索引（0 通常是第一个），接彩色摄像头时用')
    parser.add_argument('--headless', action='store_true')
    parser.add_argument('--fusion',action='store_true',help='Single same-frame IR/depth/skeleton view')
    parser.add_argument('--detail-panels', action='store_true', help='Experimental expanded face/hand UI; off by default')
    parser.add_argument('--seconds', type=float, default=0)
    parser.add_argument('--rotate', type=int, choices=(0, 180), default=0)
    parser.add_argument('--capture', action='store_true', help='Linux SDK capture child')
    parser.add_argument('--native-capture', action='store_true', help='Windows native SDK capture child')
    parser.add_argument('--max-people', type=int, choices=range(1, 9), default=4)
    parser.add_argument('--hand-backend',choices=('mediapipe','rtmpose','yolo_thermal','from_body'),default='mediapipe')
    parser.add_argument('--stop-file',type=Path,default=None,help='Exit cleanly when this file appears')
    parser.add_argument('--record-control',type=Path,default=None,
                        help='File holding the wanted recording state (on/off); defaults to <output>/record_control.txt')
    parser.add_argument('--record-dir',type=Path,default=None,
                        help='Folder that receives one sub-folder per recording session; defaults beside outputs')
    parser.add_argument('--record-max-seconds',type=float,default=600.0,
                        help='Stop a recording automatically after this many seconds')
    parser.add_argument('--record-max-gb',type=float,default=4.0,
                        help='Stop a recording when its folder reaches this size')
    parser.add_argument('--no-record',action='store_true',help='Ignore the recording control file entirely')
    parser.add_argument('--intrinsics',type=Path,default=None,
                        help='Camera intrinsics json (fx/fy/cx/cy); defaults to <config>/intrinsics.json')
    parser.add_argument('--roi-config',type=Path,default=None,
                        help='ROI regions json; defaults to <config>/roi.json (absent means no ROI)')
    parser.add_argument('--depth-preview',action='store_true',help='Also publish latest_depth.png (colour-mapped SDK depth)')
    parser.add_argument('--raw-preview',action='store_true',help='Publish the plain IR frame; the workstation page draws skeleton and labels itself')
    parser.add_argument('--no-fallback',action='store_true',help='Disable the YOLO body fallback (source of chair false positives at rest)')
    parser.add_argument('--camera-fps',type=int,choices=(0,10,15,30),default=0,help='Request this SDK frame rate (0 keeps the device default)')
    parser.add_argument('--capture-stall-seconds',type=float,default=8.0,help='Reopen the native capture child when it delivers no packet this long')
    parser.add_argument('--capture-restarts',type=int,default=8,help='Max capture reopen attempts before handing recovery back to the workstation')
    parser.add_argument('--keep-seconds',type=float,default=2.0,help='Tracker keeps an ID this long across dropouts')
    parser.add_argument('--hold-ms',type=int,default=800,help='Keep a just-lost body visible this long (0 disables); drawn as HOLD, never exported')
    parser.add_argument('--hand-hits',type=int,choices=(1,2,3),default=2,help='Consecutive hand detections before a hand is reported (IR hands flicker; 1 shows them immediately)')
    parser.add_argument('--pose-backend',choices=('auto','mediapipe','yolo','rtmw','rtmpose26'),default='auto',
                        help='Body keypoint backend. mediapipe = current pipeline; yolo = exported ONNX pose model; rtmpose26 = Halpe26 26-point ONNX')
    parser.add_argument('--pose-model',type=Path,
                        help='ONNX pose model for --pose-backend yolo (or model folder for rtmpose26)')
    parser.add_argument('--pose-landmarker',choices=('lite','full','heavy'),default='full',
                        help='MediaPipe pose model: lite is fastest, heavy is slowest')
    parser.add_argument('--pose-conf',type=float,default=.4,help='pose detection + presence threshold (0-1)')
    parser.add_argument('--pose-tracking',type=float,default=.3,help='pose tracking threshold (0-1)')
    parser.add_argument('--hand-conf',type=float,default=.3,help='MediaPipe hand detection + presence threshold (0-1)')
    parser.add_argument('--duplicate-iou',type=float,default=.45,
                        help='merge two poses whose boxes overlap this much (0 disables)')
    parser.add_argument('--hand-every',type=int,default=1,
                        help='RTM hand model refresh every N body frames; intervening hands require current-image optical flow')
    parser.add_argument('--preview-fps',type=int,choices=range(0,61),default=30,
                        help='current IR preview refresh target; 0 couples preview to inference (does not change model speed)')
    parser.add_argument('--no-hands',action='store_true',
                        help='disable the hand stage entirely (body-only mode, fastest)')
    parser.add_argument('--pose-scale',type=float,default=1.0,choices=(1.0,.75,.5),
                        help='run the body detector on a downscaled frame (keypoints stay normalized)')
    parser.add_argument('--hand-budget',type=int,choices=range(0,9),default=1,
                        help='hand model calls per frame; 0 selects exhaustive refinement')
    parser.add_argument('--export-hz',type=float,default=5)
    parser.add_argument('--output-dir',type=Path)
    parser.add_argument('--depth-scale-m',type=float,default=None,help='SDK range units to metres; unset keeps raw SDK units')
    parser.add_argument('--depth-scale-verified',action='store_true',help='Known-distance check has confirmed the configured unit scale')
    parser.add_argument('--id-memory-seconds',type=float,default=0.,help='0 keeps remembered IDs for this application session')
    args = parser.parse_args()
    # GPU-first policy: a detected GPU is mandatory (thview_station/gpu_policy.py).
    try:
        from gpu_policy import enforce as _gpu_enforce, GpuRequiredError as _GpuRequired
        try:
            _gpu_state = _gpu_enforce(report_dir=OUT)
        except _GpuRequired as _err:
            print('GPU_POLICY_ABORT ' + str(_err), flush=True)
            raise SystemExit(3)
    except ImportError:
        _gpu_state = None
        print('GPU_POLICY missing module, policy not enforced', flush=True)
    # MediaPipe has no GPU implementation; on a GPU machine the CPU-only models are
    # swapped for their ONNX equivalents instead of quietly running the CPU pipeline.
    if _gpu_state is not None and _gpu_state.get('enforced'):
        if args.pose_backend=='mediapipe':
            args.pose_backend='rtmw'
            print('GPU_POLICY body mediapipe -> rtmw (MediaPipe is CPU-only)',flush=True)
        if args.hand_backend=='mediapipe':
            args.hand_backend='rtmpose'
            print('GPU_POLICY hands mediapipe -> rtmpose (MediaPipe is CPU-only)',flush=True)
    if args.hand_backend=='rtmpose':TITLE='MS01 | SDK DEPTH 6 PREVIEW | Body33 + Hand21 + Session IDs'
    if args.pose_backend=='yolo':TITLE='MS01 | BODY ONNX '+(args.pose_model.stem if args.pose_model else '')+' | Hand21 + Memory IDs'
    if args.pose_backend=='rtmpose26':TITLE='MS01 | RTMPose Body26 + Hand21'
    if args.depth_scale_m is not None and (not np.isfinite(args.depth_scale_m) or args.depth_scale_m<=0):
        parser.error('--depth-scale-m must be positive and finite')
    if args.depth_scale_verified and args.depth_scale_m is None:
        parser.error('--depth-scale-verified requires --depth-scale-m')
    if not np.isfinite(args.id_memory_seconds) or args.id_memory_seconds<0:parser.error('Invalid memory duration')
    if args.export_hz<=0:parser.error('--export-hz must be positive')
    if args.pose_backend=='yolo' and not args.pose_model:
        parser.error('--pose-backend yolo requires --pose-model <path.onnx>')
    if args.pose_model and not (args.pose_model.exists() if args.pose_backend=='rtmpose26' else args.pose_model.is_file()):
        parser.error(f'pose model not found: {args.pose_model}')
    for name in ('pose_conf','pose_tracking','hand_conf','duplicate_iou'):
        if not 0<=getattr(args,name)<=1:parser.error(f'--{name.replace("_","-")} must be within 0..1')
    if not 1<=args.hand_every<=30:parser.error('--hand-every must be within 1..30')
    if args.pose_landmarker!='full' and not (Path(__file__).resolve().parent/f'pose_landmarker_{args.pose_landmarker}.task').is_file():
        parser.error(f'pose_landmarker_{args.pose_landmarker}.task is missing from the package')
    if args.output_dir:OUT=args.output_dir.resolve()
    if not np.isfinite(args.record_max_seconds) or args.record_max_seconds<=0:
        parser.error('--record-max-seconds must be positive')
    if not np.isfinite(args.record_max_gb) or args.record_max_gb<=0:
        parser.error('--record-max-gb must be positive')
    record_control = None if args.no_record else (args.record_control or OUT/'record_control.txt')
    # Sessions live beside outputs, not inside the per-run output folder: a
    # replay must survive the next "本机识别" run.
    record_dir = (args.record_dir.resolve() if args.record_dir else OUT.parent/'sessions')
    classic = not args.detail_panels
    provider = os.environ.get('MS01_EXECUTION_PROVIDER', '').lower()
    if provider in ('cuda', 'directml', 'auto') and not args.image:
        try:
            from gpu_runtime import load_gpu_dependencies, choose_provider
            os.environ.setdefault('MS01_PROFILE_DIR', str(OUT / 'gpu_profiles'))
            Path(os.environ['MS01_PROFILE_DIR']).mkdir(parents=True, exist_ok=True)
            if load_gpu_dependencies(Path(os.environ.get('MS01_GPU_DEPS', str(ROOT)))) is None:
                raise RuntimeError('gpu-deps bundle not found')
            import onnxruntime as ort
            chosen=choose_provider(ort.get_available_providers(), provider)
            print('EXECUTION_PROVIDER ' + provider + ' -> ' + chosen, flush=True)
        except Exception as error:
            # A GPU machine must never continue on the CPU. Refuse loudly unless
            # the machine has no GPU at all (or MS01_ALLOW_CPU=1 was set).
            from gpu_policy import refuse_cpu_fallback, GpuRequiredError
            try:
                refuse_cpu_fallback(error, where='gpu_deps')
            except GpuRequiredError as blocked:
                print('GPU_POLICY_ABORT ' + str(blocked), flush=True)
                raise SystemExit(3)
            print('GPU unavailable, CPU path allowed on this machine: ' + str(error), flush=True)
            os.environ['MS01_EXECUTION_PROVIDER'] = 'cpu-test'
    # Resolve "auto" only after the GPU bundle is on sys.path; the body probe
    # must see DirectML, not the CPU-only onnxruntime from hand21-deps.
    if args.pose_backend=='auto':
        args.pose_backend=resolve_auto_body()
        if args.pose_backend=='yolo' and not args.pose_model:
            args.pose_model=ROOT/'yolo26n-pose.onnx'
    camera_session=CameraSession() if args.native_capture and not args.image else None
    if camera_session and not camera_session.acquire():
        print('MS01 已在运行。请使用已有窗口，或关闭已有窗口后再启动。',flush=True)
        raise SystemExit(11)
    OUT.mkdir(parents=True, exist_ok=True)
    mmap_writer = None
    if not args.image:
        try:
            from preview_bus import PreviewWriter
            mmap_writer = PreviewWriter(OUT/'preview.mmap', width=1280, height=480, allow_narrow=True)
        except Exception:
            mmap_writer = None
    preview_interval = 1.0 / max(1, int(args.preview_fps or 30))
    records = OUT / 'person_records'
    records.mkdir(exist_ok=True)
    record_path = records / f'people_{datetime.now():%Y%m%d_%H%M%S}_{os.getpid()}.csv'
    journal = PersonJournal(record_path)
    engine, child, scratch, capture_log = None, None, None, None
    inference_runner=None
    deferred_keys=[]
    capture_stop = None
    stopping = False
    camera_capture=None
    camera_sequence=0
    def stop(*_):
        nonlocal stopping
        stopping = True
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    frames, hand_frames, face_frames, both_frames = 0, 0, 0, 0
    first_show = None
    last_export=0
    evidence_saved = set()
    mirror, numbers, refine, rotation = False, False, True, args.rotate
    ranges_visible=True
    started = time.monotonic()
    last_sequence, last_change, last_save, last_preview_save, last_idle_at = None, started, 0, 0, 0.
    last_fast_pose = 0.
    hold_seconds = max(0., args.hold_ms / 1000.)
    hold_cache = {}
    live_preview=LivePreview(fps=args.preview_fps or 30)
    body_updates=LivePreview();hand_updates=LivePreview()
    preview_canvas=None;preview_result_at=started
    path = args.shared_frame
    source_name = 'Windows native SDK IR' if args.native_capture else 'Linux SDK IR'
    stats = dict(pid=os.getpid(), running=True, source=source_name, records_file=str(record_path),
                 processed=0, window_visible=False, stale=True,version='sdk_depth6_preview',hand_budget=args.hand_budget,
                 hand_backend=args.hand_backend, pose_backend=args.pose_backend,
                 pose_model=(args.pose_model.name if args.pose_model else None),
                 pose_landmarker=args.pose_landmarker, pose_conf=args.pose_conf,
                 pose_tracking=args.pose_tracking, hand_conf=args.hand_conf,
                 duplicate_iou=args.duplicate_iou, hand_every=args.hand_every)
    recorder = None
    if record_control is not None:
        recorder = SessionRecorder(record_dir, source=source_name,
            max_seconds=args.record_max_seconds, max_bytes=int(args.record_max_gb*1024**3),
            meta=dict(pose_backend=args.pose_backend, pose_landmarker=args.pose_landmarker,
                      hand_backend=args.hand_backend, pose_model=(args.pose_model.name if args.pose_model else None),
                      depth_scale_m=args.depth_scale_m,
                      depth_scale_verified=bool(args.depth_scale_verified),
                      rotation=rotation, execution_provider=os.environ.get('MS01_EXECUTION_PROVIDER')))
    record_polled = 0.
    record_written = None
    def desired_recording():
        # The control file carries the wanted state, not a one-shot event: the
        # workstation writes "on" once, so a viewer restart (camera re-plug)
        # resumes the take the operator asked for instead of silently dropping it.
        if record_control is None:
            return False
        try:
            return control_wanted(record_control.read_text(encoding='utf-8'))
        except OSError:
            return False
    def apply_recording():
        """Follow the control file. Runs at most 4x/second; never raises."""
        nonlocal record_polled, record_written
        record_polled = time.monotonic()
        if recorder is None:
            return
        try:
            want = desired_recording()
            if want and recorder.state != 'recording':
                target = recorder.start()
                print('RECORD_START '+str(target), flush=True)
            elif not want and recorder.state == 'recording':
                target = recorder.stop('operator')
                print('RECORD_STOP '+str(target)+f' frames={recorder.frames} bytes={recorder.bytes}', flush=True)
            summary = recorder.summary(include_path=True)
            stats['recording'] = recorder.summary()
            stamp = (summary['state'], summary['frames'], summary['seconds'], summary.get('stop_reason'))
            if stamp != record_written:
                record_written = stamp
                publish_json(OUT/'recording.json', summary)
        except Exception as error:            # noqa: BLE001 - 录制不能影响实时画面
            print('RECORD_ERROR '+str(error), flush=True)
            stats['recording'] = dict(state='error', error=str(error))
    if recorder is not None:
        print(f'RECORD_READY control={record_control} dir={record_dir}', flush=True)
    # 内参与 ROI 都是可选增强：没有就照常跑，只是不给三维距离、不做计数。
    config_dir = ROOT.parent/'config'
    intrinsics_path = args.intrinsics or config_dir/'intrinsics.json'
    intrinsics = pose_metrics.Intrinsics.load(intrinsics_path) if intrinsics_path else None
    print(('INTRINSICS_OK ' + intrinsics.describe()) if intrinsics is not None
          else f'INTRINSICS_ABSENT ({intrinsics_path}): 只给轴向深度差与图像平面角', flush=True)
    roi_path = args.roi_config or config_dir/'roi.json'
    roi = roi_counter.RoiCounter.load(roi_path) if Path(roi_path).is_file() else None
    roi_log = None
    if roi is not None:
        print(f'ROI_OK regions={[region.name for region in roi.regions]}', flush=True)
        try:
            roi_log = (OUT/'roi_events.jsonl').open('a', encoding='utf-8')
        except OSError as error:
            print('ROI_LOG_FAILED '+str(error), flush=True)
    else:
        print(f'ROI_ABSENT ({roi_path}): 不做区域计数', flush=True)
    # ROI 热重载：C# 端把画好的区域写到 config/roi.json 后，这里 0.5s 内重新载入，
    # 不重启发识别进程即可让计数生效（待办4 的 ROI 画框界面依赖它）。
    roi_mtime=None
    roi_reload_at=0.0
    if roi is not None and Path(roi_path).is_file():
        try:roi_mtime=Path(roi_path).stat().st_mtime
        except OSError:roi_mtime=None
    try:
        if args.native_capture:
            if os.name != 'nt' or args.capture or args.shared_frame:
                raise ValueError('--native-capture requires Windows and an exclusive source')
            runtime = ROOT/'native_runtime'
            runtime.mkdir(exist_ok=True)
            scratch = tempfile.TemporaryDirectory(prefix='ms01-live-',dir=runtime)
            path = Path(scratch.name)/'latest.bin'
            capture_stop = Path(scratch.name)/'stop.request'
            asset_root = Path(os.environ.get('MS01_ASSET_ROOT') or ROOT)
            exe = asset_root / 'windows_capture/ms01_capture_win.exe'
            if not exe.is_file():
                exe = ROOT / 'windows_capture/ms01_capture_win.exe'
            capture_log = (OUT/'native_capture.log').open('w')
            def spawn_capture():
                command = [str(exe),str(exe.parent/'config/LensType'),str(path),
                           str(capture_stop),str(os.getpid()),'0',str(args.depth_scale_m or 0)]
                # 设备默认帧率不需要传参数，兼容早期未提供 FPS 参数的采集程序。
                if args.camera_fps:
                    command.append(str(args.camera_fps))
                return subprocess.Popen(command,cwd=exe.parent,
                                         stdout=capture_log,stderr=subprocess.STDOUT,
                                         creationflags=subprocess.CREATE_NO_WINDOW)
            child = spawn_capture()
            stats.update(capture_pid=child.pid,frame_path=str(path))
        if args.capture:
            if os.name == 'nt':
                raise RuntimeError('--capture requires Linux; Windows uses --shared-frame')
            scratch = tempfile.TemporaryDirectory(prefix='ms01-live-')
            path = Path(scratch.name) / 'latest.bin'
            capture_log = (OUT/'capture.log').open('w')
            child = subprocess.Popen([str(ROOT/'ms01_live_capture'), str(ROOT/'ms01_probe_config'), str(path)],
                                     stdout=capture_log, stderr=subprocess.STDOUT)
        def build_engine():
            return DetailEngine(args.max_people, hands_only=classic,hand_budget=args.hand_budget,hand_backend=args.hand_backend,
                                pose_backend=args.pose_backend, pose_model=args.pose_model,
                                pose_landmarker=args.pose_landmarker, pose_detection_conf=args.pose_conf,
                                pose_presence_conf=args.pose_conf, pose_tracking_conf=args.pose_tracking,
                                hand_detection_conf=args.hand_conf, hand_presence_conf=args.hand_conf,
                                duplicate_iou=args.duplicate_iou, hand_every=args.hand_every,
                                enable_hands=not args.no_hands, pose_scale=args.pose_scale)
        try:
            engine = build_engine()
        except Exception as error:
            if os.environ.get('MS01_EXECUTION_PROVIDER','').lower() not in ('auto','cuda','directml'):
                raise
            # GPU sessions can fail per model (driver, unsupported op). On a GPU
            # machine there is no CPU retry: the requirement is "GPU or nothing".
            from gpu_policy import refuse_cpu_fallback, GpuRequiredError
            try:
                refuse_cpu_fallback(error, where='engine_init')
            except GpuRequiredError as blocked:
                print('GPU_POLICY_ABORT ' + str(blocked), flush=True)
                raise SystemExit(3)
            print('GPU model init failed, CPU path allowed on this machine: ' + str(error), flush=True)
            engine = build_engine()
        if args.no_fallback:
            engine.close_range=None
        if args.keep_seconds and args.keep_seconds>0:
            engine.tracker.keep_seconds=float(args.keep_seconds)
        engine.tracker.memory_seconds=args.id_memory_seconds or None
        if not args.id_memory_seconds:engine.tracker.max_memory=None
        execution=os.environ.get('MS01_EXECUTION_PROVIDER')
        if execution in ('auto','cuda','directml'):
            from gpu_runtime import choose_provider
            import onnxruntime as ort
            provider=choose_provider(ort.get_available_providers(),execution)
            # Warmup/proof runs in a helper process: a DirectML driver fault
            # during zero-input warmup must not take the station down. Real
            # inference stays here and is measured on live frames.
            helper=Path(__file__).resolve().parent/'thview_station'/'gpu_selfcheck.py'
            proof_path=OUT/'gpu_startup.json'
            body_args=[]
            if args.pose_backend=='yolo' and args.pose_model:
                body_args=['--body-onnx',str(args.pose_model)]
            elif args.pose_backend=='rtmw':
                body_args=['--body-rtmw']
            if os.environ.get('MS01_SKIP_GPU_PROOF')=='1':
                stats.update(execution_provider=provider,gpu_verified=False)
                print('GPU proof skipped by MS01_SKIP_GPU_PROOF',flush=True)
                result=None
            else:
                try:
                    # The helper reloads every model and runs real kernels: about three
                    # seconds at each connect. Nothing it checks changes until a model file
                    # or the provider does, so reuse a matching recent report.
                    from gpu_proof import app_model_key
                    cache_file=ROOT.parent/'outputs'/'gpu_startup_cache.json'
                    cache_key=app_model_key(provider,str(ROOT))
                    proof=None
                    if cache_key:
                        try:
                            data=json.loads(cache_file.read_text(encoding='utf-8'))
                            age=time.time()-float(data.get('cached_at',0))
                            if data.get('key')==cache_key and 0<=age<=43200:
                                proof=dict(data['report']);proof['cached']=True
                        except (OSError,ValueError,KeyError,TypeError):
                            proof=None
                    if proof is None:
                        result=subprocess.run([sys.executable,"-u",str(helper),str(proof_path),execution]+body_args,
                                              cwd=str(ROOT),env=os.environ.copy(),capture_output=True,
                                              text=True,timeout=120,
                                              creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                        if result.returncode!=0:
                            # The isolated helper loads a second full copy of every
                            # model. On a laptop GPU already holding the live
                            # sessions, DirectML can refuse that allocation and the
                            # hand models come back unproven even though the live
                            # ones run on the GPU. Prove the live sessions instead:
                            # same weights, same provider, no extra memory.
                            tail=' '.join(result.stdout.strip().splitlines()[-2:])
                            print('GPU proof helper failed ('+tail+'), proving live sessions',flush=True)
                            from gpu_proof import prove_engine
                            try:
                                proof=prove_engine(engine,provider,proof_path)
                            except Exception as live_error:
                                raise RuntimeError('helper exit '+str(result.returncode)+' '+tail
                                                   +'; live proof failed: '+str(live_error))
                        proof=json.loads(proof_path.read_text(encoding='utf-8'))
                        if cache_key:
                            try:
                                cache_file.write_text(json.dumps({'key':cache_key,'cached_at':time.time(),
                                                                  'report':proof},ensure_ascii=False),encoding='utf-8')
                            except OSError:
                                pass
                    verified=bool(proof.get('all_models_used_selected_provider'))
                    stats.update(execution_provider=provider,gpu_verified=verified,
                                 gpu_devices=proof.get('gpu_devices',[]))
                    print(('GPU_PROOF_OK ' if verified else 'GPU proof unverified: ') + provider,flush=True)
                except Exception as error:
                    stats.update(execution_provider=provider,gpu_verified=False)
                    print('GPU proof unverified: '+str(error),flush=True)
            TITLE='MS01 | GPU '+provider+' | Body33 + Hand21 + IDs'
            if engine.hand21_backend is not None:
                # AMD DirectML faulted in the first RTMPose run unless a
                # YOLO-style session had already executed in this process
                # (reproduced on the Radeon iGPU; 96 frames stable after this).
                try:
                    from yolo_body import YoloBody
                    warm=YoloBody(ROOT/'yolo26n-pose.onnx')
                    warm_feeds={}
                    for value in warm.session.get_inputs():
                        shape=[v if isinstance(v,int) and v>0 else 1 for v in value.shape]
                        warm_feeds[value.name]=np.zeros(shape,dtype='float32')
                    warm.session.run(None,warm_feeds)
                    engine.gpu_warmup=warm
                    print('GPU_WARMUP yolo ok',flush=True)
                except Exception as error:
                    print('GPU warmup failed: '+str(error),flush=True)
        elif execution=='cpu-test':
            stats.update(execution_provider='CPUExecutionProvider',gpu_verified=False)
            TITLE='MS01 | CPU recognition | Body33 + Hand21 + IDs'
        inference_runner=ResponsiveInference()
        hand21_filter = Hand21Filter(required_hits=1 if args.image else args.hand_hits)
        if not args.headless:
            cv2.namedWindow(TITLE, cv2.WINDOW_NORMAL)
            cv2.resizeWindow(TITLE, 800 if args.fusion else 1152,740 if args.fusion else 497 if classic else 713)
        def pump_inference_ui():
            nonlocal stopping
            if args.headless:return
            # Capture and inference share no mutable frame arrays. While the
            # worker processes one SDK packet, show only the newest IR packet.
            # Depth and exports below still use the inference packet, never a
            # newer packet's depth or sequence.
            preview_now=time.monotonic()
            if classic and not args.fusion and args.preview_fps and not args.image and path and live_preview.due(preview_now):
                try:
                    from frame_adaptation import fit_frame
                    packet=fit_frame(decode_frame(path.read_bytes()))
                    if time.time()-path.stat().st_mtime<1 and live_preview.observe(packet.sequence,preview_now):
                        preview_raw=np.rot90(packet.ir,2) if rotation else packet.ir
                        preview=live_preview.compose(rgb_ir(preview_raw),preview_canvas,
                            age=preview_now-preview_result_at,mirror=mirror)
                        label(preview,'Live IR (current frame)',(12,23))
                        label(preview,f'Skeleton result, age {int((preview_now-preview_result_at)*1000)} ms (expires at 500 ms)',(650,23),scale=.4)
                        label(preview,f'IR {live_preview.fps:.1f} fps | body {body_updates.fps:.1f} Hz | hand model cycles {hand_updates.fps:.1f} Hz',
                              (12,530),scale=.44)
                        cv2.imshow(TITLE,preview)
                except (OSError,ValueError):
                    pass  # A packet can be replaced atomically between reads.
            key=cv2.waitKey(1)&255
            if key in (27,ord('q')):
                stopping=True
            elif key!=255:
                deferred_keys.append(key)
            if first_show is not None and cv2.getWindowProperty(TITLE,cv2.WND_PROP_VISIBLE)<1:
                stopping=True
        capture_restarts=0
        quick_exit_streak=0
        reopen_delay=.2
        last_capture_packet=last_capture_spawn=time.monotonic()
        def reopen_capture(reason):
            # A capture child killed by the job object can leave the UVC stream
            # unusable: the next child opens, negotiates, then stops with
            # frames=0. Reopening the device is the only recovery that does not
            # need the operator to unplug the camera.
            nonlocal child,capture_restarts,last_capture_packet,last_capture_spawn
            capture_restarts+=1
            print(f'CAPTURE_RESTART #{capture_restarts} reason={reason}',flush=True)
            stats.update(capture_restarts=capture_restarts,capture_state='reopening')
            try:
                capture_stop.touch()
                for _ in range(60):
                    if child.poll() is not None:break
                    time.sleep(.05)
                if child.poll() is None:child.kill()
            except Exception as error:
                print('CAPTURE_STOP_FAILED '+str(error),flush=True)
            capture_stop.unlink(missing_ok=True)
            path.unlink(missing_ok=True)
            time.sleep(reopen_delay)
            child=spawn_capture()
            opened=time.monotonic()
            last_capture_packet=last_capture_spawn=opened
            stats.update(capture_pid=child.pid,capture_state='opened')
            return opened
        while not stopping:
            if args.stop_file is not None and args.stop_file.exists():
                stopping=True
                args.stop_file.unlink(missing_ok=True)
                break
            preview_ahead=False
            sdk_depth,sdk_confidence,sdk_scale=None,None,None
            stop_request = OUT / f'stop_{os.getpid()}.request'
            if stop_request.exists():
                stop_request.unlink(missing_ok=True)
                break
            if recorder is not None and time.monotonic()-record_polled >= .25:
                apply_recording()
            if args.seconds and time.monotonic()-started > args.seconds:
                break
            if child is not None and capture_stop is not None:
                probe = time.monotonic()
                exited = child.poll() is not None
                if exited or (probe-last_capture_packet)>args.capture_stall_seconds:
                    if exited and (probe-last_capture_spawn)<2:
                        quick_exit_streak+=1
                        reopen_delay=min(5.0,0.5*quick_exit_streak)
                        reason=f'child exited code={child.returncode} before first packet'
                    else:
                        quick_exit_streak=0
                        reopen_delay=.2
                        reason=(f'child exited code={child.returncode}' if exited
                                else f'no SDK packet for {probe-last_capture_packet:.1f}s')
                    if capture_restarts>=args.capture_restarts or quick_exit_streak>2:
                        # Repeating a failing init (no device at all) sixty times
                        # helps nobody: hand over to the workstation's own retry,
                        # which pauses for two seconds and recovers on re-plug.
                        print(f'CAPTURE_GIVEUP restarts={capture_restarts} streak={quick_exit_streak} last={reason}',flush=True)
                        if exited:
                            try:
                                log=(OUT/'native_capture.log').read_text(errors='replace')[-16000:]
                            except OSError:
                                log=''
                            failure=capture_failure(child.returncode,log)
                        else:
                            failure=dict(reason='capture_stalled',message=reason)
                        stats.update(capture_state='gave_up',capture_error=reason,
                                     capture_failure_reason=failure['reason'],error=failure['message'])
                        stopping=True
                        break
                    reopen_capture(reason)
                    continue
            if args.camera is not None:
                if camera_capture is None:
                    camera_capture=cv2.VideoCapture(args.camera, cv2.CAP_DSHOW)
                    camera_capture.set(cv2.CAP_PROP_FRAME_WIDTH,640)
                    camera_capture.set(cv2.CAP_PROP_FRAME_HEIGHT,480)
                    if not camera_capture.isOpened():
                        raise RuntimeError(f'打不开摄像头 {args.camera}')
                ok, bgr = camera_capture.read()
                if not ok or bgr is None:
                    time.sleep(.05); continue
                if bgr.shape[1] != 640 or bgr.shape[0] != 480:
                    bgr = cv2.resize(bgr,(640,480),interpolation=cv2.INTER_AREA)
                # 引擎收 RGB；彩色帧直接给，不再转灰度——COCO 模型见过彩色。
                raw = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
                camera_sequence += 1
                sequence, sdk_timestamp = camera_sequence, None
                active = True
            if args.image:
                raw = cv2.imread(str(args.image), cv2.IMREAD_UNCHANGED)
                if raw is None:
                    raise ValueError(f'Cannot read image: {args.image}')
                if raw.ndim==3:
                    # The station saves raw previews as BGR PNG. IR is a single
                    # plane; a colour file must not fail the 640x480 shape check.
                    raw = cv2.cvtColor(raw[:,:,:3], cv2.COLOR_BGR2GRAY)
                if raw.shape != (480,640):
                    # Still images may arrive at the camera's 1280x960 size; the
                    # live path already fits SDK frames the same way.
                    raw = cv2.resize(raw,(640,480),interpolation=cv2.INTER_AREA)
                sequence, sdk_timestamp = 1, None
                active = True
            else:
                frame = None
                try:
                    path = resolve_frame_path(path,managed=child is not None,explicit=args.shared_frame is not None)
                    if path and path.exists():
                        frame = decode_frame(path.read_bytes())
                except (OSError, ValueError):
                    if child is None and args.shared_frame is None:
                        path = None
                now = time.monotonic()
                try:
                    fresh = time.time()-path.stat().st_mtime < 2 if path else False
                except OSError:
                    fresh = False
                if frame is not None and frame.sequence != last_sequence and fresh:
                    from frame_adaptation import fit_frame
                    stats['sdk_source_shape']=list(frame.ir.shape)
                    frame=fit_frame(frame)
                    last_sequence, last_change = frame.sequence, now
                    if child is not None:
                        last_capture_packet = now
                        stats['capture_state'] = 'streaming'
                    raw, sequence, sdk_timestamp = frame.ir, frame.sequence, frame.timestamp
                    if frame.depth_aligned:
                        sdk_depth,sdk_confidence,sdk_scale=frame.depth,frame.confidence,frame.depth_scale_m
                    active = True
                else:
                    active = False
            if active:
                tick = time.monotonic()
                if rotation:
                    raw = np.rot90(raw, 2).copy()
                    if sdk_depth is not None:sdk_depth=np.rot90(sdk_depth,2).copy()
                    if sdk_confidence is not None:sdk_confidence=np.rot90(sdk_confidence,2).copy()
                if raw.shape != (480, 640):
                    raise ValueError(f'Expected MS01 640x480 IR, got {raw.shape}')
                if args.headless:
                    rgb, people, details, rois = engine.process(raw, refine,sdk_depth,sdk_scale if args.depth_scale_verified else None,sdk_confidence)
                else:
                    rgb, people, details, rois = inference_runner.call(engine.process,raw,refine,sdk_depth,sdk_scale if args.depth_scale_verified else None,sdk_confidence,pump=pump_inference_ui)
                if stopping:break
                hand_sources = {}
                hands21 = []
                if classic:
                    hands21 = hand21_filter.update(people, details if refine else [], time.monotonic(),raw=raw)
                    for hand in hands21:
                        hand['ranges21']=(annotate_points(hand['points'],sdk_depth,valid_indices=hand['valid_indices'],
                            scale_m=sdk_scale,confidence=sdk_confidence) if sdk_depth is not None else
                            [dict(valid=False,raw_value=None,meters=None,source='MS01 SDK',reason='depth_not_available') for _ in hand['points']])
                        # A 2D association to a different visible range layer is
                        # ambiguous; do not attach this hand to that person.
                        if sdk_depth is not None and sdk_scale and args.depth_scale_verified and hand['person_id'] is not None:
                            person=next((a for pid,a,_ in people if pid==hand['person_id']),None)
                            if person is not None and hand['part'] in ('left','right'):
                                wrist=15 if hand['part']=='left' else 16
                                wrist_range=sample_depth(sdk_depth,person[wrist,:2],scale_m=sdk_scale)
                                hand_range=hand['ranges21'][0]
                                if wrist_range['valid'] and hand_range['valid'] and abs(wrist_range['meters']-hand_range['meters'])>.25:
                                    hand.update(person_id=None,part='unassigned',ownership='depth_layer_conflict')
                    for hand in hands21:
                        if hand['person_id'] is None:continue
                        hand_sources.setdefault(hand['person_id'], {})[hand['part']] = (
                            'hand_tracked' if hand['state']=='tracked' else 'hand_refined')
                elapsed = time.monotonic()-tick
                quality=ir_quality(raw)
                range_by_id={pid:body_ranges(arr,sdk_depth,sdk_scale,sdk_confidence,
                    excluded_indices=engine.last_body_stability.get(pid,{}).get('changed_indices',[])) for pid,arr,_ in people}
                pose26_by_id=dict(getattr(engine,'last_pose26_by_id',{}))
                range26_by_id={pid:body_ranges(arr26,sdk_depth,sdk_scale,sdk_confidence) for pid,arr26 in pose26_by_id.items()}
                frames += 1
                completed_at=time.monotonic()
                body_updates.observe(frames,completed_at)
                if engine.last_metrics.get('hand_pose_calls',0):hand_updates.observe(frames,completed_at)
                nh = sum(d['kind'] == 'hand' for d in details)
                nf = sum(d['kind'] == 'face' for d in details)
                hand_frames += bool(nh)
                face_frames += bool(nf)
                both_frames += bool(nh and nf)
                hold_ids = set()
                if hold_seconds > 0:
                    now_hold = time.monotonic()
                    current_ids = set(pid for pid, _, _ in people)
                    for pid, arr, det in people:
                        hold_cache[pid] = (arr, det, now_hold, pose26_by_id.get(pid), range26_by_id.get(pid))
                    for pid in list(hold_cache):
                        if pid in current_ids:
                            continue
                        arr, det, seen, held_p26, held_r26 = hold_cache[pid]
                        if now_hold - seen <= hold_seconds:
                            people.append((pid, arr, det))
                            hold_ids.add(pid)
                            if held_p26 is not None and held_r26 is not None:
                                pose26_by_id[pid] = held_p26
                                range26_by_id[pid] = held_r26
                        else:
                            del hold_cache[pid]
                status = f'{1/max(.001, elapsed):.1f} inference fps | hand refinement {refine} | rotation {rotation}'
                if stats.get('execution_provider'):status+=' | '+stats['execution_provider']
                if engine.last_body_backend=='yolo_close_range':
                    status += ' | YOLO body fallback'
                if hold_ids:
                    status += f' | HOLD {len(hold_ids)} (last pose kept <= {int(hold_seconds*1000)} ms)'
                if engine.last_counts.get('duplicates_merged'):
                    status += f" | duplicate poses merged {engine.last_counts['duplicates_merged']}"
                if engine.last_counts.get('hand_dominated'):
                    status += f" | hand-as-body vetoed {engine.last_counts['hand_dominated']}"
                partial=','.join(f'{pid}:{state}' for pid,state in engine.last_body_states.items()
                                 if state!='full')
                if partial:
                    status += f' | partial {partial}'
                if engine.last_metrics.get('hand_deferred'):
                    status += ' | hands: current-image flow'
                if classic:
                    applied = len(hands21)
                    fresh = sum(hand['state']=='observed' for hand in hands21)
                    status += f' | Hands fresh {fresh}, tracked {applied-fresh} | calls {engine.last_metrics.get("hand_calls",0)}'
                    status += ' | SDK DEPTH 6 PREVIEW'
                    status += (' | cm (scale check pending)' if sdk_scale and not args.depth_scale_verified else
                               ' | SDK ranges cm' if sdk_scale else ' | SDK raw ranges' if sdk_depth is not None else ' | no SDK depth')
                    if quality['clipped_pixel_fraction']>=.1:
                        status+=f" | IR saturated {quality['clipped_pixel_fraction']:.0%} (near field)"
                # The station shows the raw IR PNG and draws skeletons in C#.
                # Full-canvas drawing here would add ~20 ms per frame and delay
                # the keypoints that actually drive the visible overlay.
                canvas=None
                evidence_pending = classic and bool(hands21) and 'aligned_hand' not in evidence_saved
                need_canvas = (not args.raw_preview) or args.fusion or evidence_pending or not classic
                if classic and need_canvas:
                    canvas, observations = render_classic(rgb, people, mirror, numbers, status, hand_sources, hands21)
                elif not classic:
                    canvas, observations = render(rgb, people, details, rois, mirror, numbers, status)
                else:
                    observations=[]
                if classic and ranges_visible and canvas is not None:
                    pane=canvas[32:512,640:];occupied=[]
                    for pid,arr,_ in people:
                        if pid not in range_by_id:continue
                        indices=[i for i,p in enumerate(arr) if p[3]>=.6 and i not in range(17,23)]
                        occupied=draw_ranges(pane,arr,range_by_id[pid],'B',PERSON_COLORS[(pid-1)%len(PERSON_COLORS)],mirror,occupied,indices,
                            provisional=bool(sdk_scale and not args.depth_scale_verified))
                    for hand in hands21:
                        occupied=draw_ranges(pane,hand['points'],hand['ranges21'],'H',(100,240,130),mirror,occupied,hand['valid_indices'],
                            provisional=bool(sdk_scale and not args.depth_scale_verified))
                if hold_ids and canvas is not None:
                    for pid, arr, det in people:
                        if pid not in hold_ids:
                            continue
                        hx, hy = int(arr[0, 0] * 640), int(arr[0, 1] * 480)
                        cv2.putText(canvas, 'HOLD', (min(600, max(4, hx + 8)), max(14, hy - 8)),
                                    cv2.FONT_HERSHEY_SIMPLEX, .5, (0, 165, 255), 1)
                if classic and args.fusion:
                    from ir_depth_view import fused_canvas
                    canvas=fused_canvas(canvas,rgb,sdk_depth,sdk_scale,mirror,status)
                    live_preview.observe(sequence,time.monotonic())
                journal.record(engine.tracker.drain_events(), observations,
                               datetime.now().isoformat(timespec='milliseconds'), sequence)
                stats.update(sequence=sequence, sdk_timestamp=sdk_timestamp, processed=frames,
                             hand_frames=hand_frames, face_frames=face_frames, both_frames=both_frames,
                             hands=nh, faces=nf, person_ids=[p[0] for p in people],
                             total_ids=engine.tracker.total_ids, inference_ms=round(elapsed*1000, 1),
                             frame_path=str(path), rotation=rotation, roi_refine=refine,
                             layout='classic' if classic else 'detail_panels', hand_sources=hand_sources,
                             ir_quality=quality,
                             sdk_depth_available=sdk_depth is not None,sdk_depth_scale_m=sdk_scale,
                             depth_scale_verified=args.depth_scale_verified,id_memory_seconds=args.id_memory_seconds,
                             memory_entries=len(engine.tracker.memory),
                             hands21_count=len(hands21), hands21_states=[dict(person_id=d['person_id'],part=d['part'],
                                 state=d['state'],age_ms=d['age_ms'],valid_joints=len(d['valid_indices'])) for d in hands21],
                             window_visible=bool(not args.headless and cv2.getWindowProperty(TITLE, cv2.WND_PROP_VISIBLE) > 0),
                             stale=False, updated_at=datetime.now().isoformat())
                stats.update(engine.last_metrics)
                stats.update(body_updates_hz=round(body_updates.fps,2),
                             hand_model_cycles_hz=round(hand_updates.fps,2),
                             preview_fps=round(live_preview.fps,2),preview_frames=live_preview.frames,
                             preview_target_fps=args.preview_fps,
                             performance_note='Preview uses new IR frames; body/hand model rates reported separately')
                stats['body_counts']=engine.last_counts
                stats['body_states']=engine.last_body_states
                stats['leg_corrected_ids'] = [pid for pid,info in engine.last_leg_refinement.items() if info['corrected']]
                stats['body_stabilized_ids']=[pid for pid,info in engine.last_body_stability.items() if info['corrected']]
                stats['body_sources']=engine.last_body_sources
                # 手势与关节角都在已有数据上算，不额外跑模型；失败只记一行日志，
                # 不能因为一个几何量算不出来就把画面停掉。
                gestures = {}
                if hands21:
                    try:
                        gestures = gesture.classify_hands(hands21)
                        for hand in hands21:
                            verdict = gestures.get(hand.get('part'))
                            if verdict is not None:
                                hand['gesture'] = dict(code=verdict.code, label=verdict.label,
                                                       certain=verdict.certain,
                                                       confidence=verdict.confidence,
                                                       reason=verdict.reason)
                        stats['gesture_text'] = gesture.summary(gestures)
                    except Exception as error:
                        print('GESTURE_FAILED '+str(error), flush=True)
                angles_by_id = {}
                if people:
                    try:
                        for pid, arr, _ in people:
                            points = pose_metrics.points_from_keypoints(
                                dict(pose33_model=arr.tolist()), range_by_id.get(pid))
                            angles_by_id[pid] = pose_metrics.joint_angles(points, intrinsics)
                    except Exception as error:
                        print('ANGLES_FAILED '+str(error), flush=True)
                # ROI 热重载：按 mtime 轮询 config/roi.json，变化时重载 RoiCounter，
                # 使得 C# 端刚画好的区域立刻参与计数。
                _roi_now=time.monotonic()
                if _roi_now>=roi_reload_at:
                    roi_reload_at=_roi_now+0.5
                    try:
                        if Path(roi_path).is_file():
                            _mt=Path(roi_path).stat().st_mtime
                            if _mt!=roi_mtime:
                                roi_mtime=_mt
                                _loaded=roi_counter.RoiCounter.load(roi_path)
                                if _loaded is not None:
                                    roi=_loaded
                                    print(f'ROI_RELOADED regions={[r.name for r in roi.regions]}',flush=True)
                        elif roi is not None:
                            roi=None;roi_mtime=None
                            print('ROI_CLEARED',flush=True)
                    except Exception as error:
                        print('ROI_RELOAD_FAILED '+str(error),flush=True)
                roi_result = None
                if roi is not None:
                    try:
                        positions = roi_counter.people_positions(
                            [dict(id=pid, pose33_model=arr.tolist()) for pid, arr, _ in people])
                        fresh_events = roi.update(positions, time.monotonic()-started)
                        if fresh_events:
                            for event in fresh_events:
                                roi_log.write(json.dumps(event, ensure_ascii=False)+'\n')
                            roi_log.flush()
                            stats['roi_events'] = len(roi.events)
                        roi_result = dict(counts=roi.counts(), text=roi.summary(),
                                          events=fresh_events, dwell_total=len(roi.events))
                        stats['roi_text'] = roi.summary()
                    except Exception as error:
                        print('ROI_FAILED '+str(error), flush=True)
                keypoints = dict(sequence=sequence, sdk_timestamp=sdk_timestamp,
                                 coordinate_system='normalized IR image; model_z relative, NOT measured ToF depth',
                                 image_size=[640,480], rotation=rotation, mirror_display_only=mirror,
                                 # HOLD entries have no fresh model pose; re-export
                                 # their last pose, otherwise the overlay flickers
                                 # even though the hold cache claims to prevent it.
                                 people=[dict(id=pid, pose33=arr.tolist(),
                                    pose33_model=(engine.last_model_poses.get(pid,arr)).tolist(),range33=range_by_id[pid],
                                    **({'pose26': pose26_by_id[pid].tolist(), 'range26': range26_by_id[pid]}
                                       if pid in pose26_by_id and pid in range26_by_id else {}),
                                    angles={name:dict(angle_deg=item['angle_deg'],plane=item['plane'],
                                                      method=item['method'],notes=item['notes'])
                                            for name,item in angles_by_id.get(pid,{}).items()})
                                    for pid, arr, _ in people if pid in range_by_id],
                                 sdk_range=dict(source='same FrameMsg: depth + IR',scale_m=sdk_scale,
                                     scale_verified=args.depth_scale_verified,display_unit='cm' if sdk_scale else 'raw SDK units',
                                     measurement='surface range at the 2D landmark, not anatomical depth'),
                                 intrinsics=(intrinsics.to_dict() if intrinsics is not None else None),
                                 roi=roi_result,
                                 leg_refinement=engine.last_leg_refinement,
                                 body_stability=engine.last_body_stability,body_sources=engine.last_body_sources,
                                 body_states=engine.last_body_states,
                                 hand_sources=hand_sources,
                                 hands21=hands21, hand_render_valid_indices={},
                                 body_counts=engine.last_counts,
                                 ir_quality=quality,
                                 details=[] if classic else details)
                # 低延迟通道：体感乒乓/射击这类消费者只要骨架和手。
                # 主 latest_keypoints.json 仍与预览图同帧发布（0.12 s），
                # 这里单独按推理节奏发一份 4 KB 的紧凑帧，不动原来那条链路，
                # 也不会让实时感知页出现"骨架比画面快半拍"的错位。
                fast_now = time.monotonic()
                if fast_now - last_fast_pose >= .008:
                    last_fast_pose = fast_now
                    try:
                        publish_json(OUT/'latest_pose_fast.json', dict(
                            sequence=sequence, stale=False, image_size=[640,480],
                            mirror_display_only=mirror,
                            people=[dict(id=pid, pose33=arr.tolist(), range33=range_by_id[pid],
                                         **({'pose26': pose26_by_id[pid].tolist(), 'range26': range26_by_id[pid]}
                                            if pid in pose26_by_id and pid in range26_by_id else {}))
                                    for pid, arr, _ in people if pid in range_by_id],
                            hands21=hands21), compact=True)
                    except Exception as fast_error:
                        print('FAST_POSE_FAILED '+str(fast_error), flush=True)
                if classic and applied and 'aligned_hand' not in evidence_saved:
                    evidence = OUT/'hand_alignment_check'
                    evidence.mkdir(exist_ok=True)
                    cv2.imwrite(str(evidence/'live_refined_hand.png'),canvas)
                    cv2.imwrite(str(evidence/'live_refined_hand_raw16.png'),raw)
                    write_json(evidence/'live_refined_hand.json',keypoints)
                    evidence_saved.add('aligned_hand')
                now_save = time.monotonic()
                # 按 --preview-fps 发布预览（默认 30 Hz），优先写零拷贝共享内存 preview.mmap 避免 PNG 编解码拖慢帧率。
                if args.image or now_save-last_preview_save >= preview_interval:
                    write_json(OUT/'latest_keypoints.json', keypoints)
                    published = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR) if args.raw_preview else canvas
                    colored = None
                    if args.depth_preview and sdk_depth is not None:
                        depth = sdk_depth.astype('float32')
                        valid = depth > 0
                        if valid.any():
                            near = np.percentile(depth[valid], 2)
                            far = np.percentile(depth[valid], 98)
                            span = max(1.0, far - near)
                            normalized = np.clip((depth - near) * (255.0 / span), 0, 255).astype('uint8')
                            colored = cv2.applyColorMap(normalized, cv2.COLORMAP_TURBO)
                            colored[~valid] = 0
                            cv2.imwrite(str(OUT/'latest_depth.png'), colored, [cv2.IMWRITE_PNG_COMPRESSION, 1])
                            sdk_depth.astype('<u2').tofile(str(OUT/'latest_depth16.raw'))
                    if mmap_writer is not None and published is not None and published.shape[:2] == (480, 640):
                        try:
                            if colored is not None and colored.shape[:2] == (480, 640):
                                mmap_writer.write(np.hstack((published, colored)), sequence)
                            else:
                                mmap_writer.write(published, sequence)
                        except Exception:
                            pass
                    cv2.imwrite(str(OUT/'latest_preview.png'), published, [cv2.IMWRITE_PNG_COMPRESSION, 1])
                    write_json(OUT/'latest_publish.json', dict(sequence=int(sequence), stale=False,
                                                               keypoints='latest_keypoints.json',
                                                               preview='latest_preview.png',
                                                               depth_raw=('latest_depth16.raw' if sdk_depth is not None else None),
                                                               depth_shape=([int(sdk_depth.shape[0]),int(sdk_depth.shape[1])] if sdk_depth is not None else None),
                                                               saved_at=datetime.now().isoformat(timespec='milliseconds')))
                    # Recording happens here, on the same tuple the page draws:
                    # the IR, the depth of that packet and the keypoints inferred
                    # from it. Hooking any earlier would let a replay pair a
                    # skeleton with a neighbour frame's depth.
                    if recorder is not None and recorder.state=='recording':
                        recorder.write(sequence, rgb[:,:,0], sdk_depth, keypoints, people=len(people))
                    last_preview_save = now_save
                if args.image or now_save-last_save >= 1:
                    write_json(OUT/'live_stats.json', stats)
                    last_save = now_save
                if args.image:
                    break
                if canvas is not None:
                    preview_canvas=canvas.copy();preview_result_at=tick
                # A newer camera image may already have been presented while
                # inference was running. Do not display an older IR image again.
                if classic and not args.fusion and args.preview_fps and not args.headless and live_preview.sequence is not None and live_preview.sequence!=sequence:
                    pump_inference_ui()
                    preview_ahead=True
            elif time.monotonic()-last_change > 1:
                if time.monotonic()-last_idle_at < 1:
                    time.sleep(.05)
                    continue
                last_idle_at=time.monotonic()
                hand21_filter.clear()
                engine.hand_cache.entries.clear()
                if engine.hand21_backend:engine.hand21_backend.clear()
                if engine.body_acquirer:engine.body_acquirer.reset()
                engine.body_stability.reset()
                engine.tracker.update([], time.monotonic())
                journal.record(engine.tracker.drain_events(), [], datetime.now().isoformat(), last_sequence or 0)
                canvas = np.zeros((552 if classic else 792, 1280, 3), np.uint8)
                message = f'Waiting for fresh {source_name} frames'
                if child is not None and child.poll() is not None:
                    try:
                        log=(OUT/('native_capture.log' if args.native_capture else 'capture.log')).read_text(errors='replace')[-16000:]
                    except OSError:log=''
                    failure=capture_failure(child.returncode,log)
                    message=failure['message']
                    label(canvas,failure['action'],(30,180),scale=.5)
                    stats['error']=message
                    stats['capture_failure_reason']=failure['reason']
                label(canvas, message, (30, 150), scale=.56)
                label(canvas, 'Q / Esc: exit', (50, 200))
                clear_live_landmarks(stats)
                stats.update(
                             window_visible=bool(not args.headless and cv2.getWindowProperty(TITLE,cv2.WND_PROP_VISIBLE)>0),
                             updated_at=datetime.now().isoformat())
                if time.monotonic()-last_save >= 1:
                    write_json(OUT/'live_stats.json', stats)
                    write_json(OUT/'latest_keypoints.json', dict(stale=True, people=[], details=[], hands21=[]))
                    write_json(OUT/'latest_publish.json', dict(sequence=0, stale=True,
                                                               keypoints='latest_keypoints.json',
                                                               preview='latest_preview.png',
                                                               saved_at=datetime.now().isoformat(timespec='milliseconds')))
                    if args.raw_preview:
                        # No frame has arrived yet: keep the previous image instead
                        # of touching an undefined rgb buffer (crashed the process).
                        if 'rgb' in locals() and rgb is not None:
                            cv2.imwrite(str(OUT/'latest_preview.png'), cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))
                    else:
                        cv2.imwrite(str(OUT/'latest_preview.png'), canvas)
                    # A stopped stream must not keep showing the last depth map
                    # as if it were current.
                    if args.depth_preview:
                        try:(OUT/'latest_depth.png').unlink(missing_ok=True)
                        except OSError:pass
                        try:(OUT/'latest_depth16.raw').unlink(missing_ok=True)
                        except OSError:pass
                    last_save = time.monotonic()
            else:
                time.sleep(.005)
                continue
            if not args.headless:
                if not preview_ahead:cv2.imshow(TITLE, canvas)
                if first_show is None:
                    first_show = time.monotonic()
                    if os.name == 'nt':
                        cv2.setWindowProperty(TITLE, cv2.WND_PROP_TOPMOST, 1)
                elif first_show and time.monotonic()-first_show > 2:
                    if os.name == 'nt':
                        cv2.setWindowProperty(TITLE, cv2.WND_PROP_TOPMOST, 0)
                    first_show = 0
                keys=deferred_keys+[cv2.waitKey(1)&255]
                deferred_keys=[]
                if any(key in (27,ord('q')) for key in keys) or cv2.getWindowProperty(TITLE, cv2.WND_PROP_VISIBLE) < 1:
                    break
                for key in keys:
                    if key == ord('r'):
                        rotation = 180-rotation
                        engine.tracker.rotate180()
                        engine.hand_cache.entries.clear()
                        engine._last_hand_boxes.clear()
                        hand21_filter.clear()
                        if engine.hand21_backend:engine.hand21_backend.clear()
                        if engine.body_acquirer:engine.body_acquirer.reset()
                        engine.body_stability.reset()
                    if key == ord('m'):mirror = not mirror
                    if key == ord('n'):numbers = not numbers
                    if key == ord('z'):ranges_visible=not ranges_visible
                    if key == ord('d'):
                        refine = not refine
                        engine.hand_cache.entries.clear()
                        hand21_filter.clear()
                        if engine.hand21_backend:engine.hand21_backend.clear()
            if not active:
                time.sleep(.02)
    except Exception as exc:
        stats['error'] = str(exc)
        raise
    finally:
        if roi_log is not None:
            try:
                roi_log.close()
            except OSError:
                pass
        if recorder is not None:
            # Close the take before anything else: a half-written tail would be
            # dropped by the reader anyway, but the manifest must say "finished".
            try:
                recorder.close()
                publish_json(OUT/'recording.json', recorder.summary(include_path=True))
            except Exception as error:
                print('RECORD_CLOSE_FAILED '+str(error), flush=True)
        if inference_runner:inference_runner.close()
        if engine:
            engine.close()
        journal.close()
        if child:
            if capture_stop:
                capture_stop.touch()
            else:
                child.terminate()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=5)
        if capture_log:
            capture_log.close()
        if scratch:
            scratch.cleanup()
        cv2.destroyAllWindows()
        if not args.image:
            clear_live_landmarks(stats)
            write_json(OUT/'latest_keypoints.json',dict(stale=True,people=[],details=[],hands21=[]))
            write_json(OUT/'latest_publish.json',dict(sequence=0,stale=True,keypoints='latest_keypoints.json',
                                                      preview='latest_preview.png',
                                                      saved_at=datetime.now().isoformat(timespec='milliseconds')))
        stats.update(running=False, stopped_at=datetime.now().isoformat())
        write_json(OUT/'live_stats.json', stats)
        if mmap_writer is not None:
            try:
                mmap_writer.close()
            except Exception:
                pass
        if camera_session:camera_session.close()


if __name__ == '__main__':
    main()
