"""Bounded sampling of already synchronized, aligned MS01 SDK depth and IR.

Coordinates refer to the supplied array, before any display-only mirroring. Rotate
depth exactly as IR before calling. SDK confidence is carried only as an optional
shape check: its undocumented values do not define a confidence threshold here.
Unknown depth units remain raw; an independently verified scale is required for
metres. This samples visible surfaces, not anatomical XYZ or occluded joints.
Local consistency cannot establish person ownership; supply a verified foreground
mask when available and exclude uncertain/occluded 2D points at the caller.
"""
import math

import numpy as np


def _invalid(reason, sample_count=0, spread=None):
    return {'valid': False, 'raw_value': None, 'meters': None,
            'source': 'MS01 SDK', 'reason': reason,
            'sample_count': int(sample_count), 'spread': spread,
            'confidence_used': False}


def sample_depth(depth, point_xy, *, scale_m=None, confidence=None,
                 foreground_mask=None, radius=2, min_samples=5,
                 relative_tolerance=.025, raw_bounds=None):
    """Return an auditable local surface range, or an explicit invalid result.

    The center must be valid. A connected majority within a 3x3, 5x5 or 7x7
    patch must agree with it; material competing depth and wide spreads fail.
    No nearest-neighbor search, temporal filling, model Z or guessed units.
    ``raw_bounds`` and ``spread`` are in native SDK units. ``foreground_mask``
    must be a caller-verified boolean ownership mask, not numeric confidence.
    """
    array = np.asarray(depth)
    if array.ndim != 2 or not all(array.shape):
        raise ValueError('depth must be a nonempty 2D array')
    if confidence is not None and np.asarray(confidence).shape != array.shape:
        raise ValueError('confidence and depth shapes must match')
    mask = None if foreground_mask is None else np.asarray(foreground_mask)
    if mask is not None and (mask.shape != array.shape or mask.dtype != np.bool_):
        raise ValueError('foreground_mask must be boolean and match depth')
    if scale_m is not None and (not math.isfinite(scale_m) or scale_m <= 0):
        raise ValueError('scale_m must be a verified positive finite metres-per-unit scale')
    if radius not in (1, 2, 3) or min_samples < 3:
        raise ValueError('radius must be 1, 2 or 3 and min_samples at least 3')
    if not math.isfinite(relative_tolerance) or not 0 < relative_tolerance < 1:
        raise ValueError('relative_tolerance must be between zero and one')
    if raw_bounds is not None:
        lo, hi = raw_bounds
        if not (math.isfinite(lo) and math.isfinite(hi) and 0 <= lo < hi):
            raise ValueError('raw_bounds must be increasing finite native values')
    try:
        x, y = (float(value) for value in point_xy)
    except (ValueError, TypeError):
        return _invalid('invalid_point')
    if not (math.isfinite(x) and math.isfinite(y) and 0 <= x <= 1 and 0 <= y <= 1):
        return _invalid('point_outside_image')
    height, width = array.shape
    col, row = int(round(x * (width - 1))), int(round(y * (height - 1)))
    if mask is not None and not mask[row, col]:
        return _invalid('center_outside_foreground')
    row0, row1 = max(0, row-radius), min(height, row+radius+1)
    col0, col1 = max(0, col-radius), min(width, col+radius+1)
    patch = array[row0:row1, col0:col1].astype(float)
    valid = np.isfinite(patch) & (patch > 0) & (patch != 65535)
    if raw_bounds is not None:
        valid &= (patch >= lo) & (patch <= hi)
    if mask is not None:
        valid &= mask[row0:row1, col0:col1]
    cy, cx = row-row0, col-col0
    if not valid[cy, cx]:
        return _invalid('invalid_center')
    center = float(patch[cy, cx])
    tolerance = center * relative_tolerance
    consistent = valid & (np.abs(patch-center) <= tolerance)
    # Count only support physically connected to the center, never another island.
    pending, visited = [(cy, cx)], set()
    while pending:
        yy, xx = pending.pop()
        if (yy, xx) in visited:
            continue
        visited.add((yy, xx))
        for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            ny, nx = yy+dy, xx+dx
            if (0 <= ny < patch.shape[0] and 0 <= nx < patch.shape[1]
                    and consistent[ny, nx] and (ny, nx) not in visited):
                pending.append((ny, nx))
    values = np.asarray([patch[yy, xx] for yy, xx in visited])
    count = len(values)
    if count < min_samples or count < .6 * patch.size:
        return _invalid('insufficient_local_support', count)
    if count < .8 * int(np.count_nonzero(valid)):
        return _invalid('competing_depth_surfaces', count)
    spread = float(np.percentile(values, 90) - np.percentile(values, 10))
    if spread > tolerance:
        return _invalid('depth_discontinuity', count, spread)
    raw = float(np.median(values))
    return {'valid': True, 'raw_value': raw,
            'meters': None if scale_m is None else raw * scale_m,
            'source': 'MS01 SDK', 'reason': 'local_surface',
            'sample_count': count, 'spread': spread, 'confidence_used': False}


def annotate_points(points, depth, *, valid_indices=None,
                    visibility_threshold=.5, **sample_options):
    """Return one range result per Nx3/Nx4+ landmark, preserving input order.

    Columns 0/1 are normalized x/y. Column 2 (model Z) is always ignored.
    Column 3, if present, is the model's visibility score. ``valid_indices``
    lets the caller gate landmarks using occlusion/person-assignment evidence.
    """
    array = np.asarray(points)
    if array.ndim != 2 or array.shape[1] < 3:
        raise ValueError('points must be an Nx3 or Nx4+ landmark array')
    if not math.isfinite(visibility_threshold):
        raise ValueError('visibility_threshold must be finite')
    allowed = None if valid_indices is None else set(valid_indices)
    results = []
    for index, point in enumerate(array):
        if allowed is not None and index not in allowed:
            result = _invalid('untrusted_2d_point')
        elif len(point) >= 4 and (not np.isfinite(point[3]) or point[3] < visibility_threshold):
            result = _invalid('low_2d_visibility')
        else:
            result = sample_depth(depth, point[:2], **sample_options)
        results.append(result)
    return results
