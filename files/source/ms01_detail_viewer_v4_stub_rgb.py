"""客户版入口：实现已编译为同目录的 ms01_viewer_impl.pyc，这里只做转交。

启动器用 `python 某文件.py` 的形式调用，所以必须存在同名 .py；源码不外发，
这里不含任何业务逻辑。
"""
import importlib.util
import os
import sys


def _patch_cv_unicode() -> None:
    """让 cv2 能读写中文路径。

    Windows 版 OpenCV 的文件接口走 ANSI，路径里带中文时 imwrite 会**静默返回
    False**：预览图、深度图、手部截图全部写不出来，界面就只剩黑屏。客户又习惯
    把程序解压到中文目录，所以在入口处统一换成「先编码再落盘」的实现。
    """
    try:
        import cv2
        import numpy as np
    except Exception:
        return
    if getattr(cv2, "_ms01_unicode_patched", False):
        return

    original_imwrite = cv2.imwrite
    original_imread = cv2.imread

    def imwrite(filename, img, params=None):
        path = os.fspath(filename)
        if all(ord(ch) < 128 for ch in path):
            return original_imwrite(filename, img, params or [])
        extension = os.path.splitext(path)[1] or ".png"
        try:
            ok, buffer = cv2.imencode(extension, img, params or [])
        except Exception:
            return False
        if not ok:
            return False
        try:
            folder = os.path.dirname(path)
            if folder:
                os.makedirs(folder, exist_ok=True)
            with open(path, "wb") as handle:
                handle.write(buffer.tobytes())
            return True
        except OSError:
            return False

    def imread(filename, flags=cv2.IMREAD_COLOR):
        path = os.fspath(filename)
        if all(ord(ch) < 128 for ch in path):
            return original_imread(filename, flags)
        try:
            data = np.fromfile(path, dtype=np.uint8)
        except OSError:
            return None
        if data.size == 0:
            return None
        return cv2.imdecode(data, flags)

    cv2.imwrite = imwrite
    cv2.imread = imread
    cv2._ms01_unicode_patched = True


_patch_cv_unicode()

_here = os.path.dirname(os.path.abspath(__file__))
_IMPL = os.path.join(_here, "ms01_viewer_impl.pyc")

# 以「模块」方式加载，绝不能用 run_name="__main__"。
# 用 __main__ 时 pyc 末尾的 `if __name__ == '__main__': main()` 会立刻执行，
# 于是 entry.py 里一句 `from ms01_detail_viewer_v4 import DetailEngine`
# 就会去解析宿主进程的 sys.argv（收到 server/--provider 等参数），
# argparse 不认识这些参数 -> SystemExit(2)，客户版双击即闪退。
_spec = importlib.util.spec_from_file_location("ms01_viewer_impl", _IMPL)
_impl = importlib.util.module_from_spec(_spec)
sys.modules.setdefault("ms01_viewer_impl", _impl)
_spec.loader.exec_module(_impl)

# 转发全部公开符号，让 `import ms01_detail_viewer_v4` 与直接跑 pyc 等价，
# entry.py / server.py 取的 DetailEngine、attach_heads 等都能拿到。
globals().update({_name: _value for _name, _value in vars(_impl).items()
                  if not _name.startswith("__")})

def _default_rgb_camera() -> None:
    """双击「启动上位机.cmd」默认用 USB 彩色摄像头，而不是红外模组。

    C# 界面在 StationShell.cs 里把本机识别写死成 --native-capture --rotate 180
    （红外模组装反了要转 180）。这里在 Python 入口统一拦截：
      - --native-capture  →  --camera 0（本机实测 DSHOW 下 0 号是真摄像头）
      - --rotate 180      →  --rotate 0（彩色摄像头画面是正的，不要转）
    想临时用回红外模组：设环境变量 MS01_USE_IR=1，参数原样透传，本函数不拦截。

    只改 sys.argv，不动任何 .cs / exe，重编界面也不受影响。
    """
    if os.environ.get("MS01_USE_IR", "").strip() == "1":
        return
    argv = sys.argv[1:]
    if "--native-capture" not in argv:
        return                      # --image / --shared-frame 等场景不动
    out = []
    skip = False
    for i, a in enumerate(argv):
        if skip:
            skip = False
            continue
        if a == "--native-capture":
            continue                 # 去掉红外采集开关
        if a == "--rotate" and i + 1 < len(argv) and argv[i + 1] == "180":
            out.append("--rotate")
            out.append("0")
            skip = True
            continue
        out.append(a)
    # 摄像头索引放在最后，避免覆盖调用方可能自带的 --camera
    if "--camera" not in out:
        out.extend(["--camera", os.environ.get("MS01_CAMERA_INDEX", "0")])
    # 帧率兜底：调用方没指定手部更新频率时，用均衡档（每 2 帧跑一次手部），
    # 实测能跑满摄像头 30fps；精细档每帧跑手部只有 15~21fps。
    # 想切回精细档：设 MS01_HAND_QUALITY=1 或在启动参数里显式传 --hand-every 1。
    if ("--hand-every" not in out
            and os.environ.get("MS01_HAND_QUALITY", "").strip() != "1"):
        out.extend(["--hand-every", "2"])
    sys.argv = [sys.argv[0]] + out
    print("RGB 摄像头模式：--camera " + os.environ.get("MS01_CAMERA_INDEX", "0")
          + "（用红外请设 MS01_USE_IR=1）", flush=True)


# 模块导入时就拦截，而不是只在 __main__：
# portable_start.py 用 `from ms01_detail_viewer_v4 import main` 拿到的是
# _impl.main（转发过来的），绕过了 __main__ 分支。放在这里能保证
# 「直接运行」和「被 portable_start / entry 导入」两条路径都生效。
# 没有 --native-capture 时函数立即返回，不影响 server / --image / 回放。
_default_rgb_camera()

if __name__ == "__main__":
    _impl.main()
