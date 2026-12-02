"""GPU selection is explicit. CPU test mode is never called GPU."""
import os
from pathlib import Path

class GpuInitializationError(RuntimeError):
    """Selected GPU cannot execute models; auto mode may explicitly retry CPU."""

def choose_provider(available,choice='auto'):
    names={'cuda':'CUDAExecutionProvider','directml':'DmlExecutionProvider','cpu-test':'CPUExecutionProvider'}
    if choice=='auto':
        for p in ('CUDAExecutionProvider','DmlExecutionProvider'):
            if p in available:return p
    elif names.get(choice) in available:return names[choice]
    raise RuntimeError('GPU runtime unavailable. Install the GPU dependency bundle and matching NVIDIA driver; CPU is allowed only in explicit cpu-test mode.')

def create_session(model_path,ort=None,choice=None,profile_prefix=None):
    if ort is None:import onnxruntime as ort
    chosen=choice or os.environ.get('MS01_EXECUTION_PROVIDER','auto')
    provider=choose_provider(ort.get_available_providers(),chosen)
    opts=ort.SessionOptions();opts.intra_op_num_threads=2;opts.inter_op_num_threads=1
    opts.log_severity_level=3
    if profile_prefix is None and os.environ.get('MS01_PROFILE_DIR'):
        import hashlib
        folder=Path(os.environ['MS01_PROFILE_DIR']);folder.mkdir(parents=True,exist_ok=True)
        profile_prefix=folder/(Path(model_path).parent.name+'_'+hashlib.sha256(str(model_path).encode()).hexdigest()[:10])
    if profile_prefix:
        opts.enable_profiling=True;opts.profile_file_prefix=str(profile_prefix)
    if provider=='DmlExecutionProvider':
        opts.enable_mem_pattern=False;opts.execution_mode=ort.ExecutionMode.ORT_SEQUENTIAL
    try:session=ort.InferenceSession(str(model_path),sess_options=opts,providers=[provider] if provider=='CPUExecutionProvider' else [provider,'CPUExecutionProvider'])
    except Exception as error:
        if provider=='CPUExecutionProvider':raise
        raise GpuInitializationError('GPU model initialization failed: '+str(error)) from error
    if session.get_providers()[0]!=provider:raise GpuInitializationError('Requested GPU provider failed to initialize')
    session.disable_fallback()
    return session

def load_gpu_dependencies(base):
    import sys
    candidates=[Path(os.environ['MS01_GPU_DEPS'])] if os.environ.get('MS01_GPU_DEPS') else []
    candidates.extend((Path(base)/'gpu-deps',Path(base).parent/'gpu-deps'))
    folders=[p for p in candidates if (p/'onnxruntime').is_dir()]
    if not folders:return None
    # add_dll_directory rejects relative paths with WinError 87, and the self-check
    # passes '.' as MS01_GPU_DEPS, which used to fail every GPU proof at startup.
    folder=folders[0].resolve();sys.path.insert(0,str(folder))
    # Keep directory handles alive for Windows loader scope.
    scopes=[]
    if os.name=='nt':
        for p in [folder/'onnxruntime/capi',*folder.glob('nvidia/*/bin')]:
            if p.is_dir():scopes.append(os.add_dll_directory(str(p)))
    import onnxruntime as ort
    if 'CUDAExecutionProvider' in ort.get_available_providers() and hasattr(ort,'preload_dlls'):ort.preload_dlls(directory=None)
    return folder,scopes
