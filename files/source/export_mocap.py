"""把一个录制会话导出成"动捕数据"（Blender / FreeMoCap 可读）。

为什么要有这个脚本：
- 界面里的"导出本帧数据"只导当前这一帧的 2D 表；做动捕/动画要的是**整段连续序列 + 3D**。
- FreeMoCap 是整套 AGPL 应用，不往包里塞；这里只做**数据可读**：
  输出自带 meta（单位、轴、关节名），任何 DCC 写 10 行脚本就能读，不需要它的代码。

输出（默认写到 <会话目录>/mocap_export/）：
- mocap_pose33.npy      float32, shape (F, 33, 3)，单位 **毫米**，轴：+X 右、+Y 下、+Z 前（相机坐标系）
- mocap_pose33.csv      frame,time_ms,joint_id,joint_name,x_mm,y_mm,z_mm,confidence
- mocap_meta.json       尺寸/单位/轴/关节名/帧数/是否有真实深度
- README_动捕导出.md    怎么导进 Blender

诚实口径：
- Z 来自**同帧 ToF 深度**（surface range），不是模型猜的；没有深度或没标定米制时，z 写空值并在 meta 里标记
  `"z_source": "none"`，绝不拿 0 冒充。
- X/Y 是把归一化关键点乘画面尺寸得到的像素坐标，再按 1 px ≈ 1 mm 的**名义比例**写进毫米列——
  这个比例只对"远处平面"近似成立，meta 里写明 `"xy_scale": "pixel_as_mm_nominal"`，不要当成真实空间尺度。
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

import numpy as np

JOINTS = [
    'nose', 'left_eye_inner', 'left_eye', 'left_eye_outer', 'right_eye_inner', 'right_eye',
    'right_eye_outer', 'left_ear', 'right_ear', 'mouth_left', 'mouth_right', 'left_shoulder',
    'right_shoulder', 'left_elbow', 'right_elbow', 'left_wrist', 'right_wrist', 'left_pinky',
    'right_pinky', 'left_index', 'right_index', 'left_thumb', 'right_thumb', 'left_hip',
    'right_hip', 'left_knee', 'right_knee', 'left_ankle', 'right_ankle', 'left_heel',
    'right_heel', 'left_foot_index', 'right_foot_index',
]


def _z_millimetres(entry, scale_m):
    """range33 的单条记录 → 毫米。

    关键点：`meters` 是后端**已经换算好的米制值**（有标定时才会有），有就直接用，
    不能再乘一次 scale；只有它缺失时才用 raw*scale 兜底。之前写成"没 scale 就返回
    None"，把已经算好的米制值丢掉了。
    """
    if not isinstance(entry, dict):
        return None
    value = entry.get('meters')
    if value is not None:
        try:
            return float(value) * 1000.0
        except (TypeError, ValueError):
            return None
    raw = entry.get('value', entry.get('raw'))
    if raw is None or not scale_m:
        return None
    try:
        return float(raw) * float(scale_m) * 1000.0
    except (TypeError, ValueError):
        return None


def export(session_dir: Path, output_dir: Path = None) -> dict:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from session_recorder import SessionReader

    reader = SessionReader(session_dir)
    out = Path(output_dir) if output_dir else Path(session_dir) / 'mocap_export'
    out.mkdir(parents=True, exist_ok=True)
    scale_m = reader.manifest.get('depth_scale_m') or reader.manifest.get('sdk_depth_scale_m')
    frames = len(reader)
    # 隐私档位：录制时后端已按档位过滤过一遍（body 档的 0-10 号点被清零、hands 档没有 people）。
    # 这里再挡一道，保证导出文件里也不会出现被禁的部位 —— 导出常常是要发出去的，
    # 是最后一道关卡。旧会话没有 privacy 字段时按 full 处理（行为不变）。
    privacy = 'full'
    try:
        privacy = reader.privacy()
    except Exception:
        privacy = 'full'
    if privacy not in ('full', 'body', 'hands', 'skeleton'):
        privacy = 'full'
    FACE_JOINTS = set(range(11)) if privacy == 'body' else set()
    array = np.full((frames, 33, 3), np.nan, dtype=np.float32)
    rows = []
    has_z = False
    try:
        for index in range(frames):
            keypoints = reader.keypoints(index) or {}
            people = keypoints.get('people') or []
            if not people:
                continue
            person = people[0]
            pose = person.get('pose33') or []
            ranges = person.get('range33') or []
            for joint in range(min(33, len(pose))):
                if joint in FACE_JOINTS:
                    continue
                point = pose[joint]
                if not point or len(point) < 2:
                    continue
                x_norm, y_norm = float(point[0]), float(point[1])
                conf = float(point[3]) if len(point) > 3 else 0.0
                x_mm = x_norm * reader.width
                y_mm = y_norm * reader.height
                z_mm = None
                if joint < len(ranges):
                    z_mm = _z_millimetres(ranges[joint], scale_m)
                    if z_mm is not None:
                        array[index, joint, 2] = z_mm
                        has_z = True
                array[index, joint, 0] = x_mm
                array[index, joint, 1] = y_mm
                rows.append(dict(frame=index, time_ms=reader.timestamp_ms(index), joint_id=joint,
                                 joint_name=JOINTS[joint],
                                 x_mm=round(x_mm, 2), y_mm=round(y_mm, 2),
                                 z_mm='' if z_mm is None else round(z_mm, 2),
                                 confidence=round(conf, 4)))
    finally:
        reader.close()

    np.save(out / 'mocap_pose33.npy', array)
    with (out / 'mocap_pose33.csv').open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()) if rows else
                                ['frame', 'time_ms', 'joint_id', 'joint_name', 'x_mm', 'y_mm', 'z_mm', 'confidence'])
        writer.writeheader()
        writer.writerows(rows)

    meta = dict(source='MS01 ToF IR + depth', session=str(Path(session_dir).name),
                frames=frames, joints=33, joint_names=JOINTS,
                units='millimetre', axes='+X right, +Y down, +Z forward (camera frame)',
                xy_scale='pixel_as_mm_nominal',
                z_source='tof_surface_range' if has_z else 'none',
                depth_scale_m=scale_m, filled_joint_rows=len(rows),
                privacy=privacy,
                note='Z 只在同帧深度有效且已标定米制时有值；缺失即 NaN/空，不用 0 代替。'
                     + ('' if privacy == 'full' else
                        '\n隐私档位=' + privacy + '：被禁部位在 npy 里是 NaN、CSV 里无对应行。'))
    (out / 'mocap_meta.json').write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding='utf-8')
    (out / 'README_动捕导出.md').write_text(_readme(meta), encoding='utf-8')
    return dict(output=str(out), frames=frames, rows=len(rows), has_z=has_z)


def _readme(meta) -> str:
    return f"""# 动捕数据导出说明

