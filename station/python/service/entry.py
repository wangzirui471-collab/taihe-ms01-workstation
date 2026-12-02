"""Isolated portable entry for the workstation front end and GPU service."""
import argparse,json,os,signal,sys,time,unittest
from pathlib import Path
STATION=Path(__file__).resolve().parent;APP=STATION.parent
BASE=APP.parent if APP.name=='app' else APP
deps=APP/'pose-win-deps'
if not deps.exists():deps=APP.parent/'outputs/windows_delivery/MS01_Windows_Portable/app/pose-win-deps'
hand_deps=APP/'hand21-deps'
if not hand_deps.exists():hand_deps=deps.parent/'hand21-deps'
sys.path[:0]=[str(STATION),str(APP),str(deps),str(hand_deps)]
os.environ['PYTHONUTF8']='1';os.environ['MPLCONFIGDIR']=str(BASE/'outputs/cache/matplotlib')

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('mode',choices=('client','server','self-test'))
    parser.add_argument('--out',required=False,default=str(BASE/'outputs/station'))
    parser.add_argument('--remote',default='');parser.add_argument('--session',default='')
    parser.add_argument('--rotate',type=int,choices=(0,180),default=180)
    parser.add_argument('--camera-fps',type=int,choices=(0,10,15,30),default=0)
    parser.add_argument('--seconds',type=float,default=0);parser.add_argument('--shared-frame')
    parser.add_argument('--bind',default='0.0.0.0');parser.add_argument('--port',type=int,default=8890)
    parser.add_argument('--provider',choices=('auto','cuda','directml','cpu-test'),default='auto')
    parser.add_argument('--body-backend',choices=('auto','rtmw','yolo','mediapipe'),default='auto')
    args=parser.parse_args()
    if args.mode=='self-test':
        suite=unittest.defaultTestLoader.loadTestsFromNames(['test_station','test_gpu_startup','test_gpu_body','test_portable_start','test_ir_depth_view','test_frame_adaptation'])
        result=unittest.TextTestRunner(verbosity=2).run(suite)
        raise SystemExit(not result.wasSuccessful())
    if args.mode=='client':
        from client import run
        run(args,BASE);return
    from gpu_runtime import load_gpu_dependencies,choose_provider
    from gpu_policy import refuse_cpu_fallback,GpuRequiredError
    try:
        scope=load_gpu_dependencies(BASE) if args.provider!='cpu-test' else None
        import onnxruntime as ort
        from portable_start import local_provider
        provider=local_provider(ort.get_available_providers()) if args.provider=='auto' else choose_provider(ort.get_available_providers(),args.provider)
    except Exception as error:
        try:refuse_cpu_fallback(error,where='server_provider')
        except GpuRequiredError as blocked:
            print('GPU_POLICY_ABORT '+str(blocked),flush=True);raise SystemExit(3)
        provider='CPUExecutionProvider'
    if provider=='CPUExecutionProvider' and args.provider=='auto':
        # local_provider() returns CPU without raising when no GPU provider is
        # present. On a GPU machine that is still a silent CPU run: refuse it.
        from gpu_policy import gpu_hardware,allow_cpu_override
        devices=gpu_hardware()
        if devices and not allow_cpu_override():
            print('GPU_POLICY_ABORT GPU detected ('+'; '.join(devices)+
                  ') but the server selected the CPU; install gpu-deps or set MS01_ALLOW_CPU=1.',flush=True)
            raise SystemExit(3)
    os.environ['MS01_EXECUTION_PROVIDER']='cpu-test' if provider=='CPUExecutionProvider' else args.provider
    from ms01_detail_viewer_v4 import DetailEngine
    from server import StationServer
    from atomic_json import publish_json
    out=Path(args.out);out.mkdir(parents=True,exist_ok=True)
    (out/'stop.request').unlink(missing_ok=True)
    token=os.environ.get('MS01_PAIR_TOKEN','')
    if len(token)<24:raise ValueError('Set a pairing token of at least 24 characters')
    backend=args.body_backend
    from portable_start import resolve_body_backend
    backend=resolve_body_backend(backend,provider)
    body_stage={'rtmw':'RTMW Body33 ONNX GPU (experimental opt-in)',
                'yolo':'YOLO COCO17 observed / Body33 schema GPU (experimental opt-in)',
                'mediapipe':'Body33 MediaPipe CPU (旧版设置)' +
                            ('' if provider=='CPUExecutionProvider' else '; Hand21 ONNX on '+provider)}[backend]
    if provider!='CPUExecutionProvider':os.environ['MS01_PROFILE_DIR']=str(out/'gpu_profiles')
    else:os.environ.pop('MS01_PROFILE_DIR',None)
    def create_engine():
        engine=DetailEngine(max_people=4,hands_only=True,hand_budget=8 if provider!='CPUExecutionProvider' else 2,
            hand_backend='rtmpose',pose_backend=backend,pose_model=str(APP/'yolo26n-pose.onnx'))
        engine.tracker.memory_seconds=None;engine.tracker.max_memory=None
        if provider!='CPUExecutionProvider':
            from gpu_proof import prove_engine
            try:engine.gpu_proof=prove_engine(engine,provider,out/'gpu_startup.json')
            except BaseException:engine.close();raise
        return engine
    # Load/warm the actual model sessions BEFORE advertising service readiness.
    from gpu_runtime import GpuInitializationError
    try:prepared=create_engine()
    except GpuInitializationError as error:
        try:refuse_cpu_fallback(error,where='server_engine')
        except GpuRequiredError as blocked:
            print('GPU_POLICY_ABORT '+str(blocked),flush=True);raise SystemExit(3)
        provider='CPUExecutionProvider';backend='mediapipe';body_stage='MediaPipe Body33 CPU (no GPU on this machine)'
        os.environ['MS01_EXECUTION_PROVIDER']='cpu-test';os.environ.pop('MS01_PROFILE_DIR',None)
        prepared=create_engine()
    proof=getattr(prepared,'gpu_proof',{})
    used=False
    def factory():
        nonlocal used,prepared
        if not used:used=True;first=prepared;prepared=None;return first
        return create_engine()
    actual=prepared.hand21_backend.det.session.get_providers()[0]
    if actual!=provider:prepared.close();raise RuntimeError('GPU provider did not initialize')
    service=StationServer((args.bind,args.port),token,factory,provider,body_stage=body_stage,
                          gpu_devices=proof.get('gpu_devices',[]),gpu_verified=bool(proof))
    publish_json(out/'stats.json',dict(running=True,state='server_ready',provider=provider,port=service.server_address[1],
        body_stage=body_stage,gpu_devices=proof.get('gpu_devices',[]),gpu_verified=bool(proof),updated_at=time.time()))
    service.timeout=.25;start=time.monotonic();stopping=False
    def stop(*a):nonlocal stopping;stopping=True
    signal.signal(signal.SIGTERM,stop);signal.signal(signal.SIGINT,stop)
    try:
        while not stopping and not (out/'stop.request').exists() and (not args.seconds or time.monotonic()-start<args.seconds):service.handle_request()
    finally:
        service.server_close()
        if not used:prepared.close()
        publish_json(out/'stats.json',dict(running=False,state='disconnected',provider=provider))

if __name__=='__main__':
    try:main()
    except Exception as error:
        import traceback;traceback.print_exc()
        try:
            from atomic_json import publish_json
            target=Path(sys.argv[sys.argv.index('--out')+1])
            target.mkdir(parents=True,exist_ok=True)
            publish_json(target/'stats.json',dict(running=False,state='error',error=str(error)[:500]))
        except (ValueError,IndexError):pass
        raise SystemExit(1)
