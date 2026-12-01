"""Partial and near-field body gating for the 640x480 MS01 IR stream.

MediaPipe pose is trained on whole bodies. In the close range reported on
2026-10-29 it still returns confident hips that are out of view, an arm that
spans half the frame, and, when a hand fills the camera, a whole "person"
inside the hand. Drawing every point above 0.6 confidence therefore produces
skeletons that do not correspond to anything in the image.

This module decides which joints may be drawn and how much of the body is
actually present. It only hides points: nothing is moved, interpolated or
invented, and the stored observation keeps the model output untouched so the
tracker, JSON export and depth records stay auditable.

Geometry assumptions are limited to an upright person in image space (hips
below shoulders, knees below hips, head above shoulders). Rotated frames work
because the caller rotates the image and the points together.
"""
import numpy as np

from ir_quality import clipped_joint_indices

VISIBLE = .5
HEAD = tuple(range(0, 11))
LEFT_ARM = (11, 13, 15, 17, 19, 21)
RIGHT_ARM = (12, 14, 16, 18, 20, 22)
LEFT_LEG = (23, 25, 27, 29, 31)
RIGHT_LEG = (24, 26, 28, 30, 32)
LOWER = LEFT_LEG + RIGHT_LEG


def _visible(arr, threshold=VISIBLE):
    return (np.isfinite(arr).all(axis=1) & (arr[:, 3] >= threshold)
            & ((arr[:, :2] >= 0) & (arr[:, :2] <= 1)).all(axis=1))


def _result(state, visible, hidden, width=None, torso=None, saturated=()):
    return dict(state=state, visible=tuple(sorted(visible)), hidden=tuple(sorted(hidden)),
                shoulder_width=None if width is None else float(width),
                torso_length=None if torso is None else float(torso),
                saturated=tuple(sorted(saturated)))


