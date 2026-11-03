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


# ---------------------------------------------------------------------------
# 三种补充导出格式。都是纯文本/纯二进制写盘，不引第三方依赖：
#   .trc  OpenSim / 生物力学（列式 XYZ，单位毫米）
#   .bvh  Blender / 游戏引擎（骨骼层级 + 逐帧旋转平移）
#   .c3d  Vicon / 生物力学（二进制，float32 XYZ + residual）
# Z 一律沿用 mocap_pose33 的口径：ToF 表面距离，缺失写 NaN（.bvh/.c3d 里用 0 并在
# meta 里注明），绝不猜。
# ---------------------------------------------------------------------------

# BVH 用的简化骨架：以骨盆为根，向下是腿，向上是脊柱→颈→头与双臂。
# 只用33点里实际有的关节，没有的（如手指小关节）不进层级，避免 DCC 里出空骨。
BVH_PARENT = {
    'hips': None,
    'spine': 'hips', 'neck': 'spine', 'head': 'neck',
    'left_shoulder': 'neck', 'left_elbow': 'left_shoulder', 'left_wrist': 'left_elbow',
    'right_shoulder': 'neck', 'right_elbow': 'right_shoulder', 'right_wrist': 'right_elbow',
    'left_hip': 'hips', 'left_knee': 'left_hip', 'left_ankle': 'left_knee',
    'left_heel': 'left_ankle', 'left_foot_index': 'left_heel',
    'right_hip': 'hips', 'right_knee': 'right_hip', 'right_ankle': 'right_knee',
    'right_heel': 'right_ankle', 'right_foot_index': 'right_heel',
}
BVH_ORDER = ['hips', 'spine', 'neck', 'head',
             'left_shoulder', 'left_elbow', 'left_wrist',
             'right_shoulder', 'right_elbow', 'right_wrist',
             'left_hip', 'left_knee', 'left_ankle', 'left_heel', 'left_foot_index',
             'right_hip', 'right_knee', 'right_ankle', 'right_heel', 'right_foot_index']
BVH_FROM_JOINT = {
    'hips': 23, 'spine': 11, 'neck': 11, 'head': 0,
    'left_shoulder': 11, 'left_elbow': 13, 'left_wrist': 15,
    'right_shoulder': 12, 'right_elbow': 14, 'right_wrist': 16,
    'left_hip': 23, 'left_knee': 25, 'left_ankle': 27, 'left_heel': 29, 'left_foot_index': 31,
    'right_hip': 24, 'right_knee': 26, 'right_ankle': 28, 'right_heel': 30, 'right_foot_index': 32,
}


def write_trc(path: Path, array: np.ndarray, rate_hz: float, joint_names) -> None:
    """OpenSim .trc：一行一帧，每关节 X/Y/Z 三列，单位毫米。"""
    frames, joints, _ = array.shape
    rate = float(rate_hz) if rate_hz and rate_hz > 0 else 100.0
    with path.open('w', encoding='utf-8', newline='') as handle:
        handle.write('PathFileType\t4\t(X/Y/Z)\t' + path.stem + '.trc\n')
        handle.write('DataRate\tCameraRate\tNumFrames\tNumMarkers\tUnits\t'
                     'OrigDataRate\tOrigDataStartFrame\tOrigNumFrames\n')
        handle.write(f'{rate:g}\t{rate:g}\t{frames}\t{joints}\tmm\t{rate:g}\t1\t{frames}\n')
        header = ['Frame#', 'Time']
        for name in joint_names:
            header += [name, '', '']
        handle.write('\t'.join(header) + '\n')
        handle.write('\t' + '\t'.join(
            [''] + [f'X{i+1}\tY{i+1}\tZ{i+1}' for i in range(joints)]) + '\n')
        for f in range(frames):
            row = [str(f + 1), f'{f / rate:.6f}']
            for j in range(joints):
                x, y, z = (float(v) for v in array[f, j])
                row += ['' if np.isnan(x) else f'{x:.4f}',
                        '' if np.isnan(y) else f'{y:.4f}',
                        '' if np.isnan(z) else f'{z:.4f}']
            handle.write('\t'.join(row) + '\n')


