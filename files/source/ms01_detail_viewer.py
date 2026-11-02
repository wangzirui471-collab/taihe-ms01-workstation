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
from classic_hands import HandRefiner
from atomic_json import publish_json
from leg_refinement import refine_legs

OUT = ROOT.parent / 'outputs/hand_face_viewer'
TITLE = 'MS01 HAND FIX v3 | IR + Original Pose Points + IDs'
CLASSIC_EDGES = [(c.start,c.end) for c in vision.PoseLandmarksConnections.POSE_LANDMARKS
                 if frozenset((c.start,c.end)) not in (frozenset((17,19)),frozenset((18,20)))]
HAND_EDGES = [(c.start, c.end) for c in vision.HandLandmarksConnections.HAND_CONNECTIONS]
FACE_EDGES = [(c.start, c.end) for c in vision.FaceLandmarksConnections.FACE_LANDMARKS_CONTOURS]
for name in ('FACE_LANDMARKS_LEFT_IRIS', 'FACE_LANDMARKS_RIGHT_IRIS'):
    FACE_EDGES.extend((c.start, c.end) for c in getattr(vision.FaceLandmarksConnections, name))


def rgb_ir(raw):
    low, high = np.percentile(raw, (1, 99.5))
    gray = np.clip((raw.astype(np.float32)-low) * (255/max(1, high-low)), 0, 255).astype(np.uint8)
    gray = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(gray)
    return cv2.cvtColor(gray, cv2.COLOR_GRAY2RGB)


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
    def __init__(self, max_people=4, hands_only=False):
        def base(name):
            return python.BaseOptions(model_asset_buffer=(ROOT/name).read_bytes(),
                                      delegate=python.BaseOptions.Delegate.CPU)
        self.pose = vision.PoseLandmarker.create_from_options(vision.PoseLandmarkerOptions(
            base_options=base('pose_landmarker_full.task'),
            running_mode=vision.RunningMode.VIDEO, num_poses=max_people,
            min_pose_detection_confidence=.5, min_pose_presence_confidence=.5,
            min_tracking_confidence=.4))
        self.hand = vision.HandLandmarker.create_from_options(vision.HandLandmarkerOptions(
            base_options=base('hand_landmarker.task'), num_hands=max_people*2,
            min_hand_detection_confidence=.35, min_hand_presence_confidence=.35))
        self.face = None if hands_only else vision.FaceLandmarker.create_from_options(vision.FaceLandmarkerOptions(
            base_options=base('face_landmarker.task'), num_faces=max_people,
            min_face_detection_confidence=.35, min_face_presence_confidence=.35))
        self.tracker = PersonTracker(keep_seconds=2.0)
        self.timestamp = 0

    def close(self):
        for model in (self.pose, self.hand, self.face):
            if model:
                model.close()

    @staticmethod
    def image(rgb):
        return mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb))

    def process(self, raw, refine=True):
        h, w = raw.shape
        rgb = rgb_ir(raw)
        self.timestamp = max(self.timestamp + 1, int(time.monotonic()*1000))
        result = self.pose.detect_for_video(self.image(rgb), self.timestamp)
        candidates = []
        leg_info = []
        for landmarks in result.pose_landmarks:
            arr, info = refine_legs(raw, to_array(landmarks))
            detection = pose_geometry(arr)
            if detection is not None:
                candidates.append((arr, detection))
                leg_info.append(info)
        ids = self.tracker.update([d for _, d in candidates], time.monotonic())
        self.last_leg_refinement = dict(zip(ids, leg_info))
        people = [(pid, arr, det) for pid, (arr, det) in zip(ids, candidates)]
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

        details, occupied = [], set()
        # Whole-frame detectors also work when only a close-up hand/face is in view.
        for kind, model, anchors in (('hand', self.hand, hand_anchors), ('face', self.face, face_anchors)):
            if model is None:
                continue
            detected = model.detect(self.image(rgb))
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
                if (kind, pid, part) in occupied:
                    continue
                x0, y0, x1, y1 = box
                crop = prepare_detail_crop(rgb, raw, box, kind)
                detected = (self.hand if kind == 'hand' else self.face).detect(self.image(crop))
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
            if hand_sources.get(pid,{}).get(part) == 'hand_refined':
                display_arr[list(indices),3] = 1
            else:
                display_arr[list(indices[1:]),3] = 0
        rendered.append((pid,display_arr,detection))
    return rendered