def analyse(pose, aspect=4/3, raw=None, min_visibility=VISIBLE):
    """Return the drawable joints and how much of the body is in view.

    ``state`` is ``full`` (torso and hips), ``upper`` (shoulders without hips),
    ``head`` (only head points) or ``reject`` (nothing that can be trusted).
    ``raw`` is the IR frame the pose came from; joints sitting on sensor
    saturation are treated as unobserved instead of trusting a placeholder.
    ``min_visibility`` is raised for MediaPipe confidence and lowered for the
    YOLO pose backend, whose scores are not on the same scale.
    """
    arr = np.asarray(pose, dtype=float)
    if arr.shape != (33, 4) or not np.isfinite(arr).all():
        return _result('reject', (), range(33))
    saturated = set(clipped_joint_indices(raw, arr)) if raw is not None else set()
    ok = _visible(arr, min_visibility) & ~np.isin(np.arange(33), list(saturated))
    q = arr[:, :2]*[float(aspect), 1.]
    hidden = {index for index in range(33) if not ok[index]}
    head_visible = [index for index in HEAD if ok[index]]

    if not (ok[11] and ok[12]):
        # Without shoulders there is no body to anchor limbs to. A head that is
        # still self-consistent is reported as such; anything else is dropped.
        hidden |= {index for index in range(33) if index not in head_visible}
        if len(head_visible) >= 4 and np.linalg.norm(np.ptp(q[head_visible], axis=0)) >= .02:
            return _result('head', head_visible, hidden, saturated=saturated)
        return _result('reject', (), range(33), saturated=saturated)

    width = float(np.linalg.norm(q[11]-q[12]))
    if width < .015:
        # Only a collapsed shoulder pair is rejected; a distant person still
        # has a small but measurable torso.
        return _result('reject', (), range(33), saturated=saturated)
    shoulder_mid = (q[11]+q[12])/2
    torso = None

    hips = ok[23] and ok[24]
    if hips:
        hip_mid = (q[23]+q[24])/2
        torso = float(np.linalg.norm(hip_mid-shoulder_mid))
        upright = hip_mid[1] >= shoulder_mid[1] + .08*width
        plausible = .45*width <= torso <= 3.2*width
        hips = bool(upright and plausible)
    if not hips:
        hidden |= {23, 24} | set(LOWER)
        legs_ok = {(23, 25, 27): False, (24, 26, 28): False}
    else:
        legs_ok = {}
        for hip, knee, ankle, foot_a, foot_b in ((23, 25, 27, 29, 31), (24, 26, 28, 30, 32)):
            if not ok[knee]:
                hidden |= {knee, ankle, foot_a, foot_b}
                legs_ok[(hip, knee, ankle)] = False
                continue
            if q[knee, 1] - q[hip, 1] < -.15*width:
                # A knee above its hip is a hallucinated joint, not a posture.
                hidden |= {knee, ankle, foot_a, foot_b}
                legs_ok[(hip, knee, ankle)] = False
                continue
            if ok[ankle] and q[ankle, 1] - q[knee, 1] < -.15*width:
                hidden |= {ankle, foot_a, foot_b}
            if any(index in hidden for index in (ankle, foot_a, foot_b)):
                hidden |= {foot_a, foot_b}
            legs_ok[(hip, knee, ankle)] = True

    arm_ok = {}
    for shoulder, elbow, wrist, hand_points, chain in (
            (11, 13, 15, (17, 19, 21), LEFT_ARM),
            (12, 14, 16, (18, 20, 22), RIGHT_ARM)):
        if not ok[elbow]:
            # An elbow outside the frame or in shadow does not invalidate a
            # wrist that still lies within arm's reach of the shoulder. Hiding
            # it would also remove this side's only hand proposal.
            hidden.add(elbow)
            if ok[wrist] and np.linalg.norm(q[wrist]-q[shoulder]) > 3.2*width:
                hidden |= {wrist} | set(hand_points)
                arm_ok[chain] = False
            else:
                arm_ok[chain] = bool(ok[wrist])
            continue
        if np.linalg.norm(q[elbow]-q[shoulder]) > 2.2*width:
            hidden |= {elbow, wrist} | set(hand_points)
            arm_ok[chain] = False
            continue
        if ok[wrist] and (np.linalg.norm(q[wrist]-q[elbow]) > 2.2*width
                          or np.linalg.norm(q[wrist]-q[shoulder]) > 3.2*width):
            hidden |= {wrist} | set(hand_points)
        arm_ok[chain] = bool(ok[wrist])

    if head_visible:
        head_center = np.median(q[head_visible], axis=0)
        head_span = float(np.linalg.norm(np.ptp(q[head_visible], axis=0)))
        # A head below the shoulders, floating far above them or displaced
        # sideways is a hallucinated cluster, not a face turned by the person.
        if (head_center[1] > shoulder_mid[1] + .15*width
                or head_center[1] < shoulder_mid[1] - 2.5*width
                or abs(head_center[0]-shoulder_mid[0]) > 2.*width
                or head_span > 1.5*width):
            hidden |= set(head_visible)

    visible = [index for index in range(33) if index not in hidden]
    face = [index for index in HEAD if index not in hidden]
    # 头部"可信"的判定：必须有鼻子，或至少 3 个面部点。
    # 旧版只要剩任意一个面部点就算有头——椅子/凳子的边角经常被报成"耳朵"，
    # 置信度 0.5 上下，刚好绕过下面的家具判定，于是在凳子上画出一整套骨架。
    credible_head = face if (0 in face or len(face) >= 3) else []
    lower_present = any(legs_ok.values())
    state = 'full' if hips and lower_present else 'upper'
    if not credible_head and visible:
        # A chair back reports two "shoulders" and two "hips" as a squat, wide
        # quadrilateral with no credible head. Require clear vertical extent
        # and a torso that is not a thin horizontal bar; otherwise it is
        # furniture, not a person. 这条以前只查 state=='upper'，但凳子腿
        # 被当成膝盖时会升级成 'full'，所以对两种状态都生效。
        points = q[visible]
        span = np.ptp(points, axis=0)
        if span[1] <= 1e-6 or span[0]/span[1] > .8:
            return _result('reject', (), range(33), saturated=saturated)
        if len(visible) < 4:
            return _result('reject', (), range(33), saturated=saturated)
        if torso is not None and torso < .55*width:
            return _result('reject', (), range(33), saturated=saturated)
        # 凳子/椅背的第二种形态：肩、肘、髋都在，但一条腿都没有，可见点也少。
        # 真人在这个尺度下髋可见、膝必然在画面里；缺下肢又没脸，只能是家具。
        # 实测 315 个真人检出里这条只命中 4.1%，且那 13 个本来就是低质量检出。
        lower = any(index in visible for index in (25, 26, 27, 28))
        if len(visible) <= 10 and not lower:
            return _result('reject', (), range(33), saturated=saturated)
    return _result(state, visible, hidden, width, torso, saturated)


def apply(pose, analysis):
    """Return a draw copy with every non-credible joint marked unobserved."""
    out = np.array(pose, dtype=float, copy=True)
    if analysis['hidden']:
        out[list(analysis['hidden']), 3] = 0.
    return out


def hand_dominated(pose, hand_boxes, aspect=4/3):
    """True when a reported 'person' is actually a hand filling the camera.

    ``hand_boxes`` are normalized (x1, y1, x2, y2) boxes detected in this or the
    previous frame. The body hypothesis must sit almost entirely inside a hand
    box and be about the same size as that hand; a real person whose hand covers
    the face or torso is much larger than the hand and is never vetoed.
    """
    arr = np.asarray(pose, dtype=float)
    if arr.shape != (33, 4) or not hand_boxes:
        return False
    inside = _visible(arr)
    if inside.sum() < 4:
        return False
    low, high = arr[inside, :2].min(axis=0), arr[inside, :2].max(axis=0)
    body_area = float(np.prod(np.maximum(0., high-low)))
    if body_area <= 1e-6:
        return False
    for box in hand_boxes:
        try:
            x1, y1, x2, y2 = (float(value) for value in box)
        except (TypeError, ValueError):
            continue
        hand_area = max(0., x2-x1)*max(0., y2-y1)
        if hand_area <= 1e-6 or body_area > 1.8*hand_area:
            continue
        overlap = (max(0., min(high[0], x2)-max(low[0], x1))
                   * max(0., min(high[1], y2)-max(low[1], y1)))
        if overlap/body_area >= .6:
            return True
    return False
