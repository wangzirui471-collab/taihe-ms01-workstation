"""Qt 上位机与采集、诊断、配置、ROI、深度探针之间的核心接口。"""

import ipaddress
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import time
from urllib.parse import urlsplit


REPO = Path(__file__).resolve().parents[2]
ARCHIVE_RUNTIME = Path(
    r"D:\CodexArchive\2026-10-22\https-github-com-ultralytics-ultralytics-https\outputs\windows_delivery\MS01_Windows_Portable"
)
TRANSIENT_CAPTURE_REASONS = frozenset({
    "device_not_found",
    "initialization_failed",
    "stream_failed",
    "stream_negotiation_failed",
    "capture_stalled",
})

# 支持 17 点 / 18 点与 26 点骨骼模型（优先选择本机存在的可用模型）
BODY_MODELS = [
    ("yolo_coco", "YOLO26n 17 点", ("app/yolo26n-pose.onnx",)),
    ("rtmpose26", "RTMPose 21 点（去脸部·含头与脚部）", ("body26",)),
    ("yolo_ir", "YOLO 红外 17 点", ("app/ir_v4.onnx",)),
    ("yolo_coco_ft", "YOLO26s 微调 17 点", ("app/yolo26s_ir_ft.onnx",)),
    ("yolo", "YOLO26s 18 点", ("app/ir18_real_fp32.onnx",)),
]
BODY_MODELS_EN = {
    "yolo_coco": "YOLO26n 17-pt",
    "rtmpose26": "RTMPose 21-pt (Head+Feet)",
    "yolo_ir": "YOLO IR 17-pt",
    "yolo_coco_ft": "YOLO26s Fine-tuned 17-pt",
    "yolo": "YOLO26s 18-pt",
}

HAND_MODELS = [
    ("rtmpose", "RTMPose 手部 21 点", ("hand21",)),
    ("yolo_thermal", "热成像手部 21 点（FreiHAND 迁移）", ("hand_thermal",)),
    ("off", "不启用手部", ()),
]
HAND_MODELS_EN = {
    "rtmpose": "RTMPose Hand 21-pt",
    "yolo_thermal": "Thermal Hand 21-pt (FreiHAND)",
    "off": "Hands Off",
}

PERF_MODES = [
    ("高帧 30fps（1.0x，独显推荐）", "1.0", 2),
    ("精细（1.0x，手部每帧）", "1.0", 1),
    ("均衡（0.75x，每 2 帧）", "0.75", 2),
    ("流畅（0.50x，每 3 帧）", "0.5", 3),
]
PERF_MODES_EN = [
    "High 30fps (1.0x, GPU)",
    "Detail (1.0x, Hand/1f)",
    "Balanced (0.75x, Hand/2f)",
    "Smooth (0.50x, Hand/3f)",
]


def read_json(path):
    try:
        result = json.loads(Path(path).read_bytes())
        return result if isinstance(result, dict) else {}
    except (OSError, ValueError):
        return {}


def file_age(path):
    try:
        return max(0.0, time.time() - Path(path).stat().st_mtime)
    except OSError:
        return float("inf")


def default_runtime_dir():
    for candidate in (REPO / "files", REPO, ARCHIVE_RUNTIME):
        if (candidate / "runtime" / "python.exe").is_file():
            return candidate
    return REPO / "files"


def default_output_dir():
    return REPO / "files" / "outputs"


def config_dir():
    return REPO / "station" / "config"


def load_station_config():
    return read_json(config_dir() / "station.json")


def load_depth_scale():
    path = config_dir() / "depth_scale.txt"
    if not path.is_file():
        return 0.0
    try:
        val = float(path.read_text(encoding="utf-8", errors="ignore").strip())
        return val if 0.0 < val < 1.0 else 0.0
    except ValueError:
        return 0.0


def training_studio_path():
    cfg = config_dir() / "training_studio.txt"
    if cfg.is_file():
        val = cfg.read_text(encoding="utf-8", errors="ignore").strip()
        if val:
            return val
    return str((REPO.parent / "MS01_Training_Studio").resolve())


