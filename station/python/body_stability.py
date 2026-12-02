"""Bounded causal lower-body outlier rejection for current pose observations.

Only x/y of visible knees/feet are filtered. There is no anatomical ordering,
separation target, pose prediction or missing-point fill. An abrupt move after
two stable samples can be held once; a compatible next observation confirms
it. Call reset() whenever the input image rotates or its geometry changes.
"""
from collections import deque

import numpy as np


LOWER_BODY = tuple(range(25, 33))


class BodyStability:
    """Filter ``(person_id, pose33, metadata)`` tuples without mutating input.

    ``update(people, monotonic_seconds)`` returns the same tuple schema plus an
    audit dictionary keyed by person ID. The audit always contains raw_pose33,
    changed_indices and per-joint state/raw/output. z and visibility stay raw.

    History covers at most .45 s; a pending hold cannot restart or exceed
    .30 s. Confirmation costs at most one following observation (about 200 ms
    at 5 Hz). Gradual and coherent body motion pass immediately. Below about
    4.5 Hz there may be too few fresh samples for rejection, so raw observations
    pass through. The caller must not render an old result on missing frames.
    """

    def __init__(self, history_seconds=.45, max_hold_seconds=.30, min_confidence=.3):
        self.history_seconds = min(.45, max(0., float(history_seconds)))
        self.max_hold_seconds = min(.30, max(0., float(max_hold_seconds)))
        self.min_confidence = float(min_confidence)
        self._people = {}
        self._torsos = {}
        self._last_time = None

    def reset(self):
        """Discard history on rotation, image geometry changes or source resets."""
        self._people.clear()
        self._torsos.clear()
        self._last_time = None

    def _observed(self, point):
        return (np.isfinite(point).all() and point[3] >= self.min_confidence
                and np.all(point[:2] >= 0) and np.all(point[:2] <= 1))

    def _jump_limit(self, pose):
        # Scale by torso height so a few pixels at distance are not ignored.
        if all(self._observed(pose[i]) for i in (11, 12, 23, 24)):
            shoulder = (pose[11, :2] + pose[12, :2]) / 2
            hip = (pose[23, :2] + pose[24, :2]) / 2
            return float(np.clip(np.linalg.norm(hip - shoulder) * .12, .008, .04))
        return .02

    def _torso_shift(self, pid, pose, now, limit):
        previous = self._torsos.pop(pid, None)
        if not all(self._observed(pose[i]) for i in (11, 12, 23, 24)):
            return None
        anchors = pose[[11, 12, 23, 24], :2].copy()
        self._torsos[pid] = (now, anchors)
        if previous is None or now - previous[0] > self.max_hold_seconds:
            return None
        movements = anchors - previous[1]
        shift = np.median(movements, axis=0)
        if (np.linalg.norm(shift) > limit * .5
                and np.max(np.linalg.norm(movements - shift, axis=1)) <= limit * .5):
            return shift
        return None

    def _point(self, joint, point, now, limit, torso_shift):
        history = joint['accepted']
        while history and now - history[0][0] > self.history_seconds:
            history.popleft()
        xy = point[:2].copy()
        pending = joint.get('pending')
        state = 'observed'
        output = xy
        coherent = (history and torso_shift is not None
                    and np.linalg.norm(xy - history[-1][1] - torso_shift) <= limit * .5)
        if coherent:
            state = 'body_motion'
            joint['pending'] = None
        elif len(history) < 2:
            state = 'warmup'
            joint['pending'] = None
        elif pending is not None:
            anchor = history[-1][1]
            movement = xy - anchor
            proposal = pending['xy'] - anchor
            close_to_anchor = np.linalg.norm(movement) <= limit
            compatible = np.linalg.norm(xy - pending['xy']) <= limit
            # Continued travel in the same direction also confirms fast motion.
            denominator = np.linalg.norm(movement) * np.linalg.norm(proposal)
            continuing = (denominator > 0
                          and np.dot(movement, proposal) / denominator >= .8
                          and np.linalg.norm(movement) >= np.linalg.norm(proposal))
            expired = now - pending['since'] >= self.max_hold_seconds
            joint['pending'] = None
            if not close_to_anchor and (compatible or continuing or expired):
                state = 'confirmed_motion' if not expired else 'hold_expired'
            elif not close_to_anchor:
                # An ambiguous next observation is released too: never keep
                # restarting a deadline and freezing a moving joint.
                state = 'released_motion'
        else:
            previous = history[-1][1]
            stable = np.linalg.norm(previous - history[-2][1]) <= limit * .5
            recent = now - history[-1][0] <= self.max_hold_seconds
            if (stable and recent and self.max_hold_seconds > 0
                    and np.linalg.norm(xy - previous) > limit):
                output = np.median([history[-2][1], previous, xy], axis=0)
                joint['pending'] = {'xy': xy, 'since': now}
                state = 'held_outlier'
        # Held output is not fresh evidence. A subsequent matching raw sample
        # must confirm it rather than recursively filtering filtered coordinates.
        if state != 'held_outlier':
            history.append((now, xy))
        return output, state

    def update(self, people, now):
        now = float(now)
        if not np.isfinite(now):
            raise ValueError('BodyStability requires a finite monotonic time')
        if self._last_time is not None and now <= self._last_time:
            self.reset()
        self._last_time = now
        active = {person[0] for person in people}
        self._people = {pid: joints for pid, joints in self._people.items() if pid in active}
        self._torsos = {pid: torso for pid, torso in self._torsos.items() if pid in active}
        result, audit = [], {}
        for pid, pose, metadata in people:
            out = pose.copy()
            joints = self._people.setdefault(pid, {})
            changed, points = [], {}
            limit = self._jump_limit(pose)
            torso_shift = self._torso_shift(pid, pose, now, limit)
            for index in LOWER_BODY:
                point = pose[index]
                if not self._observed(point):
                    joints.pop(index, None)
                    state = 'unobserved'
                else:
                    joint = joints.setdefault(index, {'accepted': deque(maxlen=2)})
                    out[index, :2], state = self._point(joint, point, now, limit, torso_shift)
                    if not np.array_equal(out[index, :2], point[:2]):
                        changed.append(index)
                points[index] = {'state': state, 'raw_xy': point[:2].tolist(),
                                 'output_xy': out[index, :2].tolist()}
            audit[pid] = {'corrected': bool(changed),
                          'source': 'lower_body_temporal' if changed else 'pose',
                          'changed_indices': changed, 'raw_pose33': pose.tolist(),
                          'points': points}
            result.append((pid, out, metadata))
        return result, audit
