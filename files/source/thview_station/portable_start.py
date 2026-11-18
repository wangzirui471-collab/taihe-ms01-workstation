"""Default double-click starts actual local skeleton recognition, with no LAN setup."""
import os,sys,traceback
from pathlib import Path
STATION=Path(__file__).resolve().parent;APP=STATION.parent;BASE=APP.parent
sys.path[:0]=[str(STATION),str(APP),str(APP/'pose-win-deps'),str(APP/'hand21-deps')]


def probe_onnx_body_ms():
    """Median cost of detector + pose on the selected provider.

    A blank frame makes RtmwBody skip pose inference entirely (no admitted box),
    which measured a misleadingly fast 264 ms. This forces one box so both stages
    run, matching a real frame with one person.
    """
    import time
    import numpy as np
    from gpu_body import RtmwBody, body_ir
    body = RtmwBody(max_people=4, required_hits=1)
    image = body_ir(np.full((480, 640), 3000, dtype=np.uint16))
    tensor, _ = body.det.preprocess(image)
    times = []
    for _ in range(3):
        started = time.perf_counter()
        body.det.inference(tensor)
        body.pose(image, bboxes=[[120, 120, 360, 520]])
        times.append((time.perf_counter() - started) * 1000)
    return sorted(times)[1]


def resolve_body_backend(requested, provider='CPUExecutionProvider'):
    """GPU-first body when it keeps up; MediaPipe otherwise.

    Auto no longer means "always mediapipe" nor "any GPU means ONNX": the ONNX
    body is measured first (581.8 ms on DirectML here vs 204.4 ms for MediaPipe,
    with a 500 ms display window), so a GPU that cannot keep up degrades to the
    validated MediaPipe pipeline instead of showing nothing.
    """
    if requested not in (None, '', 'auto'):
        return requested
    if provider == 'CPUExecutionProvider':
        return 'mediapipe'
    try:
        return decide_body_backend(True, probe_onnx_body_ms())
    except Exception:
        # Probe failed on a GPU machine: keep the GPU (YOLO body), never silently
        # hand the body back to MediaPipe on the CPU.
        return 'yolo' if provider != 'CPUExecutionProvider' else 'mediapipe'


BODY_BUDGET_MS = 300.0


def decide_body_backend(has_gpu, body_ms, budget=BODY_BUDGET_MS):
    """GPU-only body selection: never drop to MediaPipe (CPU) on a GPU machine.

    RTMW on DirectML measured 581.8 ms here, above the 500 ms display window,
    while the shipped 17-point YOLO body runs in about 9 ms on the same device.
    So a GPU that cannot carry RTMW gets YOLO-on-GPU, not MediaPipe-on-CPU.
    """
    if has_gpu and body_ms is not None and body_ms <= budget:
        return 'rtmw'
    if has_gpu:
        return 'yolo'
    return 'mediapipe'


def viewer_options(provider,extra):
    gpu=provider!='CPUExecutionProvider'
    # 默认用 USB 彩色摄像头：不动红外模组（--native-capture）。
    # RGB 摄像头画面是正的，所以 --rotate 0；红外模组装反了才用 180。
    # 想用回红外：设 MS01_USE_IR=1；换摄像头编号：设 MS01_CAMERA_INDEX=N。
    import os as _os
    use_ir=_os.environ.get('MS01_USE_IR','').strip()=='1'
    # 手部预算与更新频率：实测本机摄像头物理上限 30fps，
    # 精细档（hand-budget 8 + 每帧手部）只有 15~21fps；
    # 均衡档（budget 4 + 每 2 帧手部）能跑满 30fps，检测质量几乎不掉。
    # 想要极致手部精度：设 MS01_HAND_QUALITY=1 切回精细档。
    hq=_os.environ.get('MS01_HAND_QUALITY','').strip()=='1'
    hand_budget=('8' if gpu else '2') if hq else ('4' if gpu else '2')
    hand_every='1' if hq else '2'
    options=['--hand-backend','rtmpose','--hand-budget',hand_budget,
             '--hand-every',hand_every,
             '--pose-backend','auto',
             '--rotate','180' if use_ir else '0',
             '--depth-scale-m','0.001','--preview-fps','30']  # 不加 --fusion：实测它把帧率从 30 拖到 20
    if '--image' not in extra and '--shared-frame' not in extra:
        if use_ir:
            options.append('--native-capture')
        else:
            options.extend(['--camera',_os.environ.get('MS01_CAMERA_INDEX','0')])
    return options+list(extra)


def local_provider(available,cpu=False):
    from gpu_runtime import choose_provider
    if not cpu and any(p in available for p in ('CUDAExecutionProvider','DmlExecutionProvider')):
        return choose_provider(available,'auto')
    return choose_provider(available,'cpu-test')


def main():
    extra=sys.argv[1:];cpu='--cpu' in extra
    if cpu:extra.remove('--cpu')
    from gpu_runtime import load_gpu_dependencies,GpuInitializationError
    scopes=None if cpu else load_gpu_dependencies(BASE)
    import onnxruntime as ort
    provider=local_provider(ort.get_available_providers(),cpu=cpu)
    if provider=='CPUExecutionProvider' and not cpu:
        # GPU present but no GPU provider: this used to start the CPU pipeline
        # silently. Refuse, because the operator requirement is GPU-or-nothing.
        from gpu_policy import gpu_hardware, allow_cpu_override
        devices=gpu_hardware()
        if devices and not allow_cpu_override():
            print('GPU_POLICY_ABORT GPU detected ('+'; '.join(devices)+
                  ') but no CUDA/DirectML provider is available. Install gpu-deps or set '
                  'MS01_ALLOW_CPU=1 for a deliberate CPU run.',flush=True)
            raise SystemExit(3)
    os.environ['MS01_EXECUTION_PROVIDER']='cpu-test' if provider=='CPUExecutionProvider' else ('cuda' if provider=='CUDAExecutionProvider' else 'directml')
    out=BASE/'outputs/local_recognition';out.mkdir(parents=True,exist_ok=True)
    if provider!='CPUExecutionProvider':os.environ['MS01_PROFILE_DIR']=str(out/'gpu_profiles')
    else:os.environ.pop('MS01_PROFILE_DIR',None)
    print('Recognition mode: '+provider+'; Body33 + Hand21; no LAN service required',flush=True)
    from ms01_detail_viewer_v4 import main as viewer
    sys.argv=[sys.argv[0],*viewer_options(provider,extra),'--output-dir',str(out)]
    try:viewer()
    except GpuInitializationError as error:
        if cpu or provider=='CPUExecutionProvider':raise
        if os.environ.get('MS01_ALLOW_CPU','').strip()=='1':
            import subprocess
            print('GPU unavailable; MS01_ALLOW_CPU=1, retrying CPU recognition: '+str(error),flush=True)
            raise SystemExit(subprocess.call([sys.executable,'-I','-u',str(Path(__file__).resolve()),'--cpu',*extra]))
        print('GPU_POLICY_ABORT '+str(error),flush=True)
        raise SystemExit(3)


if __name__=='__main__':
    try:main()
    except Exception:
        traceback.print_exc();raise SystemExit(1)