def can_retry_capture(exit_code, reason, capture_state):
    """仅在临时性故障时自动退避重连。"""
    if exit_code == 11:
        return False
    if reason in TRANSIENT_CAPTURE_REASONS:
        return True
    if reason == "capture_exited":
        return capture_state == "gave_up"
    return not reason and capture_state == "gave_up"


def capture_retry_delay_ms(retries):
    """指数退避，上限 20 秒。"""
    return min(20000, 2000 * (1 << min(int(retries), 4)))


# ---- 帧率衰减看门狗 -------------------------------------------------------
# 采集进程跑久了会越来越慢：实测同一套参数冷启动 17~18 fps，连续跑 25 分钟后
# 掉到 5~6 fps，每一帧的检测器耗时从 6.5 ms 涨到 56 ms。用 tracemalloc 看，Python
# 侧 50 秒只涨 9 MB（还是稳态的两帧缓冲），而进程常驻内存 50 秒涨 100+ MB ——
# 也就是说增长发生在 onnxruntime DirectML 的原生分配器里，改 Python 代码解决不了。
# 办法是：帧率连续低于阈值就自动重开一次采集，把进程换掉。
WATCHDOG_MIN_FPS = 8.0          # 低于这个帧率算异常（冷启动实测 17 fps）
WATCHDOG_HOLD_SECONDS = 25.0    # 连续异常这么久才动手，避开开机预热和切模型
WATCHDOG_MIN_UPTIME = 90.0      # 刚启动 90 秒内不判，等模型加载和首帧稳定
WATCHDOG_MAX_RESTARTS = 3       # 一次运行最多自动重启 3 次，防止死循环


def watchdog_should_restart(fps, uptime_s, provider, slow_for_s, restarts):
    """帧率长时间异常时是否该重开采集进程。

    只在 GPU 路径上生效：CPU 回退模式本来就慢，重启也救不了。
    """
    if restarts >= WATCHDOG_MAX_RESTARTS:
        return False
    if uptime_s < WATCHDOG_MIN_UPTIME:
        return False
    if not fps or fps >= WATCHDOG_MIN_FPS:
        return False
    text = (provider or "").lower()
    if "dml" not in text and "directml" not in text and "cuda" not in text:
        return False
    return slow_for_s >= WATCHDOG_HOLD_SECONDS


def capture_failure(code, log=""):
    lower = (log or "").lower()
    codes = re.findall(r"get stream ctrl failed:\s*(-?\d+)", lower)
    if code == 3 and codes:
        return {
            "reason": "stream_negotiation_failed",
            "message": f"SDK 视频流协商失败（{codes[-1]}）。",
            "action": "确认相机型号与厂商 SDK 版本，检查 USB 连接。",
        }
    if code == 2:
        return {
            "reason": "invalid_arguments",
            "message": "采集程序不支持当前启动参数（代码 2）。",
            "action": "使用匹配的采集程序和感知台运行包。",
        }
    if code == 3 and ("[ms01] device not found" in lower or "[product] device not found" in lower):
        return {
            "reason": "device_not_found",
            "message": "未发现 MS03/MS01 USB 设备 (1D6B:0102)。",
            "action": "重新插拔数据线或更换 USB 接口后重试。",
        }
    if code == 3:
        return {
            "reason": "initialization_failed",
            "message": f"相机初始化失败（代码 {code}）。",
            "action": "检查 USB 连接、驱动及是否被其它程序占用。",
        }
    if code == 4:
        return {
            "reason": "stream_failed",
            "message": "无法启动红外视频流（代码 4）。",
            "action": "关闭其它占用相机的软件后重试。",
        }
    if code == 5:
        return {
            "reason": "frame_write_failed",
            "message": "无法写入采集帧（代码 5）。",
            "action": "请确认输出目录可写。",
        }
    return {
        "reason": "capture_exited",
        "message": f"采集退出（代码 {code}）。",
        "action": "查看运行日志了解详情。",
    }


