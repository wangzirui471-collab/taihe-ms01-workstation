"""Pixel geometry for current-frame hand/face refinement; no synthetic landmarks."""
import math


def square_box(cx, cy, side, width, height):
    side = min(max(24, side), width, height)
    x0 = max(0, min(width - side, cx - side / 2))
    y0 = max(0, min(height - side, cy - side / 2))
    return (int(x0), int(y0), int(math.ceil(x0 + side)), int(math.ceil(y0 + side)))


def hand_box(pose, side, width, height):
    elbow, wrist, fingers = (13, 15, (17, 19, 21)) if side == 'left' else (14, 16, (18, 20, 22))
    if pose[wrist][3] < .3:
        return None
    wx, wy = pose[wrist][0] * width, pose[wrist][1] * height
    if not (0 <= wx < width and 0 <= wy < height):
        return None
    dx = (pose[wrist][0] - pose[elbow][0]) * width
    dy = (pose[wrist][1] - pose[elbow][1]) * height
    forearm = math.hypot(dx, dy) if pose[elbow][3] >= .3 else 0
    valid = [i for i in fingers if pose[i][3] >= .3]
    reach = max([math.hypot(pose[i][0] * width - wx, pose[i][1] * height - wy) for i in valid] or [0])
    # Ignore wildly misplaced coarse fingers when choosing the ROI scale.
    reach = min(reach, max(24, forearm * .9))
    return square_box(wx + .22 * dx, wy + .22 * dy,
                      max(36, forearm * 1.35, reach * 3.0), width, height)


def face_box(pose, width, height):
    valid = [p for p in pose[:11] if p[3] >= .3 and 0 <= p[0] <= 1 and 0 <= p[1] <= 1]
    if len(valid) < 3:
        return None
    xs, ys = [p[0] * width for p in valid], [p[1] * height for p in valid]
    return square_box((min(xs) + max(xs))/2, (min(ys) + max(ys))/2,
                      max(40, (max(xs)-min(xs))*2.1, (max(ys)-min(ys))*2.4), width, height)


def map_points(points, box, width, height):
    x0, y0, x1, y1 = box
    return [[(x0 + p[0] * (x1-x0))/width, (y0 + p[1] * (y1-y0))/height,
             p[2] * (x1-x0)/width] for p in points]


def associate(point, anchors):
    choices = []
    for person_id, part, x, y, radius in anchors:
        distance = math.hypot(point[0]-x, point[1]-y)
        if distance <= radius:
            choices.append((distance / radius, person_id, part))
    if not choices:
        return None
    choices.sort()
    if len(choices)>1:
        best,runner=choices[0][0],choices[1][0]
        if runner-best<.15 and (best>.01 or runner<.05):
            return None
    _, person_id, part = choices[0]
    return person_id, part


def hand_category(result,index):
    groups=getattr(result,'handedness',[])
    if index>=len(groups) or not groups[index]:return '',0.
    item=groups[index][0]
    return str(item.category_name or '').lower(),float(item.score or 0.)


def associate_hand(point,anchors,side='',side_score=0.):
    """Use hand side to resolve one body's duplicated wrists, never two people."""
    choices=[]
    for pid,part,x,y,radius in anchors:
        distance=math.hypot(point[0]-x,point[1]-y)
        if distance<=radius:choices.append((distance/radius,pid,part))
    if not choices:return None
    choices.sort();best,pid,_=choices[0]
    if any(other!=pid and score-best<.15 for score,other,_ in choices):
        return None
    side=str(side).lower()
    if side_score>=.75 and side in ('left','right'):
        preferred=[c for c in choices if c[1:]==(pid,side) and c[0]-best<=.30]
        if preferred:return pid,side
        return None
    return associate(point,anchors)
