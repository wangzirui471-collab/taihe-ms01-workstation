"""ROI 计数与事件：用已在跟踪的人体 ID 判断进出，不额外做人形检测。

为什么要按 ID 而不是按帧计数：直接数"这一帧有几个点落在框里"会漏掉"进-出-再进"
这类事件，也没法回答"这人在框里待了多久"。跟踪器（person_tracker）已经给了稳定的
person id，这里只维护每个 (区域, 人) 的内外状态机。

状态机三条规则，都是现场容易出错的地方：
1. 连续 min_frames 帧都在框内才算"进入"，避免边界抖动来回刷事件。
2. 人在框内消失（被遮挡/出画）不立刻算离开，等 grace_seconds；超时才记 exit(lost)。
3. 离开时带上停留时长，事件流本身就能回答"停留多久"，不用事后重算。

坐标一律用归一化（0..1），和关键点、ROI 画框的存储方式一致，换分辨率不用改配置。
"""
from dataclasses import dataclass, field
import json
import math

DEFAULT_MIN_FRAMES = 2
DEFAULT_GRACE_SECONDS = 1.5


@dataclass
class Region:
    name: str
    points: list = field(default_factory=list)

    def valid(self):
        return len(self.points) >= 3

    def normalised(self):
        cleaned = []
        for item in self.points:
            try:
                u = min(1.0, max(0.0, float(item[0])))
                v = min(1.0, max(0.0, float(item[1])))
            except (IndexError, TypeError, ValueError):
                continue
            cleaned.append((u, v))
        return Region(self.name, cleaned)

    def contains(self, u, v):
        """射线法。边界上的点算在框内，避免贴边的人忽进忽出。"""
        polygon = self.points
        if len(polygon) < 3:
            return False
        inside = False
        count = len(polygon)
        for index in range(count):
            x1, y1 = polygon[index]
            x2, y2 = polygon[(index + 1) % count]
            if _on_segment(u, v, x1, y1, x2, y2):
                return True
            if (y1 > v) != (y2 > v):
                cross = x1 + (v - y1) * (x2 - x1) / (y2 - y1)
                if u < cross:
                    inside = not inside
        return inside

    def area(self):
        total = 0.0
        count = len(self.points)
        for index in range(count):
            x1, y1 = self.points[index]
            x2, y2 = self.points[(index + 1) % count]
            total += x1 * y2 - x2 * y1
        return abs(total) / 2.0

    def to_dict(self):
        return dict(name=self.name, points=[list(point) for point in self.points])

    @classmethod
    def from_dict(cls, data):
        return cls(str(data.get('name', 'ROI')), [tuple(item) for item in data.get('points', [])])


def _on_segment(px, py, x1, y1, x2, y2):
    cross = (x2 - x1) * (py - y1) - (y2 - y1) * (px - x1)
    if abs(cross) > 1e-9:
        return False
    if min(x1, x2) - 1e-9 <= px <= max(x1, x2) + 1e-9 and min(y1, y2) - 1e-9 <= py <= max(y1, y2) + 1e-9:
        return True
    return False


@dataclass
class Track:
    inside: bool = False
    since: float = 0.0
    last_seen: float = 0.0
    hits: int = 0