def native_diagnostic(folder):
    try:
        with (Path(folder) / "native_capture.log").open("rb") as log:
            log.seek(max(0, log.seek(0, os.SEEK_END) - 16384))
            tail = log.read().decode("utf-8", "replace")
    except OSError:
        return "", ""
    names = re.findall(r'product="([^"\r\n]+)"', tail)
    current_attempt = tail.split("NATIVE_LIVE_STARTED")[-1]
    codes = re.findall(r"get stream ctrl failed:\s*(-?\d+)", current_attempt)
    error = ""
    if codes:
        error = f"SDK 视频流协商失败（{codes[-1]}）"
    elif "device not found (VID=" in current_attempt:
        error = "SDK 当前找不到 USB 设备"
    return names[-1] if names else "", error


_DEV_CACHE_TS = 0.0
_DEV_CACHE_DATA = None


def ms01_devices(force=False):
    """查询当前接入系统的红外相机 USB 设备（VID_1D6B&PID_0102），默认带 2 秒轻量缓存。"""
    global _DEV_CACHE_TS, _DEV_CACHE_DATA
    if os.name != "nt":
        return []
    now = time.monotonic()
    if not force and _DEV_CACHE_DATA is not None and (now - _DEV_CACHE_TS) < 2.0:
        return list(_DEV_CACHE_DATA)
    cmd = [
        "powershell",
        "-NoProfile",
        "-Command",
        "Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue | "
        "Where-Object { $_.InstanceId -like '*VID_1D6B&PID_0102*' } | "
        "ForEach-Object { \"$($_.FriendlyName) [$($_.Status)] ($($_.InstanceId))\" }",
    ]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=4, creationflags=flags)
        lines = [line.strip() for line in (res.stdout or "").splitlines() if line.strip() and "PSSecurityException" not in line]
        result = [line for line in lines if "VID_1D6B" in line.upper()]
        _DEV_CACHE_TS = now
        _DEV_CACHE_DATA = list(result)
        return result
    except (OSError, subprocess.SubprocessError):
        return list(_DEV_CACHE_DATA or [])


def selectable_devices(lang="zh", force=False):
    """将 USB 枚举结果整理为用户可直接下拉选择的相机条目，过滤重复复合父节点。"""
    raw = ms01_devices(force=force)
    if not raw:
        return []
    cams = [line for line in raw if "USB COMPOSITE DEVICE" not in line.upper()]
    chosen = cams or raw
    en = lang == "en"
    items = []
    for idx, line in enumerate(chosen, 1):
        status = ("Online" if "[OK]" in line.upper() else "Detected") if en else ("在线" if "[OK]" in line.upper() else "已识别")
        iface = " · Interface 0" if "Interface 0" in line else ""
        label = f"TH-MS03 IR Camera #{idx} · {status}{iface}" if en else f"TH-MS03 红外相机 #{idx} · {status}{iface}"
        items.append((label, line))
    return items


def resolve_body26_dir(runtime_dir):
    for cand in (Path(runtime_dir) / "app" / "body26-models", REPO / "station" / "models" / "body26-models"):
        if (cand / "det" / "model.onnx").is_file() and (cand / "pose" / "model.onnx").is_file():
            return cand
    return None


def check_model_ready(runtime_dir, rel_paths):
    base = Path(runtime_dir)
    if not rel_paths:
        return True
    if rel_paths == ("body26",):
        return resolve_body26_dir(base) is not None
    if rel_paths == ("hand_thermal",):
        return (base / "app" / "hand_thermal.onnx").is_file()
    if rel_paths == ("hand21",):
        # 兼容 app/hand21-models/det+pose 与 rtmdet/rtmpose 嵌套 end2end.onnx
        hand_root = base / "app" / "hand21-models"
        if not hand_root.is_dir():
            return False
        if (hand_root / "det" / "model.onnx").is_file() and (hand_root / "pose" / "model.onnx").is_file():
            return True
        onnx_files = list(hand_root.rglob("*.onnx"))
        return len(onnx_files) >= 2
    return all((base / rel.replace("/", os.sep)).is_file() for rel in rel_paths)


