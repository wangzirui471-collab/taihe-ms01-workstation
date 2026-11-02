"""Anonymous, same-run tracking with bounded torso-appearance reentry memory.

An ID is a best-effort observation association, never a recognized identity.
No appearance data is persisted by this module.
"""
from dataclasses import dataclass
import csv
import math
import time


@dataclass(frozen=True)
class Detection:
    bbox: tuple
    center: tuple
    depth_m: float = None
    descriptor: tuple = ()

    def __post_init__(self):
        if (len(self.bbox) != 4 or len(self.center) != 2
                or not all(math.isfinite(x) for x in (*self.bbox, *self.center))
                or self.bbox[2] <= self.bbox[0] or self.bbox[3] <= self.bbox[1]):
            raise ValueError("Invalid person geometry")
        if self.depth_m is not None and (not math.isfinite(self.depth_m) or self.depth_m <= 0):
            raise ValueError("Invalid sensor depth")
        descriptor = tuple(float(value) for value in self.descriptor)
        if descriptor:
            norm = math.sqrt(sum(value*value for value in descriptor))
            if not math.isfinite(norm) or norm <= 1e-12:
                raise ValueError("Invalid torso descriptor")
            object.__setattr__(self, 'descriptor', tuple(value/norm for value in descriptor))


@dataclass
class Track:
    id: int
    detection: Detection
    last_seen: float
    velocity: tuple = (0.0, 0.0)
    appearance: tuple = ()
    sensor_depth: float = None
    depth_seen: float = 0.0
    missed_frames: int = 0

    def __post_init__(self):
        if self.detection.depth_m is not None:
            self.sensor_depth = self.detection.depth_m
            self.depth_seen = self.last_seen


def similarity(first, second):
    if not first or len(first) != len(second):
        return -1.0
    return sum(a*b for a, b in zip(first, second))


def overlap(a, b):
    area = max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - area
    return area / union if union > 0 else 0.0


