"""Hands taken straight from the 71-point whole-body model.

The station normally runs a second network for hands. When the whole-body model is
the 71-point one it already predicts both hands in the same forward pass, so this
adapter exposes those points through the same interface the hand backends use and
skips the extra inference entirely.

It is a separate selectable backend rather than automatic behaviour: if a user
picked RTMPose on purpose, silently switching the source would make the hand
quality change without them asking.
"""
import time

import numpy as np

from hand_assoc import HandIds, associate


class BodyHands:
    def __init__(self, owner=None, threshold=0.30):
        self.owner = owner
        self.threshold = float(threshold)
        self.ids = HandIds()
        self.next_id = 1
        self.metrics = dict(hand_mode='body71', hand_ms=0.0, detected_hand_boxes=0)

    def clear(self):
        self.metrics = dict(hand_mode='body71', hand_ms=0.0, detected_hand_boxes=0)
        self.ids.clear()

    def process(self, rgb, people, now, refresh=True):
        started = time.perf_counter()
        body = getattr(self.owner, 'yolo_body', None) if self.owner is not None else None
        details = []
        h, w = rgb.shape[:2]
        for hands in (getattr(body, 'last_hands', None) or []):
            for hand in hands:
                pts = hand['points']
                if pts is None or len(pts) < 21:
                    continue
                scores = pts[:, 2]
                valid = [int(i) for i in range(21) if scores[i] >= self.threshold
                         and 0 <= pts[i, 0] <= 1 and 0 <= pts[i, 1] <= 1]
                if len(valid) < 8:
                    continue
                # A hand the model placed nowhere near a body is the "person and
                # hand are separate" symptom; drop it when people are on screen.
                pid, part = associate(pts, people, w, h)
                if pid is None:
                    if people:
                        continue
                    part = 'unassigned'
                xs, ys = pts[valid, 0], pts[valid, 1]
                details.append(dict(
                    kind='hand', hand_id=self.ids.get(pid, part), person_id=pid,
                    part=part,
                    points=np.column_stack([pts[:, :2], np.zeros(21)]).tolist(),
                    point_scores=scores.tolist(), point_score_threshold=self.threshold,
                    valid_indices=valid, z_available=False,
                    model='YOLO11s-pose whole71', source='body71_hands',
                    detection_source='body_model', state='observed', age_ms=0.0,
                    point_schema='hand21',
                    roi=[int(xs.min() * rgb.shape[1]), int(ys.min() * rgb.shape[0]),
                         int(xs.max() * rgb.shape[1]), int(ys.max() * rgb.shape[0])]))
                self.next_id += 1
        self.metrics = dict(hand_mode='body71', hand_ms=round((time.perf_counter() - started) * 1000, 1),
                            detected_hand_boxes=len(details))
        return details
