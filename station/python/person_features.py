"""Anonymous torso appearance and current-frame duplicate filtering."""
import numpy as np


TORSO = np.array([11, 12, 23, 24])


def _visible(arr, confidence=.5):
    return (np.isfinite(arr).all(axis=1) & (arr[:, 3] >= confidence)
            & ((arr[:, :2] >= 0) & (arr[:, :2] <= 1)).all(axis=1))


def extract_torso_descriptor(ir, landmarks):
    """Return a brightness-normalized IR torso texture, or () if unreliable.

    Inputs must describe the same frame orientation, after any shared rotation. Only the interior between
    four confident shoulder/hip landmarks is sampled; head pixels are unused.
    Flat, clipped, tiny, degenerate and missing-depth/IR patches are rejected.
    This is a short-term clothing cue, not biometric person recognition.
    """
    image = np.asarray(ir) if ir is not None else np.empty((0, 0))
    arr = np.asarray(landmarks, dtype=float)
    if (image.ndim != 2 or min(image.shape) < 2 or arr.shape != (33, 4)
            or not _visible(arr, .65)[TORSO].all()):
        return ()
    h, w = image.shape
    # Order the quadrilateral around its perimeter, regardless of camera roll
    # or MediaPipe's anatomical left/right convention.
    quad = arr[[11, 12, 24, 23], :2]*[w-1, h-1]
    edges = np.roll(quad, -1, axis=0)-quad
    crosses = edges[:, 0]*np.roll(edges[:, 1], -1)-edges[:, 1]*np.roll(edges[:, 0], -1)
    if not (np.all(crosses > 0) or np.all(crosses < 0)):
        return ()
    if (min(np.linalg.norm(quad[0]-quad[1]), np.linalg.norm(quad[2]-quad[3])) < 12
            or min(np.linalg.norm(quad[0]-quad[3]), np.linalg.norm(quad[1]-quad[2])) < 18):
        return ()
    # Four-corner projective rectification, implemented with NumPy so camera
    # tracking does not depend on a second computer-vision runtime.
    equations, rhs = [], []
    for (u, v), (x, y) in zip(((0., 0.), (1., 0.), (1., 1.), (0., 1.)), quad):
        equations.extend(([u, v, 1, 0, 0, 0, -u*x, -v*x],
                          [0, 0, 0, u, v, 1, -u*y, -v*y]))
        rhs.extend((x, y))
    try:
        transform = np.append(np.linalg.solve(equations, rhs), 1.).reshape(3, 3)
    except np.linalg.LinAlgError:
        return ()
    uu, vv = np.meshgrid(np.linspace(.15, .85, 12), np.linspace(.12, .88, 16))
    uv = np.stack((uu.ravel(), vv.ravel(), np.ones(uu.size)))
    mapped = transform@uv
    xy = mapped[:2]/mapped[2]
    if not np.isfinite(xy).all():
        return ()
    x, y = xy
    x0, y0 = np.floor(x).astype(int), np.floor(y).astype(int)
    if (x0.min() < 0 or y0.min() < 0 or x0.max()+1 >= w or y0.max()+1 >= h):
        return ()
    patch = (image[y0, x0], image[y0, x0+1], image[y0+1, x0], image[y0+1, x0+1])
    pixels = np.array(patch, dtype=float)
    if (not np.isfinite(pixels).all() or np.mean(pixels <= 0) > .05):
        return ()
    peak=float(np.max(image))
    if peak in (4095.,65535.) and np.mean(pixels==peak)>.02:
        return ()
    wx, wy = x-x0, y-y0
    samples = (pixels[0]*(1-wx)*(1-wy) + pixels[1]*wx*(1-wy)
               + pixels[2]*(1-wx)*wy + pixels[3]*wx*wy)
    # Remove the smooth illumination plane; a plain shirt illuminated by a
    # gradient must not become a falsely distinctive reentry template.
    plane = uv.T
    residual = samples-plane@np.linalg.lstsq(plane, samples, rcond=None)[0]
    scale = np.std(residual)
    if scale < max(1e-6, abs(float(np.mean(samples)))*.015):
        return ()
    descriptor = residual/np.linalg.norm(residual)
    return tuple(float(value) for value in descriptor)


