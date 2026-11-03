"""规则式动作识别：只用已有 33 点人体关键点，不引新模型。

为什么是规则而不是分类器：① 现场算力已被人体/手部/面部模型占满，再挂 CNN 会掉帧；
② 规则可解释、可调阈值，误判时能说清"因为手腕高于头顶所以判举手"；③ 动作种类少
（举手/下蹲/行走/挥手/站立），几何规则足够。

诚实边界：
* 只看当前帧几何关系 + 短窗速度，不做时序模型（那种要训练数据）。
* 单人判据，多人时逐人输出。
* 低于置信度门槛返回 None，不硬猜。
"""
from dataclasses import dataclass, field

# 33 点索引（MediaPipe BlazePose 顺序）
NOSE = 0
L_SHOULDER, R_SHOULDER = 11, 12
L_ELBOW, R_ELBOW = 13, 14
L_WRIST, R_WRIST = 15, 16
L_HIP, R_HIP = 23, 24
L_KNEE, R_KNEE = 25, 26
L_ANKLE, R_ANKLE = 27, 28
L_HEEL, R_HEEL = 29, 30
L_FOOT, R_FOOT = 31, 32


@dataclass
class Action:
    code: str = 'none'
    label: str = '无'
    confidence: float = 0.0
    reason: str = ''


def _pt(pose, i):
    if pose is None or i >= len(pose):
        return None
    row = pose[i]
    if row is None or len(row) < 3:
        return None
    x, y, z = float(row[0]), float(row[1]), float(row[2])
    vis = float(row[3]) if len(row) > 3 else 1.0
    if vis < 0.35:
        return None
    return (x, y, z)


def _dist(a, b):
    if a is None or b is None:
        return None
    return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5


def classify_action(pose33, prev_pose33=None, dt=0.0):
    """pose33: 33 行 (x, y, z, vis)，归一化或像素都行（只用比值/相对关系）。

    prev_pose33 / dt 用于挥手与行走的速度判据；缺省时只看姿态。
    """
    nose = _pt(pose33, NOSE)
    lsh, rsh = _pt(pose33, L_SHOULDER), _pt(pose33, R_SHOULDER)
    lw, rw = _pt(pose33, L_WRIST), _pt(pose33, R_WRIST)
    lhip, rhip = _pt(pose33, L_HIP), _pt(pose33, R_HIP)
    lknee, rknee = _pt(pose33, L_KNEE), _pt(pose33, R_KNEE)
    lank, rank = _pt(pose33, L_ANKLE), _pt(pose33, R_ANKLE)
    if nose is None or lsh is None or rsh is None:
        return Action(reason='关键点不足（头/肩未检出）')

    shoulder_w = _dist(lsh, rsh) or 1e-6
    head_y = nose[1]
    hip_y = ((lhip[1] if lhip else 0) + (rhip[1] if rhip else 0)) / (2 if (lhip and rhip) else 1)

    # 1) 举手：手腕高于头顶（图像坐标 y 向下，所以 y 更小 = 更高）
    for name, wrist in (('left', lw), ('right', rw)):
        if wrist is None:
            continue
        if wrist[1] < head_y - 0.15 * shoulder_w:
            return Action('hand_raise', '举手' if name == 'left' else '举手',
                          0.82, f'{name} wrist y={wrist[1]:.3f} above head y={head_y:.3f}')

    # 2) 挥手：手腕在肩外侧 + 有横向速度
    if prev_pose33 is not None and dt > 1e-3:
        plw, prw = _pt(prev_pose33, L_WRIST), _pt(prev_pose33, R_WRIST)
        for name, cur, prev, sh in (('left', lw, plw, lsh), ('right', rw, prw, rsh)):
            if cur is None or prev is None or sh is None:
                continue
            # 左手向左伸（x 变小）= outward 正；右手向右伸（x 变大）= outward 正
            outward = (sh[0] - cur[0]) if name == 'left' else (cur[0] - sh[0])
            vx = abs(cur[0] - prev[0]) / dt
            if outward > 0.25 * shoulder_w and vx > 0.8 * shoulder_w:
                return Action('wave', '挥手', 0.75, f'{name} outward={outward:.3f} vx={vx:.3f}/s')

    # 3) 下蹲：髋明显低于膝（y 向下）
    if lhip and rhip and lknee and rknee:
        knee_y = (lknee[1] + rknee[1]) / 2
        if hip_y > knee_y + 0.25 * shoulder_w:
            return Action('squat', '下蹲', 0.80, f'hip y={hip_y:.3f} below knee y={knee_y:.3f}')

    # 4) 行走：双踝交替前后（用 z 或 x 差的翻转 + 落地时高度）
    if lank and rank and prev_pose33 is not None and dt > 1e-3:
        plank, prank = _pt(prev_pose33, L_ANKLE), _pt(prev_pose33, R_ANKLE)
        if plank and prank:
            now_gap = lank[2] - rank[2] if abs(lank[2]) > 1e-6 else lank[0] - rank[0]
            prev_gap = plank[2] - prank[2] if abs(plank[2]) > 1e-6 else plank[0] - prank[0]
            if now_gap * prev_gap < 0 and abs(now_gap - prev_gap) > 0.2 * shoulder_w:
                return Action('walk', '行走', 0.72,
                              f'ankle gap flipped {prev_gap:.3f} -> {now_gap:.3f}')

    # 5) 站立：肩髋踝都稳定（近似垂直，没有明显运动）
    if lhip and rhip and lank and rank:
        torso = abs(hip_y - (lsh[1] + rsh[1]) / 2)
        leg = abs((lank[1] + rank[1]) / 2 - hip_y)
        # 站立时躯干通常比腿短，但比例因人而异；1.05 表示"躯干不明显长于腿"。
        # 再加上"没有别的动作命中"这个前提（classify_action 的调用顺序保证了这点）。
        if leg > 1e-6 and torso / leg < 1.05:
            return Action('stand', '站立', 0.70, f'torso/leg={torso / leg:.2f}')

    return Action(reason='未构成已知动作')


def classify_all(people, prev_people=None, dt=0.0):
    """people: [{id, pose33}] 列表 → {person_id: Action}"""
    out = {}
    prev_by_id = {}
    if prev_people:
        for p in prev_people:
            try:
                prev_by_id[p.get('id')] = p.get('pose33')
            except Exception:
                pass
    for person in people or []:
        try:
            pid = person.get('id')
            out[pid] = classify_action(person.get('pose33'),
                                       prev_by_id.get(pid), dt)
        except Exception as error:
            out[person.get('id')] = Action(reason='action error: %s' % error)
    return out