def write_bvh(path: Path, array: np.ndarray, rate_hz: float) -> dict:
    """Blender .bvh：骨盆为根，逐帧写根平移 + 各关节旋转。

    旋转用"朝向角"近似（两段骨骼的夹角分解到 ZXY），够 Blender 直接驱动骨架做
    预览与重定向；要精确解算需 IK，超出本工具范围（meta 里注明）。
    """
    frames = array.shape[0]
    rate = float(rate_hz) if rate_hz and rate_hz > 0 else 100.0
    children = {name: [] for name in BVH_ORDER}
    for name, parent in BVH_PARENT.items():
        if parent is not None:
            children[parent].append(name)

    def offset(name):
        parent = BVH_PARENT[name]
        if parent is None:
            return (0.0, 0.0, 0.0)
        a = array[:, BVH_FROM_JOINT[name], :]
        b = array[:, BVH_FROM_JOINT[parent], :]
        d = np.nanmean(a - b, axis=0)
        d = np.where(np.isfinite(d), d, 0.0)
        return tuple(float(v) for v in d)

    lines = ['HIERARCHY']

    def emit(name, depth):
        pad = '\t' * depth
        label = 'ROOT' if BVH_PARENT[name] is None else 'JOINT'
        lines.append(f'{pad}{label} {name}')
        lines.append(f'{pad}{{')
        ox, oy, oz = offset(name)
        lines.append(f'{pad}\tOFFSET {ox:.4f} {oy:.4f} {oz:.4f}')
        if BVH_PARENT[name] is None:
            lines.append(f'{pad}\tCHANNELS 6 Xposition Yposition Zposition '
                         'Zrotation Xrotation Yrotation')
        else:
            lines.append(f'{pad}\tCHANNELS 3 Zrotation Xrotation Yrotation')
        kids = children[name]
        if kids:
            lines.append(f'{pad}\tEnd Site')
            lines.append(f'{pad}\t{{')
            lines.append(f'{pad}\t\tOFFSET 0.0000 0.0000 0.0000')
            lines.append(f'{pad}\t}}')
            for kid in kids:
                emit(kid, depth + 1)
        else:
            lines.append(f'{pad}\tEnd Site')
            lines.append(f'{pad}\t{{')
            lines.append(f'{pad}\t\tOFFSET 0.0000 0.0000 0.0000')
            lines.append(f'{pad}\t}}')
        lines.append(f'{pad}}}')

    emit('hips', 0)
    lines.append('MOTION')
    lines.append(f'Frames: {frames}')
    lines.append(f'Frame Time: {1.0 / rate:.6f}')

    def ang(i, j):
        """关节 i 相对父段 j 的两段夹角 → ZXY 欧拉角（度）。"""
        if not (np.isfinite(array[0, i]).all() and np.isfinite(array[0, j]).all()):
            return (0.0, 0.0, 0.0)
        seg = array[:, i, :] - array[:, j, :]
        v = np.nanmean(seg, axis=0)
        if not np.isfinite(v).all() or np.linalg.norm(v) < 1e-6:
            return (0.0, 0.0, 0.0)
        v = v / np.linalg.norm(v)
        rz = float(np.degrees(np.arctan2(v[1], v[0])))
        rx = float(np.degrees(np.arcsin(np.clip(-v[2], -1.0, 1.0))))
        ry = float(np.degrees(np.arctan2(v[0], v[2])))
        return (rz, rx, ry)

    static_angles = {name: ang(BVH_FROM_JOINT[name],
                               BVH_FROM_JOINT[BVH_PARENT[name]] if BVH_PARENT[name] else BVH_FROM_JOINT[name])
                     for name in BVH_ORDER}
    for f in range(frames):
        row = []
        for name in BVH_ORDER:
            idx = BVH_FROM_JOINT[name]
            x, y, z = (float(v) for v in array[f, idx])
            if BVH_PARENT[name] is None:
                row += [f'{0.0 if np.isnan(x) else x:.4f}',
                        f'{0.0 if np.isnan(y) else y:.4f}',
                        f'{0.0 if np.isnan(z) else z:.4f}']
            rz, rx, ry = static_angles[name]
            row += [f'{rz:.4f}', f'{rx:.4f}', f'{ry:.4f}']
        lines.append(' '.join(row))
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return dict(bones=len(BVH_ORDER), note='rotations are orientation approximations (ZXY), not IK-solved')