def _head_duplicate(a, b, aa, bb):
    """Detailed shared head evidence, or None when head geometry is weak.

    This compares current-frame landmark locations, not face identity. A single
    nose or collapsed cluster cannot override conflicting torso/wrist evidence.
    """
    common = (_visible(a, .75) & _visible(b, .75))[:11]
    if (common.sum() < 7 or not common[0] or not common[1:4].any()
            or not common[4:7].any() or not common[7:9].any()
            or not common[9:11].all()):
        return None
    heads = [points[:11][common] for points in (aa, bb)]
    extents = [np.ptp(head, axis=0) for head in heads]
    sizes = [np.linalg.norm(extent) for extent in extents]
    if any(extent.min() < max(.02, .2*size) for extent, size in zip(extents, sizes)):
        return None
    size = min(sizes)
    distances = np.linalg.norm(heads[0]-heads[1], axis=1)
    if (max(sizes) > 1.5*size
            or np.linalg.norm(heads[0].mean(axis=0)-heads[1].mean(axis=0)) > .2*size
            or np.sqrt(np.mean(distances**2)) > .28*size or distances.max() > .45*size):
        # Distinct reliable heads veto even coincident torso hypotheses.
        return False
    shoulders = np.array([11, 12])
    if not (_visible(a, .65)[shoulders] & _visible(b, .65)[shoulders]).all():
        # Head-only views have no shoulders to confirm ownership; leave the
        # decision to the conservative partial-body branch in _duplicate.
        return None
    # Same head plus nearby shoulder centers identifies duplicate body
    # hypotheses even when one model invents a wider/narrower torso or limbs.
    return np.linalg.norm(aa[shoulders].mean(axis=0)-bb[shoulders].mean(axis=0)) <= .65*size


def _complementary_duplicate(a, b, aa, bb, va, vb):
    """Two unequal partial views of one body, not two similar people.

    Identical evidence sets stay separate because two nearby people can match
    that closely. A merge needs one box to contain the other, a head seen by
    both to agree, every jointly observed joint to agree, and each view to
    contribute joints the other lacks. Depth remains vetoed by the caller.
    """
    if np.array_equal(va, vb):
        return False
    common = va & vb
    if common.sum() < 3:
        return False
    heads_a, heads_b = int(va[:11].sum()), int(vb[:11].sum())
    if int(common[TORSO].sum()) < 2 and not (heads_a >= 5 and heads_b >= 5):
        return False
    head_checked = False
    if heads_a >= 5 and heads_b >= 5:
        heads = np.flatnonzero(common[:11])
        if len(heads) < 5:
            return False
        first, second = aa[heads], bb[heads]
        size = min(np.linalg.norm(np.ptp(first, axis=0)),
                   np.linalg.norm(np.ptp(second, axis=0)))
        if size <= 0:
            return False
        distances = np.linalg.norm(first-second, axis=1)
        # A different face (offset, scale or spread) is a second person.
        if (np.linalg.norm(first.mean(axis=0)-second.mean(axis=0)) > .25*size
                or np.sqrt(np.mean(distances**2)) > .18*size
                or distances.max() > .3*size):
            return False
        head_checked = True
    general = common.copy()
    if head_checked:
        general[:11] = False
    if general.sum():
        sizes = [np.linalg.norm(np.ptp(landmarks[mask], axis=0))
                 for landmarks, mask in ((aa, va), (bb, vb))]
        tolerance = max(.008, .12*min(sizes))
        differences = np.linalg.norm(aa[general]-bb[general], axis=1)
        if (np.sqrt(np.mean(differences**2)) > tolerance
                or differences.max() > 1.6*tolerance):
            return False
        for wrist in (15, 16):
            if (a[wrist, 3] >= .8 and b[wrist, 3] >= .8 and common[wrist]
                    and np.linalg.norm(aa[wrist]-bb[wrist]) > tolerance):
                return False
    alo, ahi = aa[va].min(axis=0), aa[va].max(axis=0)
    blo, bhi = bb[vb].min(axis=0), bb[vb].max(axis=0)
    intersection = np.prod(np.maximum(0., np.minimum(ahi, bhi)-np.maximum(alo, blo)))
    first_area, second_area = np.prod(ahi-alo), np.prod(bhi-blo)
    if min(first_area, second_area) <= 0:
        return False
    union = first_area+second_area-intersection
    return (intersection/min(first_area, second_area) >= .8
            and intersection/union >= .5)


