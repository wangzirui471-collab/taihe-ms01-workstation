"""Bounded, current-frame body33 discovery alongside the full-frame VIDEO pose.

``scanner(rgb_crop)`` must run the same IMAGE pose model and confidence gates as
the primary detector and return normalized (33, 4) x/y/model_z/visibility arrays.
Model z is relative, measured on the crop width; it is never sensor depth.
No previous landmark array is ever emitted as a current observation.
"""
import numpy as np


TORSO = np.array([11, 12, 23, 24])


def _crop_head_conflict(candidate, current):
    """Ambiguous crop discoveries near an observed head are not new people.

    This is admission control, not identity recognition or a global NMS.
    Global observations remain independent; without a current head there is
    no veto. Extremely close overlapping heads may delay crop-only discovery.
    """
    masks = []
    for arr in (candidate, current):
        masks.append((arr[:11,3] >= .5) & np.isfinite(arr[:11]).all(axis=1)
                     & ((arr[:11,:2] >= 0) & (arr[:11,:2] <= 1)).all(axis=1))
    if min(mask.sum() for mask in masks) < 5:
        return False
    head = current[:11,:2][masks[1]]
    low, high = head.min(axis=0), head.max(axis=0)
    extent = high-low
    if extent.min() < .015:
        return False
    center = np.median(candidate[:11,:2][masks[0]], axis=0)
    return bool(np.all(center >= low-.75*extent) and np.all(center <= high+.75*extent))


def _valid(arr, crop=False):
    if arr.shape != (33, 4) or not np.isfinite(arr).all():
        return False
    inside = ((arr[:, :2] >= 0) & (arr[:, :2] <= 1)).all(axis=1)
    valid = inside & (arr[:, 3] >= .5)
    if valid.sum() < 6 or valid[TORSO].sum() < (4 if crop else 2):
        return False
    # Reject a collapsed detector result without imposing standing orientation,
    # left/right ordering, or forcing hidden limbs into an invented position.
    if np.linalg.norm(np.ptp(arr[valid, :2], axis=0)) < .025:
        return False
    if crop:
        shoulders = arr[[11, 12], :2].mean(axis=0)
        hips = arr[[23, 24], :2].mean(axis=0)
        if np.linalg.norm(shoulders-hips) < .02:
            return False
    return True


def _duplicate(first, second, aspect):
    # Bounding-box overlap alone merges adjacent people whose arms overlap.
    # Require agreement of corresponding, confidently observed torso anchors.
    common = (first[TORSO, 3] >= .5) & (second[TORSO, 3] >= .5)
    if common.sum() < 3:
        return False
    a, b = first[TORSO, :2]*[aspect, 1.], second[TORSO, :2]*[aspect, 1.]
    wrist_tolerance=max(.006,.16*min(np.linalg.norm(a[0]-a[1]),np.linalg.norm(b[0]-b[1])))
    for wrist in (15,16):
        if (first[wrist,3]>=.8 and second[wrist,3]>=.8
                and np.all(first[wrist,:2]>=0) and np.all(first[wrist,:2]<=1)
                and np.all(second[wrist,:2]>=0) and np.all(second[wrist,:2]<=1)
                and np.linalg.norm((first[wrist,:2]-second[wrist,:2])*[aspect,1.])>wrist_tolerance):
            return False
    def scale(torso):
        return max(np.linalg.norm(torso[:2].mean(axis=0)-torso[2:].mean(axis=0)),
                   np.linalg.norm(torso[0]-torso[1]),
                   np.linalg.norm(torso[2]-torso[3]), .025)
    tolerance = .18*min(scale(a), scale(b))
    if (np.linalg.norm(a[common].mean(axis=0)-b[common].mean(axis=0)) > tolerance
            or np.sqrt(np.mean(np.sum((a[common]-b[common])**2, axis=1))) > tolerance):
        return False
    def box(arr):
        valid = ((arr[:, :2] >= 0) & (arr[:, :2] <= 1)).all(axis=1) & (arr[:, 3] >= .5)
        points = arr[valid, :2]
        return points.min(axis=0), points.max(axis=0)
    alo, ahi = box(first)
    blo, bhi = box(second)
    intersection = np.prod(np.maximum(0., np.minimum(ahi, bhi)-np.maximum(alo, blo)))
    union = np.prod(ahi-alo)+np.prod(bhi-blo)-intersection
    return union > 0 and intersection/union >= .4