def render_classic(rgb, people, mirror, numbers, status, hand_sources=None):
    rendered=hand_render_people(people,hand_sources or {})
    ir, skeleton, observations = draw_views(rgb, rendered, mirror, numbers, 'points', 'points', CLASSIC_EDGES)
    background = np.all(skeleton == (28,20,16), axis=2)
    skeleton[background] = 0
    canvas = np.zeros((552,1280,3), np.uint8)
    canvas[32:512,:640], canvas[32:512,640:] = ir, skeleton
    label(canvas, 'IR + original pose landmarks', (12,23))
    label(canvas, 'Skeleton + person IDs', (652,23))
    label(canvas, status, (12,531), scale=.43)
    label(canvas, 'R rotate | M mirror | N numbers | D hand refinement | Q / Esc exit', (12,549), scale=.43)
    return canvas, observations


def find_frame():
    root = Path(r'\\wsl$\Ubuntu\tmp') if os.name == 'nt' else Path('/tmp')
    paths = list(root.glob('ms01-live-*/latest.bin'))
    return max(paths, key=lambda p: p.stat().st_mtime) if paths else None


def resolve_frame_path(current, managed=False, explicit=False):
    # Owned producers need time to create their first file. Do not switch away
    # from that destination to an unrelated /tmp or UNC capture session.
    if managed or explicit:
        return current
    if current is None or not current.exists():
        return find_frame()
    return current


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--shared-frame', type=Path)
    parser.add_argument('--image', type=Path)
    parser.add_argument('--headless', action='store_true')
    parser.add_argument('--detail-panels', action='store_true', help='Experimental expanded face/hand UI; off by default')
    parser.add_argument('--seconds', type=float, default=0)
    parser.add_argument('--rotate', type=int, choices=(0, 180), default=0)
    parser.add_argument('--capture', action='store_true', help='Linux SDK capture child')
    parser.add_argument('--native-capture', action='store_true', help='Windows native SDK capture child')
    parser.add_argument('--max-people', type=int, choices=range(1, 9), default=4)
    args = parser.parse_args()
    classic = not args.detail_panels
    OUT.mkdir(parents=True, exist_ok=True)
    records = OUT / 'person_records'
    records.mkdir(exist_ok=True)
    record_path = records / f'people_{datetime.now():%Y%m%d_%H%M%S}_{os.getpid()}.csv'
    journal = PersonJournal(record_path)
    engine, child, scratch, capture_log = None, None, None, None
    capture_stop = None
    stopping = False
    def stop(*_):
        nonlocal stopping
        stopping = True
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    frames, hand_frames, face_frames, both_frames = 0, 0, 0, 0
    first_show = None
    evidence_saved = set()
    mirror, numbers, refine, rotation = False, False, True, args.rotate
    started = time.monotonic()
    last_sequence, last_change, last_save = None, started, 0
    path = args.shared_frame
    source_name = 'Windows native SDK IR' if args.native_capture else 'Linux SDK IR'
    stats = dict(pid=os.getpid(), running=True, source=source_name, records_file=str(record_path),
                 processed=0, window_visible=False, stale=True)
    try:
        if args.native_capture:
            if os.name != 'nt' or args.capture or args.shared_frame:
                raise ValueError('--native-capture requires Windows and an exclusive source')
            runtime = ROOT/'native_runtime'
            runtime.mkdir(exist_ok=True)
            scratch = tempfile.TemporaryDirectory(prefix='ms01-live-',dir=runtime)
            path = Path(scratch.name)/'latest.bin'
            capture_stop = Path(scratch.name)/'stop.request'
            exe = ROOT/'windows_capture/ms01_capture_win.exe'
            capture_log = (OUT/'native_capture.log').open('w')
            child = subprocess.Popen([str(exe),str(exe.parent/'config/LensType'),str(path),
                                      str(capture_stop),str(os.getpid())],cwd=exe.parent,
                                     stdout=capture_log,stderr=subprocess.STDOUT,
                                     creationflags=subprocess.CREATE_NO_WINDOW)
            stats.update(capture_pid=child.pid,frame_path=str(path))
        if args.capture:
            if os.name == 'nt':
                raise RuntimeError('--capture requires Linux; Windows uses --shared-frame')
            scratch = tempfile.TemporaryDirectory(prefix='ms01-live-')
            path = Path(scratch.name) / 'latest.bin'
            capture_log = (OUT/'capture.log').open('w')
            child = subprocess.Popen([str(ROOT/'ms01_live_capture'), str(ROOT/'ms01_probe_config'), str(path)],
                                     stdout=capture_log, stderr=subprocess.STDOUT)
        engine = DetailEngine(args.max_people, hands_only=classic)
        hand_refiner = HandRefiner()
        if not args.headless:
            cv2.namedWindow(TITLE, cv2.WINDOW_NORMAL)
            cv2.resizeWindow(TITLE, 1152, 497 if classic else 713)
        while not stopping:
            stop_request = OUT / f'stop_{os.getpid()}.request'
            if stop_request.exists():
                stop_request.unlink(missing_ok=True)
                break
            if args.seconds and time.monotonic()-started > args.seconds:
                break
            if args.image:
                raw = cv2.imread(str(args.image), cv2.IMREAD_UNCHANGED)
                if raw is None:
                    raise ValueError(f'Cannot read image: {args.image}')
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
                if frame is not None and frame.sequence != last_sequence and time.time()-path.stat().st_mtime < 2:
                    last_sequence, last_change = frame.sequence, now
                    raw, sequence, sdk_timestamp = frame.ir, frame.sequence, frame.timestamp
                    active = True
                else:
                    active = False
            if active:
                tick = time.monotonic()
                if rotation:
                    raw = np.rot90(raw, 2).copy()
                if raw.shape != (480, 640):
                    raise ValueError(f'Expected MS01 640x480 IR, got {raw.shape}')
                rgb, people, details, rois = engine.process(raw, refine)
                hand_sources = {}
                if classic:
                    refined_people = []
                    for pid, arr, det in people:
                        arr, sources = hand_refiner.apply(pid, arr, details if refine else [], time.monotonic())
                        refined_people.append((pid, arr, det))
                        hand_sources[pid] = sources
                    people = refined_people
                elapsed = time.monotonic()-tick
                frames += 1
                nh = sum(d['kind'] == 'hand' for d in details)
                nf = sum(d['kind'] == 'face' for d in details)
                hand_frames += bool(nh)
                face_frames += bool(nf)
                both_frames += bool(nh and nf)
                status = f'{1/max(.001, elapsed):.1f} inference fps | hand refinement {refine} | rotation {rotation}'
                if classic:
                    applied = sum(value == 'hand_refined' for sources in hand_sources.values() for value in sources.values())
                    status += f' | Hands refined {applied}/{len(people)*2} (others coarse)'
                if classic:
                    canvas, observations = render_classic(rgb, people, mirror, numbers, status, hand_sources)
                else:
                    canvas, observations = render(rgb, people, details, rois, mirror, numbers, status)
                journal.record(engine.tracker.drain_events(), observations,
                               datetime.now().isoformat(timespec='milliseconds'), sequence)
                stats.update(sequence=sequence, sdk_timestamp=sdk_timestamp, processed=frames,
                             hand_frames=hand_frames, face_frames=face_frames, both_frames=both_frames,
                             hands=nh, faces=nf, person_ids=[p[0] for p in people],
                             total_ids=engine.tracker.total_ids, inference_ms=round(elapsed*1000, 1),
                             frame_path=str(path), rotation=rotation, roi_refine=refine,
                             layout='classic' if classic else 'detail_panels', hand_sources=hand_sources,
                             window_visible=bool(not args.headless and cv2.getWindowProperty(TITLE, cv2.WND_PROP_VISIBLE) > 0),
                             stale=False, updated_at=datetime.now().isoformat())
                keypoints = dict(sequence=sequence, sdk_timestamp=sdk_timestamp,
                                 coordinate_system='normalized IR image; model_z relative, NOT measured ToF depth',
                                 image_size=[640,480], rotation=rotation, mirror_display_only=mirror,
                                 people=[dict(id=pid, pose33=arr.tolist()) for pid, arr, _ in people],
                                 leg_refinement=engine.last_leg_refinement,
                                 hand_sources=hand_sources,
                                 hand_render_valid_indices={pid:[i for side,indices in
                                     (('left',(15,17,19,21)),('right',(16,18,20,22)))
                                     if sources.get(side)=='hand_refined' for i in indices]
                                     for pid,sources in hand_sources.items()},
                                 details=[] if classic else details)
                write_json(OUT/'latest_keypoints.json', keypoints)
                if classic and applied and 'aligned_hand' not in evidence_saved:
                    evidence = OUT/'hand_alignment_check'
                    evidence.mkdir(exist_ok=True)
                    cv2.imwrite(str(evidence/'live_refined_hand.png'),canvas)
                    cv2.imwrite(str(evidence/'live_refined_hand_raw16.png'),raw)
                    write_json(evidence/'live_refined_hand.json',keypoints)
                    evidence_saved.add('aligned_hand')
                if args.image or time.monotonic()-last_save >= 1:
                    cv2.imwrite(str(OUT/'latest_preview.png'), canvas)
                    write_json(OUT/'live_stats.json', stats)
                    last_save = time.monotonic()
                if args.image:
                    break
            elif time.monotonic()-last_change > 1:
                engine.tracker.update([], time.monotonic())
                journal.record(engine.tracker.drain_events(), [], datetime.now().isoformat(), last_sequence or 0)
                canvas = np.zeros((552 if classic else 792, 1280, 3), np.uint8)
                message = f'Waiting for fresh {source_name} frames'
                if child is not None and child.poll() is not None:
                    message = f'Camera capture exited (code {child.returncode}). Close other camera apps and restart.'
                    stats['error']=message
                label(canvas, message, (30, 150), scale=.56)
                label(canvas, 'Q / Esc: exit', (50, 200))
                stats.update(stale=True, hands=0, faces=0, person_ids=[],
                             window_visible=bool(not args.headless and cv2.getWindowProperty(TITLE,cv2.WND_PROP_VISIBLE)>0),
                             updated_at=datetime.now().isoformat())
                if time.monotonic()-last_save >= 1:
                    write_json(OUT/'live_stats.json', stats)
                    write_json(OUT/'latest_keypoints.json', dict(stale=True, people=[], details=[]))
                    cv2.imwrite(str(OUT/'latest_preview.png'), canvas)
                    last_save = time.monotonic()
            else:
                time.sleep(.005)
                continue
            if not args.headless:
                cv2.imshow(TITLE, canvas)
                if first_show is None:
                    first_show = time.monotonic()
                    if os.name == 'nt':
                        cv2.setWindowProperty(TITLE, cv2.WND_PROP_TOPMOST, 1)
                elif first_show and time.monotonic()-first_show > 2:
                    if os.name == 'nt':
                        cv2.setWindowProperty(TITLE, cv2.WND_PROP_TOPMOST, 0)
                    first_show = 0
                key = cv2.waitKey(1) & 255
                if key in (27, ord('q')) or cv2.getWindowProperty(TITLE, cv2.WND_PROP_VISIBLE) < 1:
                    break
                if key == ord('r'):
                    rotation = 180-rotation
                    engine.tracker.rotate180()
                if key == ord('m'):
                    mirror = not mirror
                if key == ord('n'):
                    numbers = not numbers
                if key == ord('d'):
                    refine = not refine
            if not active:
                time.sleep(.02)
    except Exception as exc:
        stats['error'] = str(exc)
        raise
    finally:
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
        stats.update(running=False, stopped_at=datetime.now().isoformat())
        write_json(OUT/'live_stats.json', stats)


if __name__ == '__main__':
    main()