def _duplicate(first, second, first_depth, second_depth, aspect):
    if (first_depth is not None and second_depth is not None
            and np.isfinite(first_depth) and np.isfinite(second_depth)
            and first_depth > 0 and second_depth > 0
            and abs(first_depth-second_depth) >= .25):
        return False
    a, b = np.asarray(first), np.asarray(second)
    if a.shape != (33, 4) or b.shape != (33, 4):
        return False
    aa, bb = a[:, :2]*[aspect, 1.], b[:, :2]*[aspect, 1.]
    head_match = _head_duplicate(a, b, aa, bb)
    if head_match is not None:
        return head_match
    va, vb = _visible(a), _visible(b)
    common = va & vb
    torso = TORSO[common[TORSO]]
    if len(torso) >= 3:
        anchors = torso
    elif common[11] and common[12] and common[:11].any():
        # Upper-body duplicates often have no confident hips. Shoulders AND
        # a matching head, plus strong pixel overlap, are still necessary.
        anchors = np.r_[np.flatnonzero(common[:11]), [11, 12]]
    else:
        return _complementary_duplicate(a, b, aa, bb, va, vb)
    widths = [np.linalg.norm(points[11]-points[12]) for points, mask in ((aa, va), (bb, vb))
              if mask[11] and mask[12]]
    tolerance = max(.006, .16*min(widths)) if widths else .01
    differences = np.linalg.norm(aa[anchors]-bb[anchors], axis=1)
    if np.sqrt(np.mean(differences**2)) > tolerance or differences.max() > 1.5*tolerance:
        return False
    # Aligned torsos alone are insufficient when two people overlap. A
    # confidently different wrist is evidence against merging their owners.
    for wrist in (15, 16):
        if (a[wrist,3]>=.8 and b[wrist,3]>=.8 and common[wrist]
                and np.linalg.norm(aa[wrist]-bb[wrist])>tolerance):
            return False
    alo, ahi = aa[va].min(axis=0), aa[va].max(axis=0)
    blo, bhi = bb[vb].min(axis=0), bb[vb].max(axis=0)
    intersection = np.prod(np.maximum(0., np.minimum(ahi, bhi)-np.maximum(alo, blo)))
    first_area, second_area = np.prod(ahi-alo), np.prod(bhi-blo)
    union = first_area+second_area-intersection
    return (union > 0 and min(first_area, second_area) > 0
            and (intersection/union >= .55 or intersection/min(first_area, second_area) >= .85))


def deduplicate_poses(arrays, depths=None, aspect=1.0):
    """Keep the strongest current pose for duplicate people, in input order.

    Detailed matching heads with nearby shoulder centers, or strict matching
    torso anchors and strong box overlap, are required. Sensor depths in
    metres veto merges across range layers. Returned objects are untouched
    input arrays; landmark confidence and model coordinates are never edited.
    """
    arrays = list(arrays)
    depths = [None]*len(arrays) if depths is None else list(depths)
    if len(depths) != len(arrays):
        raise ValueError('One optional depth is required per pose')
    def quality(index):
        arr = np.asarray(arrays[index])
        if arr.shape != (33, 4):
            return (-1, -1., -index)
        valid = _visible(arr)
        return (int(valid.sum()), float(arr[valid, 3].sum()), -index)
    kept = []
    for index in sorted(range(len(arrays)), key=quality, reverse=True):
        if not any(_duplicate(arrays[index], arrays[other], depths[index], depths[other], aspect)
                   for other in kept):
            kept.append(index)
    return [arrays[index] for index in sorted(kept)]