class BodyAcquirer:
    """Bound retained re-probes by max_people, plus one rare discovery call.

    Idle discovery rotates overlapping center and edge portrait windows every
    ``interval`` seconds. Each acquired ROI is freshly re-probed between slots
    when its people are absent from current global poses. Every .8 seconds one
    additional inference can discover another person without hiding fresh
    retained observations. Each failed ROI expires after .5s. The pool holds
    at most max_people ROIs and duplicate people/ROIs do not consume slots.
    Retained anchors choose work only; returned arrays always come from this
    call's ``base_arrays`` or this call's scanner result.
    """

    def __init__(self, scanner, interval=.4, max_people=4):
        self.scanner = scanner
        self.interval = max(.01, float(interval))
        self.max_people = max(0, int(max_people))
        self.reset()

    def reset(self):
        """Discard crop scheduling/association state after camera rotation."""
        self._last_discovery = float('-inf')
        self._last_now = float('-inf')
        self._index = 0
        self._shape = None
        self._retained = []
        self.last_sources = []
        self.last_metrics = dict(scan_calls=0, scan_kind='none', scan_box=None, scan_boxes=[],
                                 crop_observations=0, added=0)

    def process(self, rgb, base_arrays, now, depth_lookup=None):
        """Return current global arrays; ``last_sources`` follows their order."""
        h, w = rgb.shape[:2]
        if h < 1 or w < 1:
            raise ValueError('body acquisition needs a nonempty RGB frame')
        now = float(now)
        if not np.isfinite(now):
            raise ValueError('body acquisition needs a finite timestamp')
        if self._shape != (h, w) or now < self._last_now:
            self.reset()
            self._shape = (h, w)
        self._last_now = now
        self.last_sources = []
        self.last_metrics = dict(scan_calls=0, scan_kind='none', scan_box=None, scan_boxes=[],
                                 crop_observations=0, added=0)
        aspect = w/h
        def same_current(first,second):
            if depth_lookup is not None:
                a,b=depth_lookup(first),depth_lookup(second)
                if (a is not None and b is not None and np.isfinite(a) and np.isfinite(b)
                        and abs(a-b)>=.25):return False
            return _duplicate(first,second,aspect)
        def conflicts_with_current(candidate, current):
            if depth_lookup is not None:
                a,b=depth_lookup(candidate),depth_lookup(current)
                if (a is not None and b is not None and np.isfinite(a) and np.isfinite(b)
                        and abs(a-b)>=.25):return False
            return _crop_head_conflict(candidate,current)
        arrays = []
        for item in base_arrays:
            arr = np.asarray(item, dtype=np.float64)
            if (_valid(arr) and len(arrays) < self.max_people
                    and not any(same_current(arr, prior) for prior in arrays)):
                arrays.append(arr.copy())
                self.last_sources.append('video')
        self._retained = [slot for slot in self._retained if now-slot['last_success'] <= .5]
        if len(arrays) >= self.max_people:
            return arrays

        unmatched = [slot for slot in self._retained if any(
            not any(_duplicate(anchor, current, aspect) for current in arrays)
            for anchor in slot['anchors'])]
        elapsed = now-self._last_discovery
        work = [(slot, 'portrait_reprobe') for slot in unmatched]
        if elapsed >= (max(.8, self.interval) if unmatched else self.interval):
            width = min(w, max(1, int(round(h*2/3))))
            # Offset center windows matter: the reported far-person image is
            # detected at x128:448, but not x160:480 (same model/gates).
            travel = w-width
            starts = (int(round(travel*.4)), int(round(travel*.6)), 0, travel)
            x0 = starts[self._index % 4]
            self._index += 1
            box = (x0, 0, x0+width, h)
            # A fresh retained probe already searches this exact window.
            if not any(slot['box'] == box for slot in unmatched):
                work.append((dict(box=box, anchors=[]), 'portrait_discovery'))
            self._last_discovery = now

        kinds = []
        for slot, source in work:
            if len(arrays) >= self.max_people:
                break
            if source == 'portrait_reprobe' and all(
                    any(_duplicate(anchor, current, aspect) for current in arrays)
                    for anchor in slot['anchors']):
                continue
            box = slot['box']
            x0, y0, x1, y1 = box
            self.last_metrics['scan_calls'] += 1
            self.last_metrics['scan_box'] = box
            self.last_metrics['scan_boxes'].append(box)
            kinds.append(source)
            self.last_metrics['scan_kind'] = '+'.join(kinds)
            observed = []
            for item in self.scanner(np.ascontiguousarray(rgb[y0:y1, x0:x1])):
                arr = np.asarray(item, dtype=np.float64)
                if not _valid(arr, crop=True):
                    continue
                mapped = arr.copy()
                mapped[:, 0] = (arr[:, 0]*(x1-x0)+x0)/w
                mapped[:, 1] = (arr[:, 1]*(y1-y0)+y0)/h
                mapped[:, 2] *= (x1-x0)/w
                if any(conflicts_with_current(mapped, prior) for prior in arrays):
                    continue
                observed.append(mapped)
                if (len(arrays) < self.max_people
                        and not any(same_current(mapped, prior) for prior in arrays)):
                    arrays.append(mapped)
                    self.last_sources.append(source)
                    self.last_metrics['added'] += 1
            self.last_metrics['crop_observations'] += len(observed)
            if observed:
                # Anchors choose future work only. They never enter output
                # except through a new inference on current pixels.
                if source == 'portrait_reprobe':
                    slot.update(anchors=observed[:self.max_people], last_success=now)
                else:
                    anchors = [arr for arr in observed if not any(
                        _duplicate(arr, prior, aspect) for retained in self._retained
                        for prior in retained['anchors'])]
                    if anchors and len(self._retained) < self.max_people:
                        self._retained.append(dict(box=box, anchors=anchors[:self.max_people],
                                                   last_success=now))
        # People can move between overlapping retained windows. Keep one
        # scheduling anchor per person so duplicate ROIs do not accumulate.
        unique, anchors = [], []
        for slot in self._retained:
            fresh = [arr for arr in slot['anchors'] if not any(
                _duplicate(arr, prior, aspect) for prior in anchors)]
            if fresh:
                slot['anchors'] = fresh
                anchors.extend(fresh)
                unique.append(slot)
        self._retained = unique[:self.max_people]
        return arrays
