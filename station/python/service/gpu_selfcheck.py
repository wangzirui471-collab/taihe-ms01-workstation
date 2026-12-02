"""Isolated GPU startup proof.

DirectML can fault inside a model warmup on some drivers. Running that warmup
in a throwaway process means the station keeps its window and falls back to
"unverified" instead of dying with an access violation.
"""
import json
import os
import sys
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent.parent
for folder in (APP_ROOT / 'pose-win-deps', APP_ROOT / 'hand21-deps', APP_ROOT, Path(__file__).resolve().parent):
    if folder.is_dir() and str(folder) not in sys.path:
        sys.path.insert(0, str(folder))


def main(argv):
    output = Path(argv[1])
    choice = argv[2]
    body_onnx = None
    body_rtmw = False
    rest = argv[3:]
    for index, value in enumerate(rest):
        if value == '--body-onnx':
            body_onnx = Path(rest[index + 1])
        elif value == '--body-rtmw':
            body_rtmw = True
    os.environ.setdefault('MS01_PROFILE_DIR', str(output.parent / 'gpu_profiles'))
    Path(os.environ['MS01_PROFILE_DIR']).mkdir(parents=True, exist_ok=True)

    from gpu_runtime import load_gpu_dependencies, choose_provider
    if load_gpu_dependencies(Path(os.environ.get('MS01_GPU_DEPS', '.'))) is None:
        raise RuntimeError('gpu-deps bundle not found')
    import onnxruntime as ort
    provider = choose_provider(ort.get_available_providers(), choice)
    # YoloBody only builds a GPU session when this variable names a GPU provider;
    # without it the body session silently became CPU and the proof failed with
    # "Requested GPU provider did not initialize".
    os.environ['MS01_EXECUTION_PROVIDER'] = ('cpu-test' if provider == 'CPUExecutionProvider'
                                             else 'cuda' if provider == 'CUDAExecutionProvider'
                                             else 'directml')

    from gpu_proof import prove_session, nvidia_devices
    from rtm_hand21 import load_models
    det, pose = load_models()

    sessions = {}
    body_stage = 'Body33 MediaPipe CPU (旧版设置); Hand21 ONNX on ' + provider
    if body_onnx is not None and body_onnx.is_file():
        from yolo_body import YoloBody
        sessions['body_pose'] = YoloBody(body_onnx).session
        body_stage = 'ONNX body + Hand21 on ' + provider
    elif body_rtmw:
        # RTMW runs two ONNX sessions that this helper does not build; do not
        # claim the body was proven when only the hands were.
        body_stage = 'ONNX RTMW body (not included in isolated proof); Hand21 ONNX on ' + provider
    sessions['hand_detector'] = det.session
    sessions['hand_pose'] = pose.session
    models = {}
    for name, session in sessions.items():
        print('GPU_PROOF ' + name, flush=True)
        models[name] = prove_session(session, provider)

    verified = all(item.get('verified') for item in models.values()) and not body_rtmw
    report = dict(provider=provider, models=models, gpu_devices=nvidia_devices(),
                  body_stage=body_stage, all_models_used_selected_provider=verified,
                  scope='Executed startup model kernels in an isolated helper process; '
                        'not an FPS or accuracy benchmark')
    output.write_text(json.dumps(report, indent=2), encoding='utf-8')
    print('GPU_PROOF_DONE ' + ('ok' if verified else 'unverified'), flush=True)
    return 0 if verified else 3


if __name__ == '__main__':
    sys.exit(main(sys.argv))