class RoiCounter:
    def __init__(self, regions=None, min_frames=DEFAULT_MIN_FRAMES,
                 grace_seconds=DEFAULT_GRACE_SECONDS):
        self.regions = [region.normalised() for region in (regions or [])]
        self.min_frames = max(1, int(min_frames))
        self.grace_seconds = max(0.0, float(grace_seconds))
        self._tracks = {region.name: {} for region in self.regions}
        self.events = []

    # ---------- 配置 ----------
    def set_regions(self, regions):
        self.regions = [region.normalised() for region in regions]
        self._tracks = {region.name: {} for region in self.regions}
        self.events = []

    def to_dict(self):
        return dict(regions=[region.to_dict() for region in self.regions],
                    min_frames=self.min_frames, grace_seconds=self.grace_seconds)

    @classmethod
    def from_dict(cls, data):
        regions = [Region.from_dict(item) for item in data.get('regions', [])]
        return cls(regions, data.get('min_frames', DEFAULT_MIN_FRAMES),
                   data.get('grace_seconds', DEFAULT_GRACE_SECONDS))

    def save(self, path):
        with open(path, 'w', encoding='utf-8') as handle:
            json.dump(self.to_dict(), handle, ensure_ascii=False, indent=2)
        return path

    @classmethod
    def load(cls, path):
        try:
            with open(path, 'r', encoding='utf-8') as handle:
                return cls.from_dict(json.load(handle))
        except (OSError, ValueError):
            return None

    # ---------- 更新 ----------
    def update(self, people, now):
        """people: {person_id: (u, v)}；返回本次新增事件列表。"""
        fresh = []
        for region in self.regions:
            tracks = self._tracks.setdefault(region.name, {})
            present = set()
            for person, position in people.items():
                try:
                    u, v = float(position[0]), float(position[1])
                except (TypeError, IndexError, ValueError):
                    continue
                present.add(person)
                track = tracks.get(person)
                if track is None:
                    track = Track(inside=False, since=now, last_seen=now, hits=0)
                    tracks[person] = track
                track.last_seen = now
                inside = region.contains(u, v)
                if inside:
                    track.hits += 1
                else:
                    track.hits = 0
                if not track.inside and track.hits >= self.min_frames:
                    track.inside = True
                    track.since = now
                    fresh.append(self._event('enter', region.name, person, now, 0.0))
                elif track.inside and not inside:
                    track.inside = False
                    fresh.append(self._event('exit', region.name, person, now, now - track.since))
            for person, track in list(tracks.items()):
                if person in present or not track.inside:
                    continue
                if now - track.last_seen >= self.grace_seconds:
                    track.inside = False
                    fresh.append(self._event('exit', region.name, person, now,
                                             now - track.since, reason='lost'))
        self.events.extend(fresh)
        if len(self.events) > 2000:
            self.events = self.events[-2000:]
        return fresh

    def _event(self, kind, region, person, now, dwell, reason=None):
        event = dict(type=kind, region=region, person=person, at=round(now, 3),
                     dwell_s=round(max(0.0, dwell), 2))
        if reason:
            event['reason'] = reason
        return event

    # ---------- 读数 ----------
    def counts(self):
        return {region.name: sum(1 for track in self._tracks.get(region.name, {}).values() if track.inside)
                for region in self.regions}

    def total_entered(self):
        return {region.name: sum(1 for track in self._tracks.get(region.name, {}).values()
                                 if track.inside or any(
                                     event['type'] == 'enter' and event['person'] == person
                                     for event in self.events if event['region'] == region.name))
                for region in self.regions}

    def dwell(self, region_name, person):
        track = self._tracks.get(region_name, {}).get(person)
        if track is None or not track.inside:
            return None
        return round(max(0.0, track.last_seen - track.since), 2)

    def summary(self):
        counts = self.counts()
        if not counts:
            return '无 ROI'
        return ' / '.join(f'{name} {value} 人' for name, value in counts.items())

    def events_text(self, limit=5):
        lines = []
        for event in self.events[-limit:]:
            verb = '进入' if event['type'] == 'enter' else '离开'
            extra = f"（停留 {event['dwell_s']:.1f}s）" if event['type'] == 'exit' else ''
            lost = '，目标丢失' if event.get('reason') == 'lost' else ''
            lines.append(f"{event['at']:.1f}s ID{event['person']} {verb} {event['region']}{extra}{lost}")
        return lines


def people_positions(people, width=640, height=480):
    """从 keypoints 的 people 里取"代表人位置"的一点：可见髋中点，退化到肩中点。"""
    positions = {}
    for person in people or []:
        try:
            person_id = person.get('id')
            pose = person.get('pose33_model') or person.get('pose33') or []
            if person_id is None or len(pose) < 25:
                continue
            candidates = [(23, 24), (11, 12)]
            point = None
            for left, right in candidates:
                a, b = pose[left], pose[right]
                if float(a[3]) >= 0.4 and float(b[3]) >= 0.4:
                    point = ((float(a[0]) + float(b[0])) / 2.0, (float(a[1]) + float(b[1])) / 2.0)
                    break
            if point is None:
                confident = [item for item in pose if float(item[3]) >= 0.5]
                if not confident:
                    continue
                point = (sum(float(item[0]) for item in confident) / len(confident),
                         sum(float(item[1]) for item in confident) / len(confident))
            positions[person_id] = point
        except (AttributeError, IndexError, TypeError, ValueError):
            continue
    return positions
