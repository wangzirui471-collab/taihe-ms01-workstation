# -*- coding: utf-8 -*-
"""
骨架检测实时监视器
------------------
直连乒乓桥接（默认 8770），把每一帧的检测结果用人话打出来。
用途：站到相机前，看数字有没有变化，从而判断"人在不在画面里、位置对不对"。

用法：
    pose_watch.py               # 默认端口 8770
    pose_watch.py --port 8770
"""
import sys
import os
import json
import time
import socket
import base64
from pose_pingpong import read_frame

PORT = 8770
for i, a in enumerate(sys.argv):
    if a in ("--port", "-p") and i + 1 < len(sys.argv):
        PORT = int(sys.argv[i + 1])

try:
    sys.stdout.reconfigure(encoding="gbk", errors="replace")
except Exception:
    pass

BAR = "─" * 62


def ws_connect(port, timeout=6.0):
    s = socket.create_connection(("127.0.0.1", port), timeout=timeout)
    key = base64.b64encode(os.urandom(16)).decode()
    req = (
        "GET / HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n"
        "Upgrade: websocket\r\nConnection: Upgrade\r\n"
        "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n" % (port, key)
    )
    s.sendall(req.encode())
    head = b""
    while b"\r\n\r\n" not in head:
        chunk = s.recv(1024)
        if not chunk:
            raise RuntimeError("握手无响应")
        head += chunk
    if b"101" not in head.split(b"\r\n")[0]:
        s.close()
        raise RuntimeError("握手失败: " + head.split(b"\r\n")[0].decode("latin1", "replace"))
    return s, bytearray(head.split(b"\r\n\r\n", 1)[1])


def read_msg(sock, pending):
    opcode, data = read_frame(sock, pending, max_length=1024 * 1024)
    return None if opcode == 8 else data.decode("utf-8", "replace")


def analyze(people):
    """返回 (人数, 最大人形描述, 是否像真人)"""
    if not people:
        return 0, None, False
    best = None
    for p in people:
        kp = p.get("pose33") or p.get("pose17") or []
        pts = [(q[0], q[1]) for q in kp if q and len(q) >= 3 and (q[0] or q[1])]
        if len(pts) < 4:
            continue
        xs = [x for x, _ in pts]
        ys = [y for _, y in pts]
        w = max(xs) - min(xs)
        h = max(ys) - min(ys)
        area = w * h
        cx = (max(xs) + min(xs)) / 2
        cy = (max(ys) + min(ys)) / 2
        cand = dict(pid=p.get("id"), n=len(pts), total=len(kp), w=w, h=h, area=area,
                    cx=cx, cy=cy, minx=min(xs), maxx=max(xs),
                    miny=min(ys), maxy=max(ys))
        if best is None or cand["area"] > best["area"]:
            best = cand
    if best is None:
        return len(people), None, False
    # 真人判据：人形高度够大，且横向不至于太窄
    is_human = best["h"] >= 0.38 and best["w"] >= 0.10 and best["area"] >= 0.055
    return len(people), best, is_human


def where(cx, cy):
    hx = "左侧" if cx < 0.34 else ("中间" if cx < 0.67 else "右侧")
    hy = "上" if cy < 0.34 else ("中" if cy < 0.67 else "下")
    return hx + hy


def main():
    print(BAR)
    print("  MS01 骨架检测实时监视   端口 %d" % PORT)
    print(BAR)
    print("  站到相机正前方 1.5~2.5 米，确保画面里能看到自己的上半身。")
    print("  下面这行会随检测结果变化，按 Ctrl+C 退出。")
    print("")

    sock = None
    last_ctr = None
    motion = 0.0
    human_since = 0.0
    no_human_since = 0.0
    frames = 0
    t0 = time.time()

    try:
        while True:
            if sock is None:
                try:
                    sock, pending = ws_connect(PORT)
                    print("  [已连上桥接 127.0.0.1:%d]" % PORT)
                except Exception as e:
                    print("\n  [连不上桥接 127.0.0.1:%d] %s" % (PORT, e))
                    print("  → 说明乒乓的骨骼转发服务没起来，或已退出。")
                    print("  → 请重新点感知台左侧的「乒乓」，或双击 start_pingpong.cmd。\n")
                    time.sleep(2)
                    continue

            try:
                txt = read_msg(sock, pending)
            except (OSError, ValueError):
                txt = None

            if txt is None:
                print("\n  [桥接断开了，3 秒后重连...]")
                try:
                    sock.close()
                except Exception:
                    pass
                sock = None
                time.sleep(3)
                continue

            try:
                j = json.loads(txt)
            except Exception:
                continue

            frames += 1
            n, best, is_human = analyze(j.get("people") or [])

            # 运动量：与上一帧中心点比较
            if best:
                c = (best["cx"], best["cy"])
                if last_ctr is not None:
                    motion = ((c[0] - last_ctr[0]) ** 2 + (c[1] - last_ctr[1]) ** 2) ** 0.5
                last_ctr = c
            else:
                motion = 0.0
                last_ctr = None

            now = time.time()
            if is_human:
                human_since = human_since or now
                no_human_since = 0.0
            else:
                no_human_since = no_human_since or now
                human_since = 0.0

            el = max(0.1, now - t0)
            fps = frames / el
            ts = time.strftime("%H:%M:%S")

            if j.get("stale"):
                line = "  %s  %s" % (ts, "等待骨骼输出" if j.get("bridge_state") == "waiting" else "骨骼输出已停更")
            elif best is None:
                line = "  %s  无人     帧率%.0f/s" % (ts, fps)
            elif is_human:
                line = ("  %s  检测到人  关键点%2d/%d  %s  身高%.0f%%宽%.0f%%  移动%.1f%%  帧率%.0f/s"
                        % (ts, best["n"], best["total"], where(best["cx"], best["cy"]),
                           best["h"] * 100, best["w"] * 100, motion * 100, fps))
            else:
                line = ("  %s  小目标   %2d点   %s  高%.0f%%宽%.0f%%（像椅子/静物）  帧率%.0f/s"
                        % (ts, best["n"], where(best["cx"], best["cy"]),
                           best["h"] * 100, best["w"] * 100, fps))

            sys.stdout.write("\r" + line.ljust(78))
            sys.stdout.flush()

            # 结论行
            if j.get("stale"):
                verdict = "  >>> 桥接在线，等待采集端继续写骨骼帧 <<<"
            elif is_human and now - human_since > 0.6:
                verdict = "  >>> 已检测到你，可以开始玩了 <<<"
            elif best is None:
                verdict = "  >>> 画面里没有人。请站到相机正前方 1.5~2.5 米，上半身完整入镜 <<<"
            else:
                verdict = "  >>> 只看到小目标（多半是椅子等静物）。请走进画面，让人形占画面高度 40% 以上 <<<"
            sys.stdout.write("\n" + verdict.ljust(78))
            sys.stdout.flush()

    except KeyboardInterrupt:
        print("\n\n  已退出。")
    finally:
        if sock:
            try:
                sock.close()
            except Exception:
                pass


if __name__ == "__main__":
    main()