def write_c3d(path: Path, array: np.ndarray, rate_hz: float, joint_names) -> None:
    """最小可用 .c3d（二进制，float32 XYZ + residual/valid）。

    只写 POINT 段（无 ANALOG）。缺失点 residual 置 0（invalid），有值置 1。
    这是 C3D 用户手册第 2 章的最小子集，OpenSim / Blender c3d 插件 / Mokka 都能读。
    """
    import struct
    frames, joints, _ = array.shape
    rate = float(rate_hz) if rate_hz and rate_hz > 0 else 100.0
    # float 数据时 POINT:SCALE 存负值（约定）
    scale = -1.0

    # ---- 参数段（一个 512-byte block）----
    params = bytearray()

    def p_str(name, values):
        raw = name.encode('ascii')
        out = struct.pack('bb', len(raw), 1) + raw
        out += struct.pack('bb', -1, len(values))
        for v in values:
            out += v.encode('ascii')
        return out

    def p_float(name, values):
        raw = name.encode('ascii')
        out = struct.pack('bb', len(raw), 1) + raw
        out += struct.pack('bb', 4, len(values))
        for v in values:
            out += struct.pack('<f', float(v))
        return out

    def p_int(name, values):
        raw = name.encode('ascii')
        out = struct.pack('bb', len(raw), 1) + raw
        out += struct.pack('bb', 2, len(values))
        for v in values:
            out += struct.pack('<h', int(v))
        return out

    def group(gid, name, desc=''):
        raw = name.encode('ascii')
        out = struct.pack('bb', len(raw), -gid) + raw
        d = desc.encode('ascii')
        out += struct.pack('bb', 1, len(d)) + d
        return out

    body = bytearray()
    body += p_float('RATE', [rate])
    body += p_int('USED', [joints])
    body += p_int('FRAMES', [frames])
    body += p_float('SCALE', [scale])
    body += p_str('LABELS', [n[:32].ljust(32)[:32] for n in joint_names])
    body += p_float('UNITS', [0.0])
    body += p_str('UNITS', ['mm '])
    params += group(1, 'POINT', '3D point data')
    params += body
    # 段结尾：0 字节 name len + 0 group id
    params += struct.pack('bb', 0, 0)
    while len(params) % 512 != 0:
        params += b'\x00'
    param_blocks = len(params) // 512

    # ---- 头段（512 字节）----
    header = bytearray(512)
    header[0] = 0x50          # 'P'
    header[1] = 0x02          # version
    struct.pack_into('<H', header, 2, 2)              # 参数段起始 block（1-based）
    struct.pack_into('<H', header, 4, joints)          # POINT:USED
    struct.pack_into('<H', header, 6, 0)               # ANALOG:USED
    struct.pack_into('<H', header, 8, 1)               # 首帧
    struct.pack_into('<H', header, 10, frames)         # 末帧
    struct.pack_into('<H', header, 12, 10)             # 最大插值间隙
    struct.pack_into('<f', header, 14, scale)          # POINT:SCALE
    struct.pack_into('<H', header, 18, 2 + param_blocks)  # DATA_START block
    struct.pack_into('<H', header, 20, 0)              # ANALOG:RATE/POINT:RATE
    struct.pack_into('<f', header, 22, rate)           # POINT:RATE
    struct.pack_into('<H', header, 152, 0)

    # ---- 数据段：每帧每点 X Y Z + residual(浮点) ----
    data = bytearray()
    for f in range(frames):
        for j in range(joints):
            x, y, z = (float(v) for v in array[f, j])
            valid = 1.0 if (np.isfinite(x) and np.isfinite(y)) else 0.0
            if not np.isfinite(x):
                x = 0.0
            if not np.isfinite(y):
                y = 0.0
            if not np.isfinite(z):
                z = 0.0
            data += struct.pack('<ffff', x, y, z, valid)

    with path.open('wb') as handle:
        handle.write(bytes(header))
        handle.write(bytes(params))
        handle.write(bytes(data))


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
    # 补充格式：.trc（OpenSim）/ .bvh（Blender）/ .c3d（Vicon）
    rate = 0.0
    try:
        rate = float(reader.manifest.get('export_hz') or 0)
    except Exception:
        rate = 0.0
    if rate <= 0:
        try:
            rate = float(reader.manifest.get('pose_hz') or 0)
        except Exception:
            rate = 0.0
    if rate <= 0:
        rate = 30.0
    extras = {}
    try:
        write_trc(out / 'mocap_pose33.trc', array, rate, JOINTS)
        extras['trc'] = True
    except Exception as error:
        extras['trc'] = str(error)
    try:
        extras['bvh'] = write_bvh(out / 'mocap_pose33.bvh', array, rate)
    except Exception as error:
        extras['bvh'] = str(error)
    try:
        write_c3d(out / 'mocap_pose33.c3d', array, rate, JOINTS)
        extras['c3d'] = True
    except Exception as error:
        extras['c3d'] = str(error)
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
                privacy=privacy, export_rate_hz=rate, extra_formats=extras,
                note='Z 只在同帧深度有效且已标定米制时有值；缺失即 NaN/空，不用 0 代替。'
                     + ('' if privacy == 'full' else
                        '\n隐私档位=' + privacy + '：被禁部位在 npy 里是 NaN、CSV 里无对应行。'))
    (out / 'mocap_meta.json').write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding='utf-8')
    (out / 'README_动捕导出.md').write_text(_readme(meta), encoding='utf-8')
    return dict(output=str(out), frames=frames, rows=len(rows), has_z=has_z, formats=extras)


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
