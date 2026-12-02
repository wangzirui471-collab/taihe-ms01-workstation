"""Independent full-hand output; never modifies the body's 33 landmarks."""
import copy
import numpy as np
from ir_quality import clipped_joint_indices

HAND21_EDGES = tuple(edge for base in (1, 5, 9, 13, 17)
                     for edge in ((0, base), (base, base+1), (base+1, base+2), (base+2, base+3)))


class Hand21Filter:
    def __init__(self, ttl=.45, required_hits=2, confirmation_ttl=2.0):
        self.ttl = ttl
        # Retain evidence of genuine observations across a round-robin cycle.
        # This is not a display/cache TTL: missing hands are still never emitted.
        self.confirmation_ttl=max(ttl,float(confirmation_ttl))
        self.required_hits = required_hits
        self.entries = {}

    def clear(self):
        self.entries.clear()

    @staticmethod
    def smooth(previous, current):
        # Filter wrist translation separately from articulation. Large movements
        # pass through, so a stationary-hand filter cannot lock a bending finger.
        def blend(old, new):
            distance = np.linalg.norm((new-old)*[640, 480], axis=-1)
            alpha = np.where(distance < 4, .25, np.where(distance < 12, .7, 1.))
            return old + np.asarray(alpha)[..., None]*(new-old)
        wrist = blend(previous[0, :2], current[0, :2])
        offsets = blend(previous[:, :2]-previous[0, :2], current[:, :2]-current[0, :2])
        out = current.copy()
        out[:, :2] = wrist + offsets
        return out

    def update(self, people, details, now, raw=None):
        alive = {pid for pid, _, _ in people}
        # 'free' hands have no owner at all (only a hand is in view); they are
        # still current observations and keep their short confirmation memory.
        self.entries = {k: v for k, v in self.entries.items()
                        if (k[0] in ('hand','free') or k[0] in alive)
                        and now-v['fresh_at'] <= self.confirmation_ttl}
        output, used = [], set()
        for detail in details:
            independent=detail.get('hand_id') is not None
            unowned=(not independent and detail.get('person_id') is None
                     and detail.get('part')=='unassigned')
            key = ('hand',detail['hand_id']) if independent else (
                ('free','unassigned') if unowned else (detail.get('person_id'),detail.get('part')))
            if (detail.get('kind') != 'hand' or key in used or
                    (not independent and not unowned
                     and (key[0] not in alive or key[1] not in ('left','right')))):
                continue
            try:
                points = np.asarray(detail['points'], dtype=float)
            except (KeyError, TypeError, ValueError):
                continue
            if points.shape != (21, 3) or not np.isfinite(points).all():
                continue
            used.add(key)
            tracked = detail.get('tracking') == 'hand_tracked'
            old = self.entries.get(key)
            try:
                age = float(detail.get('age_ms', float('inf'))) if tracked else 0.
            except (TypeError, ValueError):
                continue
            if tracked:
                tracking_limit=self.ttl*1000
                if detail.get('source')=='IR_optical_flow':
                    tracking_limit=min(900.,max(tracking_limit,float(detail.get('tracking_ttl_ms',tracking_limit))))
                if not old or old['hits'] < self.required_hits or not 0 <= age <= tracking_limit:
                    continue
                # Cache motion is relative to the last raw hand, not the last
                # displayed frame: no cumulative drift or repeated smoothing.
                if detail.get('source')=='IR_optical_flow':
                    rendered=points.copy()
                else:
                    rendered = old['filtered'].copy()
                    rendered[:, :2] += points[0, :2]-old['raw'][0, :2]
            else:
                rendered = self.smooth(old['filtered'], points) if old else points.copy()
                old = dict(raw=points.copy(), filtered=rendered.copy(),
                           hits=(old['hits']+1 if old else 1), fresh_at=now)
                self.entries[key] = old
                if old['hits'] < self.required_hits:
                    continue
            hand = copy.deepcopy(detail)
            hand.update(points=rendered.tolist(), state='tracked' if tracked else 'observed',
                        age_ms=round(age, 1), point_schema='hand21',
                        model=detail.get('model','MediaPipe HandLandmarker'),
                        confirmation='single_image' if self.required_hits==1 else 'two_observations',
                        valid_indices=[i for i, p in enumerate(rendered) if 0 <= p[0] <= 1 and 0 <= p[1] <= 1
                            and detail.get('point_scores',[1.]*21)[i]>=detail.get('point_score_threshold',0)])
            hand['ir_invalid_indices']=clipped_joint_indices(raw,rendered) if raw is not None else []
            hand['valid_indices']=[i for i in hand['valid_indices'] if i not in hand['ir_invalid_indices']]
            output.append(hand)
        return output


def draw_hand21(canvas, hand, mirror=False, numbers=False, color=(100, 240, 130)):
    import cv2
    height, width = canvas.shape[:2]
    points = hand['points']
    positions = [(int((1-p[0] if mirror else p[0])*(width-1)), int(p[1]*(height-1))) for p in points]
    valid = set(hand['valid_indices'])
    for a, b in HAND21_EDGES:
        if a in valid and b in valid:
            cv2.line(canvas, positions[a], positions[b], color, 1, cv2.LINE_AA)
    for i in valid:
        cv2.circle(canvas, positions[i], 2, color, -1, cv2.LINE_AA)
        if numbers:
            cv2.putText(canvas, f'H{i}', (positions[i][0]+3, positions[i][1]-3),
                        cv2.FONT_HERSHEY_SIMPLEX, .28, (240, 240, 240), 1, cv2.LINE_AA)
    if 0 in valid:
        x, y = positions[0]
        name=(hand['part'][0].upper() if hand['part']!='unassigned'
              else (f"Hand {hand['hand_id']}" if hand.get('hand_id') is not None else 'HAND'))
        cv2.putText(canvas, f"{name} 21 {hand['state']}",
                    (max(0, min(width-145, x+5)), max(12, min(height-3, y+15))),
                    cv2.FONT_HERSHEY_SIMPLEX, .32, color, 1, cv2.LINE_AA)
