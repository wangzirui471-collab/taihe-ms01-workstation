"""MS01 live pose viewer, hardened for the precision limits measured on this sensor.

Changes vs ms01_live_preview.py:
  * face: 11 points are drawn as a head ellipse by default (--face-mode points keeps the old output)
  * hand: only the wrist is drawn by default (--hand-mode points keeps the old output)
  * soft visibility band 0.3-0.5 drawn as thin dashed edges so the skeleton stops breaking
  * EMA smoothing per tracked id to cut point jitter
  * lower detection threshold + num_poses default 1, measured pose hit rate was only 21.8%

Run in WSL:
  cd /mnt/c/Users/Administrator/Documents/Codex/2026-10-22/https-github-com-ultralytics-ultralytics-https/work
  ./pose-probe-env/bin/python ms01_live_v2.py
"""
import argparse
from collections import deque
from datetime import datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import threading
import time
import traceback

ROOT = Path(__file__).resolve().parent
os.environ.setdefault("MPLCONFIGDIR", str(ROOT / "mpl-cache"))
import cv2
import mediapipe as mp
from mediapipe.tasks import python
from mediapipe.tasks.python import vision
import numpy as np
from live_frames import decode_frame
from person_tracker import Detection, PersonTracker, PersonJournal

TITLE = "MS01 Live Pose v2 | IR + 33 Landmarks (face=ellipse, hand=wrist)"
SHANGHAI = timezone(timedelta(hours=8))
PERSON_COLORS = [(255, 190, 70), (90, 230, 110), (80, 150, 255),
                 (220, 100, 230), (40, 220, 230), (255, 120, 160)]
FACE_POINTS = set(range(11))
HAND_POINTS = set(range(15, 23))

STRONG_VIS, SOFT_VIS = 0.5, 0.3


def _edges():
    return [(c.start, c.end) for c in vision.PoseLandmarksConnections.POSE_LANDMARKS]


ALL_EDGES = _edges()


def filter_edges(face_mode, hand_mode):
    """Drop the internal face/hand links that the degraded draw modes do not show."""
    out = []
    for a, b in ALL_EDGES:
        if a in FACE_POINTS or b in FACE_POINTS:
            if face_mode == "points":
                out.append((a, b))
            continue
        if a in HAND_POINTS or b in HAND_POINTS:
            if hand_mode == "points" or {a, b} in ({13, 15}, {14, 16}):
                out.append((a, b))
            continue
        out.append((a, b))
    return out


def to_array(landmarks):
    return np.array([[p.x, p.y, p.z, float(p.visibility or 0.0)] for p in landmarks], dtype=np.float64)


class PoseSmoother:
    """Per-id EMA on landmark coordinates. alpha=1 disables smoothing."""

    def __init__(self, alpha=0.55):
        self.alpha = float(np.clip(alpha, 0.05, 1.0))
        self.state = {}

    def apply(self, person_id, arr):
        prev = self.state.get(person_id)
        if prev is None or prev.shape != arr.shape:
            out = arr.copy()
        else:
            a = self.alpha
            out = prev * (1.0 - a) + arr * a
        self.state[person_id] = out
        return out

    def prune(self, alive):
        for key in [k for k in self.state if k not in alive]:
            del self.state[key]


def pose_geometry(arr):
    vis = arr[:, 3]
    inside = (arr[:, 0] >= 0) & (arr[:, 0] <= 1) & (arr[:, 1] >= 0) & (arr[:, 1] <= 1)
    valid = inside & (vis >= STRONG_VIS)
    anchors = [i for i in (11, 12, 23, 24) if valid[i]]
    if valid.sum() < 6 or len(anchors) < 2:
        return None
    xs, ys = arr[valid, 0], arr[valid, 1]
    bbox = (max(0, xs.min() - 0.025), max(0, ys.min() - 0.025),
            min(1, xs.max() + 0.025), min(1, ys.max() + 0.025))
    center = (float(arr[anchors, 0].mean()), float(arr[anchors, 1].mean()))
    return Detection(bbox, center)


def _px(arr, i, w, h, mirror):
    x = (1.0 - arr[i, 0] if mirror else arr[i, 0]) * (w - 1)
    return int(x), int(arr[i, 1] * (h - 1))


