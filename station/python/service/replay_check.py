"""回放会话自检：用一个命令证明录制出来的东西真的能播。

用法::

    python replay_check.py <会话目录>            # 检查一个会话
    python replay_check.py --last <sessions目录>  # 检查最新一个会话

输出是给人看的，也是交付证据：帧数、时长、平均间隔、弃帧、每帧解码是否成功、
深度是否与 IR 同尺寸、关键点里有没有人。退出码 0 表示全部通过。
"""
import argparse
import sys
from pathlib import Path

from session_recorder import SessionReader, list_sessions


def check(path, sample=0):
    lines = []
    failures = []
    with SessionReader(path) as reader:
        count = len(reader)
        manifest = reader.manifest
        times = reader.times()
        duration = times[-1] if times else 0.0
        gaps = [round(times[i + 1] - times[i], 1) for i in range(len(times) - 1)]
        lines.append(f'会话        {path}')
        lines.append(f'状态        {manifest.get("state")}  停止原因 {manifest.get("stop_reason")}')
        lines.append(f'帧数        {count}（索引 {len(reader.entries) + reader.truncated} 行，'
                     f'未完整 {reader.truncated} 行被忽略）')
        lines.append(f'时长        {duration / 1000:.1f} s   平均间隔 '
                     f'{((duration / max(1, count - 1)) if count > 1 else 0):.0f} ms')
        lines.append(f'清单计数    frames={manifest.get("frames")} dropped={manifest.get("dropped")} '
                     f'bytes={manifest.get("bytes")}')
        lines.append(f'编码        IR {manifest.get("ir_encoding")} / 深度 {manifest.get("depth_encoding")}')
        lines.append(f'推理        {manifest.get("pose_backend")} + {manifest.get("hand_backend")}'
                     f'   执行 {manifest.get("execution_provider")}')
        scale = manifest.get('depth_scale_m')
        lines.append('距离单位    ' + (f'已标定 {scale} m/单位' if scale else '未标定（深度为 SDK 原始单位）'))
        if count == 0:
            failures.append('会话里没有可回放的帧')
        with_people = 0
        checked = 0
        step = 1 if sample <= 0 or count <= sample else max(1, count // sample)
        for index in range(0, count, step):
            image = reader.ir(index)
            if image is None or image.shape != (reader.height, reader.width):
                failures.append(f'第 {index} 帧 IR 解码失败：{None if image is None else image.shape}')
                continue
            depth = reader.depth(index)
            if depth is not None and depth.shape != (reader.height, reader.width):
                failures.append(f'第 {index} 帧深度尺寸不符：{depth.shape}')
            points = reader.keypoints(index)
            if points is None:
                failures.append(f'第 {index} 帧缺关键点')
            elif len(points.get('people') or []) > 0:
                with_people += 1
            checked += 1
        lines.append(f'解码抽检    {checked} 帧（步长 {step}）全部通过' if not failures else '解码抽检    有失败')
        lines.append(f'有人帧      {with_people}/{checked}')
        if gaps:
            lines.append(f'间隔范围    {min(gaps)} ~ {max(gaps)} ms'
                         + ('（有断续，回放会如实留空）' if max(gaps) > 5 * max(1, min(gaps)) else ''))
    lines.append('结论        ' + ('通过' if not failures else '失败：' + '；'.join(failures[:6])))
    return '\n'.join(lines), not failures


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('path', type=Path, nargs='?')
    parser.add_argument('--last', type=Path, default=None, help='会话根目录，检查其中最新的一个')
    parser.add_argument('--sample', type=int, default=0, help='最多解码这么多帧，0 表示全部')
    args = parser.parse_args()
    if args.last is not None:
        found = list_sessions(args.last)
        if not found:
            print(f'没有会话：{args.last}')
            return 2
        target = Path(found[0]['path'])
    elif args.path is not None:
        target = args.path
    else:
        parser.error('需要会话目录或用 --last 指定会话根目录')
    text, ok = check(target, args.sample)
    print(text)
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