class PersonTracker:
    def __init__(self, keep_seconds=2.0, memory_seconds=120.0, max_memory=64):
        if (not math.isfinite(keep_seconds) or keep_seconds < 0
                or (memory_seconds is not None and (not math.isfinite(memory_seconds) or memory_seconds < 0))
                or (max_memory is not None and max_memory < 0)):
            raise ValueError("Tracking retention must be finite and nonnegative")
        self.keep_seconds = keep_seconds
        self.memory_seconds = memory_seconds
        self.max_memory = None if max_memory is None else int(max_memory)
        self.memory = {}
        self.tracks = {}
        self.next_id = 1
        self.events = []

    @property
    def total_ids(self):
        return self.next_id - 1

    def drain_events(self):
        events, self.events = self.events, []
        return events

    def rotate180(self):
        for track in self.tracks.values():
            a, b, c, d = track.detection.bbox
            x, y = track.detection.center
            track.detection = Detection((1 - c, 1 - d, 1 - a, 1 - b), (1 - x, 1 - y),
                                        track.detection.depth_m, track.detection.descriptor)
            track.velocity = tuple(-v for v in track.velocity)

    def cost(self, track, detection, now):
        gap = max(0, now - track.last_seen)
        dt = min(gap, 0.75)
        dx, dy = (v * dt for v in track.velocity)
        x, y = track.detection.center
        distance = math.hypot(detection.center[0] - x - dx, detection.center[1] - y - dy)
        old_box = track.detection.bbox
        height = old_box[3] - old_box[1]
        reach = max(0.08, height * 0.45) * (1 + min(gap, 2) * 0.3)
        if distance > reach:
            actual_distance=math.hypot(detection.center[0]-x,detection.center[1]-y)
            if actual_distance<=reach and overlap(old_box,detection.bbox)>=.25:
                # A noisy previous center may create an implausible velocity.
                # Current overlapping measurements take priority in that case.
                distance=actual_distance;dx=dy=0.
            else:return None
        predicted_box = (old_box[0] + dx, old_box[1] + dy, old_box[2] + dx, old_box[3] + dy)
        ratio = abs(math.log((detection.bbox[3] - detection.bbox[1]) / height))
        cost = 0.65 * distance / reach + 0.3 * (1 - overlap(predicted_box, detection.bbox)) + 0.05 * min(ratio, 1)
        depth_gap = max(0., now-track.depth_seen)
        if track.sensor_depth is not None and detection.depth_m is not None and depth_gap <= 1.:
            depth_delta = abs(track.sensor_depth-detection.depth_m)
            depth_reach = .4 + 1.5*depth_gap
            if depth_delta > depth_reach:
                return None
            cost = .75*cost + .25*depth_delta/depth_reach
        if track.appearance and detection.descriptor:
            appearance = similarity(track.appearance, detection.descriptor)
            # Close IR views change the torso crop as inferred hips move or
            # the person turns. During continuous geometric tracking, texture
            # is a soft cue; a hard veto would create a new ID every few frames.
            if appearance < .45 and gap>.5:
                return None
            cost = .8*cost + .2*(1-appearance)
        return cost

    def _reentries(self, detections, ids):
        # Compare with both inactive and active templates. Identical clothes on
        # a second person are an ambiguity, even when one candidate is active.
        templates = {key: track.appearance for key, track in self.memory.items()}
        templates.update({key: track.appearance for key, track in self.tracks.items()})
        proposals = {}
        for index, detection in enumerate(detections):
            if ids[index] is not None or not detection.descriptor:
                continue
            ranked = sorted(((similarity(template, detection.descriptor), key)
                             for key, template in templates.items() if template), reverse=True)
            if not ranked:
                continue
            score, key = ranked[0]
            runner_up = ranked[1][0] if len(ranked) > 1 else -1.
            eligible=(key in self.memory or (key in self.tracks and key not in ids
                and self.tracks[key].missed_frames>0))
            if eligible and score >= .96 and score-runner_up >= .06:
                proposals[index] = (key, score)
        result = {}
        for index, (key, score) in proposals.items():
            # Two current observations competing for one remembered person
            # cannot both inherit the ID; avoid an arbitrary output-order win.
            rivals = [other_score for other, (other_key, other_score) in proposals.items()
                      if other != index and other_key == key]
            if not rivals or score-max(rivals) >= .06:
                result[index] = key
        return result

    def update(self, detections, now):
        if not math.isfinite(now):
            raise ValueError("Tracking requires a finite timestamp")
        if len(detections) > 8:
            raise ValueError("At most eight concurrent detections are supported")
        for track_id, track in list(self.tracks.items()):
            if now - track.last_seen > self.keep_seconds:
                self.events.append({"event": "exit", "id": track_id, "time": now})
                del self.tracks[track_id]
                if track.appearance:
                    self.memory[track_id] = track
        self.memory = {key: track for key, track in self.memory.items()
                       if self.memory_seconds is None or now-track.last_seen <= self.memory_seconds}
        while self.max_memory is not None and len(self.memory) > self.max_memory:
            oldest = min(self.memory, key=lambda key: (self.memory[key].last_seen, key))
            del self.memory[oldest]

        # Exact assignment across the small set of detections; output order is irrelevant.
        states = {0: (0.0, ())}
        for track in self.tracks.values():
            updated = dict(states)
            for mask, (score, pairs) in states.items():
                for index, detection in enumerate(detections):
                    if mask & (1 << index):
                        continue
                    cost = self.cost(track, detection, now)
                    if cost is None or cost >= 0.95:
                        continue
                    new_mask = mask | (1 << index)
                    candidate = (score + cost - 1, pairs + ((track.id, index),))
                    if new_mask not in updated or candidate[0] < updated[new_mask][0]:
                        updated[new_mask] = candidate
            states = updated
        _, pairs = min(states.values(), key=lambda item: item[0])
        ids = [None] * len(detections)
        for track_id, index in pairs:
            track = self.tracks[track_id]
            detection = detections[index]
            dt = now - track.last_seen
            if dt > 1e-6:
                velocity = tuple((new - old) / dt for new, old in zip(detection.center, track.detection.center))
                track.velocity = tuple(max(-2, min(2, v)) for v in velocity)
            track.detection, track.last_seen = detection, now
            track.missed_frames=0
            if detection.depth_m is not None:
                track.sensor_depth, track.depth_seen = detection.depth_m, now
            # Keep the last reliable template across partial-body frames.
            # Do not drift a person's stored appearance toward an unrelated
            # observation that happened to pass the geometry association.
            if detection.descriptor and (not track.appearance
                    or similarity(track.appearance, detection.descriptor) >= .9):
                track.appearance = detection.descriptor
            ids[index] = track_id
        for index, track_id in self._reentries(detections, ids).items():
            old = self.memory.pop(track_id) if track_id in self.memory else self.tracks.pop(track_id)
            self.tracks[track_id] = Track(track_id, detections[index], now,
                                          appearance=old.appearance)
            ids[index] = track_id
            self.events.append({"event": "reenter", "id": track_id, "time": now})
        for index in sorted(range(len(detections)), key=lambda i: detections[i].center[0]):
            if ids[index] is None:
                track_id = self.next_id
                self.next_id += 1
                self.tracks[track_id] = Track(track_id, detections[index], now,
                                              appearance=detections[index].descriptor)
                ids[index] = track_id
                self.events.append({"event": "enter", "id": track_id, "time": now})
        for track_id,track in self.tracks.items():
            if track_id not in ids:track.missed_frames+=1
        return ids


class PersonJournal:
    def __init__(self, path):
        self.file = path.open("w", encoding="utf-8-sig", newline="")
        self.writer = csv.writer(self.file)
        self.writer.writerow(("time", "frame", "id", "event", "visible_points", "x1", "y1", "x2", "y2"))
        self.file.flush()
        self.last_flush = time.monotonic()

    def record(self, events, observations, timestamp, frame_sequence):
        for event in events:
            self.writer.writerow((timestamp, frame_sequence, event["id"], event["event"], "", "", "", "", ""))
        for person in observations:
            self.writer.writerow((timestamp, frame_sequence, person["id"], "seen", person["visible"],
                                  *(round(x, 5) for x in person["bbox"])))
        if events or time.monotonic() - self.last_flush >= 1:
            self.file.flush()
            self.last_flush = time.monotonic()

    def close(self):
        self.file.close()