def _dashed(canvas, p, q, color, thickness=1, dash=6):
    (x1, y1), (x2, y2) = p, q
    dist = math.hypot(x2 - x1, y2 - y1)
    if dist < 1:
        return
    steps = max(1, int(dist // dash))
    for s in range(0, steps, 2):
        t0, t1 = s / steps, min(1.0, (s + 1) / steps)
        cv2.line(canvas, (int(x1 + (x2 - x1) * t0), int(y1 + (y2 - y1) * t0)),
                 (int(x1 + (x2 - x1) * t1), int(y1 + (y2 - y1) * t1)), color, thickness, cv2.LINE_AA)


def draw_face_ellipse(canvas, arr, w, h, mirror, color, numbers):
    """Head outline from ear points, falling back to nose + shoulder width."""
    def ok(i):
        return arr[i, 3] >= SOFT_VIS and 0 <= arr[i, 0] <= 1 and 0 <= arr[i, 1] <= 1

    if ok(7) and ok(8):
        p7, p8 = _px(arr, 7, w, h, mirror), _px(arr, 8, w, h, mirror)
        cx, cy = (p7[0] + p8[0]) / 2, (p7[1] + p8[1]) / 2
        rx = max(8.0, math.hypot(p7[0] - p8[0], p7[1] - p8[1]) * 0.62)
        angle = math.degrees(math.atan2(p8[1] - p7[1], p8[0] - p7[0]))
    elif ok(0) and ok(11) and ok(12):
        p11, p12 = _px(arr, 11, w, h, mirror), _px(arr, 12, w, h, mirror)
        cx, cy = _px(arr, 0, w, h, mirror)
        rx = max(8.0, math.hypot(p11[0] - p12[0], p11[1] - p12[1]) * 0.30)
        angle = 0.0
        cy -= rx * 0.45
    else:
        return False
    cv2.ellipse(canvas, (int(cx), int(cy)), (int(rx), int(rx * 1.22)), angle, 0, 360, color, 1, cv2.LINE_AA)
    cv2.circle(canvas, (int(cx), int(cy)), 2, color, -1, cv2.LINE_AA)
    if numbers:
        cv2.putText(canvas, "head", (int(cx) + 6, int(cy) - 6), cv2.FONT_HERSHEY_SIMPLEX,
                    0.34, (235, 235, 235), 1, cv2.LINE_AA)
    return True


def draw_views(rgb, people, mirror=False, numbers=False, face_mode="ellipse", hand_mode="wrist", edges_override=None):
    h, w = rgb.shape[:2]
    ir = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    if mirror:
        ir = cv2.flip(ir, 1)
    skeleton = np.full_like(ir, (28, 20, 16))
    edges = filter_edges(face_mode, hand_mode) if edges_override is None else edges_override
    hide = set()
    if face_mode != "points":
        hide |= FACE_POINTS
    if hand_mode != "points":
        hide |= (HAND_POINTS - {15, 16})
    observations = []
    for person_id, arr, detection in people:
        vis = arr[:, 3]
        inside = (arr[:, 0] >= 0) & (arr[:, 0] <= 1) & (arr[:, 1] >= 0) & (arr[:, 1] <= 1)
        strong = inside & (vis >= STRONG_VIS)
        soft = inside & (vis >= SOFT_VIS) & (vis < STRONG_VIS)
        color = PERSON_COLORS[(person_id - 1) % len(PERSON_COLORS)]
        observations.append({"id": person_id, "visible": int(strong.sum()),
                             "soft": int(soft.sum()), "bbox": detection.bbox})
        for canvas in (ir, skeleton):
            for a, b in edges:
                if not (inside[a] and inside[b]):
                    continue
                pa, pb = _px(arr, a, w, h, mirror), _px(arr, b, w, h, mirror)
                if strong[a] and strong[b]:
                    cv2.line(canvas, pa, pb, color, 2, cv2.LINE_AA)
                elif (strong[a] or soft[a]) and (strong[b] or soft[b]):
                    _dashed(canvas, pa, pb, color, 1, 5)
            for i in range(len(arr)):
                if i in hide or not (strong[i] or soft[i]):
                    continue
                p = _px(arr, i, w, h, mirror)
                if i in (15, 16) and hand_mode == "wrist":
                    cv2.circle(canvas, p, 6, color, 2, cv2.LINE_AA)
                    cv2.circle(canvas, p, 2, color, -1, cv2.LINE_AA)
                elif strong[i]:
                    cv2.circle(canvas, p, 3, color, -1, cv2.LINE_AA)
                else:
                    cv2.circle(canvas, p, 3, color, 1, cv2.LINE_AA)
                if numbers:
                    cv2.putText(canvas, str(i), (p[0] + 4, p[1] - 4),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.32, (255, 255, 255), 1, cv2.LINE_AA)
            if face_mode == "ellipse":
                draw_face_ellipse(canvas, arr, w, h, mirror, color, numbers)
        total = int(strong.sum())
        x1, y1, x2, y2 = detection.bbox
        if mirror:
            x1, x2 = 1 - x2, 1 - x1
        label = f"ID {person_id} | {total}/33"
        if soft.sum():
            label += f" +{int(soft.sum())}"
        lx, ly = max(3, min(w - 165, int(x1 * w))), max(22, int(y1 * h))
        for canvas in (ir, skeleton):
            cv2.rectangle(canvas, (lx - 2, ly - 20), (lx + 160, ly + 3), (20, 24, 30), -1)
            cv2.putText(canvas, label, (lx + 2, ly - 3), cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 1, cv2.LINE_AA)
    return ir, skeleton, observations


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--headless", action="store_true")
    parser.add_argument("--seconds", type=float, default=0)
    parser.add_argument("--usb-busid", default="")
    parser.add_argument("--max-people", type=int, choices=range(1, 9), default=1)
    parser.add_argument("--model", default="pose_landmarker_full.task")
    parser.add_argument("--detect-confidence", type=float, default=0.3)
    parser.add_argument("--smooth", type=float, default=0.55, help="EMA alpha, 1.0 disables")
    parser.add_argument("--face-mode", choices=["ellipse", "points", "off"], default="ellipse")
    parser.add_argument("--hand-mode", choices=["wrist", "points", "off"], default="wrist")
    args = parser.parse_args()

    output = ROOT.parent / "outputs/live_preview"
    output.mkdir(parents=True, exist_ok=True)
    records_dir = output / "person_records"
    records_dir.mkdir(exist_ok=True)
    records_path = records_dir / (datetime.now(SHANGHAI).strftime("people_%Y%m%d_%H%M%S_") + str(os.getpid()) + ".csv")
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    lock = threading.Lock()
    shared = {"result": None, "error": "", "mirror": False, "numbers": False, "rotation": 0,
              "face_mode": args.face_mode, "hand_mode": args.hand_mode}
    times = deque(maxlen=90)
    log = (ROOT / "ms01_live_capture.log").open("w")
    scratch = tempfile.TemporaryDirectory(prefix="ms01-live-")
    frame_path = Path(scratch.name) / "latest.bin"
    child = subprocess.Popen([str(ROOT / "ms01_live_capture"), str(ROOT / "ms01_probe_config"), str(frame_path)],
                             stdout=log, stderr=subprocess.STDOUT)
    started = time.monotonic()
    counters = {"processed": 0, "with_pose": 0, "visible": 0, "capture_fps": 0.0,
                "inference_fps": 0.0, "inference_ms": 0.0, "pipeline_ms": 0.0, "sequence": 0,
                "people_count": 0, "person_ids": [], "total_ids": 0, "people": [],
                "records_file": str(records_path), "rotation_degrees": 0,
                "face_mode": args.face_mode, "hand_mode": args.hand_mode, "smoothing": args.smooth}

    def infer():
        tracker = PersonTracker(keep_seconds=2.0)
        smoother = PoseSmoother(args.smooth)
        journal = PersonJournal(records_path)
        try:
            options = vision.PoseLandmarkerOptions(
                base_options=python.BaseOptions(model_asset_path=str(ROOT / args.model),
                                                delegate=python.BaseOptions.Delegate.CPU),
                running_mode=vision.RunningMode.VIDEO, num_poses=args.max_people,
                min_pose_detection_confidence=args.detect_confidence,
                min_pose_presence_confidence=args.detect_confidence,
                min_tracking_confidence=args.detect_confidence)
            clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
            previous_sequence = 0
            first_sequence = first_ns = None
            previous_ms = -1
            previous_rotation = 0
            with vision.PoseLandmarker.create_from_options(options) as model:
                while not stop.is_set():
                    if child.poll() is not None:
                        raise RuntimeError(f"Camera process exited ({child.returncode}); see ms01_live_capture.log")
                    try:
                        blob = frame_path.read_bytes()
                    except FileNotFoundError:
                        if time.monotonic() - started > 25:
                            raise RuntimeError("No camera frames. Close THView and verify the WSL USB connection.")
                        stop.wait(0.01)
                        continue
                    frame = decode_frame(blob)
                    if frame.sequence == previous_sequence:
                        stop.wait(0.004)
                        continue
                    previous_sequence = frame.sequence
                    if first_sequence is None:
                        first_sequence, first_ns = frame.sequence, frame.captured_ns
                    with lock:
                        rotation = shared["rotation"]
                        face_mode, hand_mode = shared["face_mode"], shared["hand_mode"]
                    if rotation != previous_rotation:
                        tracker.rotate180()
                        previous_rotation = rotation
                    raw = (np.rot90(frame.ir, 2) if rotation == 180 else frame.ir).astype(np.float32)
                    low, high = np.percentile(raw, (1, 99))
                    gray = np.clip((raw - low) * 255 / max(high - low, 1), 0, 255).astype(np.uint8)
                    gray = clahe.apply(gray)
                    rgb = np.ascontiguousarray(np.repeat(gray[:, :, None], 3, axis=2))
                    stamp_ms = max(previous_ms + 1, frame.captured_ns // 1_000_000)
                    previous_ms = stamp_ms
                    before = time.monotonic()
                    result = model.detect_for_video(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb), stamp_ms)
                    after = time.monotonic()
                    arrays, geometries = [], []
                    for landmarks in result.pose_landmarks:
                        geometry = pose_geometry(to_array(landmarks))
                        if geometry is not None:
                            arrays.append(to_array(landmarks))
                            geometries.append(geometry)
                    ids = tracker.update(geometries, frame.captured_ns / 1e9)
                    smoother.prune(set(tracker.tracks))
                    people = [(pid, smoother.apply(pid, arr), geo)
                              for pid, arr, geo in zip(ids, arrays, geometries)]
                    times.append(after)
                    with lock:
                        mirror, numbers_flag = shared["mirror"], shared["numbers"]
                    ir, skeleton, observations = draw_views(
                        rgb, people, mirror, numbers_flag,
                        "off" if face_mode == "off" else face_mode,
                        "off" if hand_mode == "off" else hand_mode)
                    journal.record(tracker.drain_events(), observations,
                                   datetime.now(SHANGHAI).isoformat(timespec="milliseconds"), frame.sequence)
                    age = (time.monotonic_ns() - frame.captured_ns) / 1e6
                    counters["processed"] += 1
                    counters["with_pose"] += int(bool(people))
                    counters["visible"] = sum(p["visible"] for p in observations)
                    counters["people_count"] = len(people)
                    counters["person_ids"] = sorted(ids)
                    counters["people"] = observations
                    counters["total_ids"] = tracker.total_ids
                    counters["sequence"] = frame.sequence
                    counters["rotation_degrees"] = rotation
                    counters["inference_ms"] = (after - before) * 1000
                    counters["pipeline_ms"] = age
                    if frame.captured_ns > first_ns:
                        counters["capture_fps"] = (frame.sequence - first_sequence) * 1e9 / (frame.captured_ns - first_ns)
                    if len(times) > 1:
                        counters["inference_fps"] = (len(times) - 1) / (times[-1] - times[0])
                    with lock:
                        shared["result"] = (ir, skeleton, bool(people), frame.captured_ns, dict(counters))
        except Exception as error:
            traceback.print_exc()
            with lock:
                shared["error"] = str(error)
        finally:
            journal.record([{"event": "session_end", "id": track_id} for track_id in tracker.tracks],
                           [], datetime.now(SHANGHAI).isoformat(timespec="milliseconds"), counters["sequence"])
            journal.close()

    worker = threading.Thread(target=infer, name="pose-inference", daemon=True)
    window_open = False
    try:
        if not args.headless:
            cv2.namedWindow(TITLE, cv2.WINDOW_NORMAL | cv2.WINDOW_KEEPRATIO)
            cv2.resizeWindow(TITLE, 1280, 620)
            window_open = True
        worker.start()
        last_saved = 0.0
        while not stop.is_set():
            now = time.monotonic()
            with lock:
                result = shared["result"]
                error = shared["error"]
                face_mode, hand_mode = shared["face_mode"], shared["hand_mode"]
            canvas = np.full((620, 1280, 3), (28, 20, 16), dtype=np.uint8)
            status = "Starting MS01 IR stream and Google model..."
            stats = dict(counters)
            fresh = result is not None and (time.monotonic_ns() - result[3]) < 2_000_000_000
            if fresh:
                ir, skeleton, detected, _, stats = result
                canvas[70:550, :640] = cv2.resize(ir, (640, 480))
                canvas[70:550, 640:] = cv2.resize(skeleton, (640, 480))
                status = (f"PEOPLE {stats['people_count']} | IDs {','.join(map(str, stats['person_ids']))} | TOTAL {stats['total_ids']}"
                          if detected else f"NO PERSON DETECTED | TOTAL {stats['total_ids']}")
            elif result is not None:
                status = "NO NEW CAMERA FRAMES - waiting for stream"
            if error:
                status = "ERROR: " + error[:120]
            cv2.putText(canvas, "MS01 IR + LIVE POSE", (18, 27), cv2.FONT_HERSHEY_SIMPLEX, 0.66, (255, 255, 255), 1, cv2.LINE_AA)
            cv2.putText(canvas, "GOOGLE 33-POINT SKELETON", (660, 27), cv2.FONT_HERSHEY_SIMPLEX, 0.66, (255, 255, 255), 1, cv2.LINE_AA)
            hud = (f"Capture {stats['capture_fps']:.1f} fps | Pose {stats['inference_fps']:.1f} fps | "
                   f"Infer {stats['inference_ms']:.0f} ms | Pipeline {stats['pipeline_ms']:.0f} ms")
            cv2.putText(canvas, hud, (18, 55), cv2.FONT_HERSHEY_SIMPLEX, 0.49, (190, 205, 220), 1, cv2.LINE_AA)
            modes = f"face:{face_mode}  hand:{hand_mode}  smooth:{args.smooth:.2f}  conf:{args.detect_confidence:.2f}"
            cv2.putText(canvas, modes, (660, 55), cv2.FONT_HERSHEY_SIMPLEX, 0.44, (150, 200, 240), 1, cv2.LINE_AA)
            cv2.putText(canvas, status, (18, 600), cv2.FONT_HERSHEY_SIMPLEX, 0.47,
                        (90, 220, 140) if fresh else (70, 160, 255), 1, cv2.LINE_AA)
            cv2.putText(canvas, "N: numbers  M: mirror  R: rotate  F: face mode  H: hand mode  Q/Esc: close",
                        (620, 600), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (190, 205, 220), 1, cv2.LINE_AA)
            if not args.headless:
                cv2.imshow(TITLE, canvas)
                key = cv2.waitKey(10) & 255
                if key in (27, ord("q")):
                    break
                try:
                    if cv2.getWindowProperty(TITLE, cv2.WND_PROP_VISIBLE) < 1:
                        break
                except cv2.error:
                    break
                if key in (ord("m"), ord("n")):
                    with lock:
                        shared["mirror" if key == ord("m") else "numbers"] ^= True
                if key == ord("r"):
                    with lock:
                        shared["rotation"] = 180 - shared["rotation"]
                if key == ord("f"):
                    order = ["ellipse", "points", "off"]
                    with lock:
                        shared["face_mode"] = order[(order.index(shared["face_mode"]) + 1) % 3]
                if key == ord("h"):
                    order = ["wrist", "points", "off"]
                    with lock:
                        shared["hand_mode"] = order[(order.index(shared["hand_mode"]) + 1) % 3]
            else:
                stop.wait(0.02)
            if now - last_saved >= 2 and fresh:
                cv2.imwrite(str(output / "last_preview.png"), canvas)
                stats.update(window_visible=window_open, error=error, fresh=fresh,
                             process_id=os.getpid(), elapsed_seconds=now - started,
                             mode="live_camera", point_count=33, version="v2")
                temporary = output / "live_stats.json.next"
                temporary.write_text(json.dumps(stats, indent=2, ensure_ascii=False), encoding="utf-8")
                temporary.replace(output / "live_stats.json")
                last_saved = now
                print(json.dumps(stats, ensure_ascii=False), flush=True)
            if args.seconds > 0 and now - started >= args.seconds:
                break
            if args.headless and error:
                raise RuntimeError(error)
        return 0
    finally:
        stop.set()
        if child.poll() is None:
            child.send_signal(signal.SIGINT)
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=2)
        worker.join(timeout=5)
        if window_open:
            cv2.destroyAllWindows()
        log.close()
        scratch.cleanup()
        usbipd = Path("/mnt/c/Program Files/usbipd-win/usbipd.exe")
        if args.usb_busid and usbipd.is_file():
            subprocess.run([str(usbipd), "detach", "--busid", args.usb_busid], check=False)


if __name__ == "__main__":
    raise SystemExit(main())