def lan_origin(value):
    url = urlsplit(value.strip())
    if url.scheme not in ("http", "https") or url.path not in ("", "/") or url.username is not None or url.query or url.fragment:
        raise ValueError("GPU 地址请填写局域网 HTTP 或 HTTPS 地址")
    if url.hostname != "localhost":
        host = ipaddress.ip_address(url.hostname or "")
        if not any(
            host in ipaddress.ip_network(net)
            for net in (
                "10.0.0.0/8",
                "172.16.0.0/12",
                "192.168.0.0/16",
                "169.254.0.0/16",
                "127.0.0.0/8",
                "::1/128",
                "fc00::/7",
                "fe80::/10",
            )
        ):
            raise ValueError("GPU 地址必须位于本机或局域网")
    if url.port == 0:
        raise ValueError("GPU 服务端口无效")
    return url.geturl().rstrip("/")


def body_model_args(runtime_dir, model_key):
    app = Path(runtime_dir) / "app"
    if model_key == "rtmpose26":
        model_dir = resolve_body26_dir(runtime_dir) or (REPO / "station" / "models" / "body26-models")
        return ["--pose-backend", "rtmpose26", "--pose-model", str(model_dir)]
    mapping = {
        "yolo": "ir18_real_fp32.onnx",
        "yolo_ir": "ir_v4.onnx",
        "yolo_coco": "yolo26n-pose.onnx",
        "yolo_coco_ft": "yolo26s_ir_ft.onnx",
    }
    name = mapping.get(model_key, "yolo26n-pose.onnx")
    return ["--pose-backend", "yolo", "--pose-model", str(app / name)]