- 会话：`{meta['session']}`，共 {meta['frames']} 帧，33 关节
- 单位：毫米；轴：{meta['axes']}
- Z 来源：`{meta['z_source']}`（`tof_surface_range` = 同帧 ToF 表面距离，不是模型猜的）

## 文件

| 文件 | 内容 |
|---|---|
| `mocap_pose33.npy` | `(帧, 33, 3)` float32，缺失点为 NaN |
| `mocap_pose33.csv` | 逐行 `frame,time_ms,joint_id,joint_name,x_mm,y_mm,z_mm,confidence` |
| `mocap_meta.json` | 单位/轴/关节名/深度是否可用 |

## 导进 Blender（10 行，不依赖任何插件）

```python
import numpy as np, bpy
data = np.load(r"{meta['session']}\\mocap_export\\mocap_pose33.npy")  # (F,33,3) mm
for f in range(data.shape[0]):
    for j in range(33):
        x, y, z = data[f, j]
        if np.isnan(x):
            continue
        bpy.ops.mesh.primitive_uv_sphere_add(radius=8, location=(x/1000, z/1000, -y/1000)))
        bpy.context.object.name = f"J{{j}}_F{{f}}"
```

坐标系换算：本文件 +Y 向下、+Z 向前；Blender 是 +Z 向上，所以 `(x, z, -y)`。

## 不要误解

- `x_mm/y_mm` 是**像素当毫米**的名义值（`{meta['xy_scale']}`），只对远处平面近似成立；
  真实空间尺度请看 Z（ToF 深度），或接入内参做反投影。
- 没有 `depth_scale_m` 时 Z 全空，文件里不会出现 0。
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('session', type=Path, help='会话目录（含 session.json 与 frames.jsonl）')
    parser.add_argument('--out', type=Path, default=None, help='输出目录，默认 <session>/mocap_export')
    args = parser.parse_args()
    try:
        result = export(args.session, args.out)
    except Exception as error:                      # 明确失败，不写半截文件
        print('EXPORT_FAILED ' + str(error), flush=True)
        return 1
    print('EXPORT_OK ' + json.dumps(result, ensure_ascii=False), flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
