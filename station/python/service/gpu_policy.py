"""GPU-first execution policy for the station viewer.

Why this file exists
--------------------
`gpu_runtime.choose_provider()` already refuses to *pick* the CPU provider, and
`create_session()` calls `disable_fallback()`. What was still missing is the rule
the operator asked for:

    if this machine has a GPU, the viewer must run on it - never silently on CPU.

Two concrete holes this module closes:

1. `ms01_detail_viewer_v4.resolve_auto_body()` returned "mediapipe" (CPU) whenever
   the ONNX body probe raised, so a GPU machine could quietly run the CPU pipeline.
2. The execution device came from a dropdown; if it was left on CPU, a GPU machine
   ran the CPU path even though CUDA was available.

Policy
------
  GPU provider available            -> force it (cuda, then directml)
  GPU hardware present, no provider -> refuse to start (tell the operator to install
                                       the CUDA bundle); CPU is NOT an acceptable
                                       silent substitute
  no GPU hardware at all            -> CPU is allowed, and said out loud

Escape hatch: MS01_ALLOW_CPU=1 forces the CPU path (support / benchmarking only).
"""
from __future__ import annotations

import json
import os
from pathlib import Path

PROVIDERS = ('CUDAExecutionProvider', 'DmlExecutionProvider')


class GpuRequiredError(RuntimeError):
    """A GPU exists but the run cannot use it. Never caught to fall back to CPU."""


def _log(message):
    print(message, flush=True)


def gpu_hardware():
    try:
        from gpu_proof import nvidia_devices
        return nvidia_devices()
    except Exception:
        return []


def detect(report_dir=None):
    """Look at what this machine can actually execute, without inventing results."""
    state = dict(gpu_hardware=gpu_hardware(), ort_providers=[], provider=None,
                 has_gpu_provider=False, enforced=False, deps_loaded=False)

    # gpu-deps lives beside `files`, not inside `app`: resolve from files/ so the
    # policy still finds it when the viewer is launched without MS01_GPU_DEPS.
    base = Path(__file__).resolve().parents[2]
    try:
        from gpu_runtime import load_gpu_dependencies
        state['deps_loaded'] = load_gpu_dependencies(base) is not None
    except Exception as error:  # noqa: BLE001 - report, never crash here
        state['deps_error'] = str(error)

    try:
        import onnxruntime as ort
        state['ort_providers'] = list(ort.get_available_providers())
        state['ort_version'] = ort.__version__
    except Exception as error:  # noqa: BLE001
        state['ort_error'] = str(error)

    for name in PROVIDERS:
        if name in state['ort_providers']:
            state['provider'] = 'cuda' if name == 'CUDAExecutionProvider' else 'directml'
            state['has_gpu_provider'] = True
            break

    if report_dir is not None:
        try:
            Path(report_dir).mkdir(parents=True, exist_ok=True)
            (Path(report_dir) / 'gpu_policy.json').write_text(
                json.dumps(state, indent=2, ensure_ascii=False), encoding='utf-8')
        except OSError:
            pass
    return state


def allow_cpu_override():
    return os.environ.get('MS01_ALLOW_CPU', '').strip() == '1'


def enforce(report_dir=None, force_cpu=False):
    """Apply the policy. Returns the state dict; raises when the GPU cannot be used."""
    state = detect(report_dir)

    if force_cpu or allow_cpu_override():
        os.environ['MS01_EXECUTION_PROVIDER'] = 'cpu-test'
        state.update(enforced=False, provider=None, cpu_override=True)
        _log('GPU_POLICY ' + json.dumps(dict(enforced=False, reason='cpu override requested',
                                             gpu_hardware=state['gpu_hardware']), ensure_ascii=False))
        return state

    if state['has_gpu_provider']:
        os.environ['MS01_EXECUTION_PROVIDER'] = state['provider']
        # prove_engine() reads the ORT profile to count GPU kernel events; without a
        # profile directory end_profiling() returns '' and the proof cannot pass.
        if report_dir is not None:
            os.environ['MS01_PROFILE_DIR'] = str(Path(report_dir) / 'gpu_profiles')
        state['enforced'] = True
        _log('GPU_POLICY ' + json.dumps(dict(enforced=True, provider=state['provider'],
                                             devices=state['gpu_hardware'],
                                             ort=state.get('ort_version')), ensure_ascii=False))
        return state

    if state['gpu_hardware']:
        raise GpuRequiredError(
            'GPU detected (' + '; '.join(state['gpu_hardware']) + ') but no GPU execution '
            'provider is available (onnxruntime reports ' + str(state['ort_providers']) + '). '
            'Install the CUDA runtime bundle (gpu-deps) instead of running this GPU machine on '
            'the CPU. Set MS01_ALLOW_CPU=1 only if you really want the CPU path.')

    os.environ['MS01_EXECUTION_PROVIDER'] = 'cpu-test'
    state.update(enforced=False, provider=None, cpu_only_machine=True)
    _log('GPU_POLICY ' + json.dumps(dict(enforced=False, reason='no GPU on this machine'),
                                    ensure_ascii=False))
    return state


def refuse_cpu_fallback(error, where='body'):
    """Called from any 'except' that used to return the CPU pipeline."""
    devices = gpu_hardware()
    if devices and not allow_cpu_override():
        raise GpuRequiredError(
            f'[{where}] GPU present (' + '; '.join(devices) + f') but the GPU path failed: {error}. '
            'Refusing to continue on CPU.')
    _log(f'[{where}] CPU path allowed (no GPU on this machine or MS01_ALLOW_CPU=1): {error}')