def worker_command(
    runtime,
    mode,
    output,
    fps,
    provider,
    remote,
    token,
    body_key="yolo_coco",
    hand_key="rtmpose",
    perf_index=1,
    pose_conf=0.30,
    rotate=180,
):
    runtime = Path(runtime)
    output = Path(output)
    app = runtime / "app"
    python = runtime / "runtime" / "python.exe"
    entry = REPO / "station/python/ms01_detail_viewer_v4.py" if mode == "local" else REPO / "station/python/service/entry.py"
    if not entry.is_file():
        entry = app / "thview_station/entry.py"
    required = [python, entry]
    if mode != "server":
        required.append(app / "windows_capture/ms01_capture_win.exe")
    missing = next((p for p in required if not p.is_file()), None)
    if missing:
        raise ValueError(f"缺少运行文件 {missing}")
    env = {"PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    if mode == "local":
        scale, hand_every = PERF_MODES[max(0, min(perf_index, len(PERF_MODES) - 1))][1:]
        argv = [
            "-u",
            str(entry),
            "--native-capture",
            "--headless",
            "--rotate",
            str(rotate),
            "--hand-budget",
            "2",
            "--pose-conf",
            f"{pose_conf:.2f}",
            "--pose-tracking",
            "0.3",
            "--keep-seconds",
            "10",
            "--pose-scale",
            str(scale),
            "--hand-every",
            str(hand_every),
            "--hand-hits",
            "1",
            "--hold-ms",
            "300",
            "--preview-fps",
            "30",
            "--export-hz",
            "30",
            "--raw-preview",
            "--depth-preview",
            "--stop-file",
            str(output / "stop.request"),
            "--output-dir",
            str(output),
        ]
        argv.extend(body_model_args(runtime, body_key))
        if hand_key == "off":
            argv.append("--no-hands")
        elif hand_key == "yolo_thermal":
            argv.extend(["--hand-backend", "yolo_thermal"])
        else:
            argv.extend(["--hand-backend", "rtmpose"])
        if fps:
            argv.extend(["--camera-fps", str(fps)])
        libraries = (
            REPO / "station/python",
            REPO / "station/python/service",
            app,
            app / "pose-win-deps",
            app / "hand21-deps",
            app / "thview_station",
        )
        env.update(
            PYTHONPATH=os.pathsep.join(str(p) for p in libraries if p.exists()),
            MS01_ASSET_ROOT=str(app),
            MPLCONFIGDIR=str(output / "mpl-cache"),
            MS01_EXECUTION_PROVIDER=provider,
            MS01_GPU_DEPS=str(runtime.parent / "gpu-deps"),
        )
    else:
        if len(token) < 24:
            raise ValueError("请输入至少 24 个字符的配对码")
        env["MS01_PAIR_TOKEN"] = token
        argv = ["-I", "-u", str(entry), mode, "--out", str(output)]
        if mode == "server":
            argv.extend(["--provider", provider, "--bind", "0.0.0.0", "--port", "8890"])
        else:
            argv.extend(
                [
                    "--remote",
                    lan_origin(remote),
                    "--session",
                    output.name,
                    "--rotate",
                    str(rotate),
                ]
            )
            if fps:
                argv.extend(["--camera-fps", str(fps)])
    return str(python), argv, env


def mmap_frame(path, previous):
    """读取共享内存预览帧，跳过写入到一半的帧。"""
    try:
        with Path(path).open("rb") as file:
            header = file.read(40)
            if len(header) < 40:
                return None
            magic, width, height, channels, length = struct.unpack_from("<IIIII", header)
            version = struct.unpack_from("<Q", header, 24)[0]
            stride = width * channels
            if (
                magic != 0x5650534D
                or width not in (640, 1280)
                or height != 480
                or channels != 3
                or length != stride * height
                or not version
                or version % 2
                or version == previous
            ):
                return None
            payload = file.read(length)
            file.seek(24)
            if len(payload) == length and version == struct.unpack("<Q", file.read(8))[0]:
                return width, height, stride, version, payload
    except (OSError, struct.error):
        pass
    return None


def probe_depth_raw(path, nx, ny, depth_scale_m=0.0, lang="zh"):
    """读取 latest_depth16.raw 中指定归一化坐标的原始深度与换算文本。"""
    raw_path = Path(path)
    if not raw_path.is_file():
        return None
    try:
        data = raw_path.read_bytes()
    except OSError:
        return None
    if len(data) < 640 * 480 * 2:
        return None
    w = 640
    h = len(data) // (2 * w)
    x = max(0, min(w - 1, int(nx * w)))
    y = max(0, min(h - 1, int(ny * h)))
    offset = (y * w + x) * 2
    value = struct.unpack_from("<H", data, offset)[0]
    en = lang == "en"
    if value == 0:
        return "Depth: Invalid" if en else "深度：无效点"
    if depth_scale_m > 0:
        return f"Depth {value} -> {value * depth_scale_m:.2f} m" if en else f"深度 {value} → {value * depth_scale_m:.2f} m"
    return f"Depth {value} raw (~{value * 0.001:.2f} m*)" if en else f"深度 {value} 单位（≈{value * 0.001:.2f} m*）"


def roi_path():
    return config_dir() / "roi.json"


def load_roi_config():
    data = read_json(roi_path())
    regions = data.get("regions") if isinstance(data.get("regions"), list) else []
    raw_min = data.get("min_frames")
    raw_grace = data.get("grace_seconds")
    try:
        min_frames = 2 if raw_min is None else int(raw_min)
    except (TypeError, ValueError):
        min_frames = 2
    try:
        grace_seconds = 1.5 if raw_grace is None else float(raw_grace)
    except (TypeError, ValueError):
        grace_seconds = 1.5
    return {
        "regions": regions,
        "min_frames": max(1, min(10, min_frames)),
        "grace_seconds": max(0.0, min(5.0, grace_seconds)),
    }


def save_roi_config(regions, min_frames=2, grace_seconds=1.5):
    target = roi_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "regions": [
            {
                "name": r.get("name", f"ROI {i + 1}"),
                "points": [[round(float(p[0]), 4), round(float(p[1]), 4)] for p in r.get("points", [])],
            }
            for i, r in enumerate(regions)
        ],
        "min_frames": int(min_frames),
        "grace_seconds": float(grace_seconds),
    }
    target.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
