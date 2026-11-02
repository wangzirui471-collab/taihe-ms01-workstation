"""One real hand-model ONNX run on local DirectML, with provider profiling."""
from pathlib import Path
import collections,json,os,sys,time
ROOT=Path(__file__).resolve().parents[2]
APP=ROOT/'outputs/windows_delivery/MS01_Windows_Portable/app'
sys.path[:0]=[str(Path(__file__).parent),str(APP/'pose-win-deps'),str(APP/'hand21-deps')]
os.environ['MS01_GPU_DEPS']='D:/ms01-workstation-build/directml/gpu-deps'
from gpu_runtime import load_gpu_dependencies,create_session
scope=load_gpu_dependencies(ROOT)
import numpy as np
out=ROOT/'outputs/station_validation/directml';out.mkdir(parents=True,exist_ok=True)
model=next((ROOT/'work/hand21-models/rtmpose-m_simcc-hand5_pt-aic-coco_210e-256x256-74fb594_20230320').rglob('*.onnx'))
session=create_session(model,choice='directml',profile_prefix=out/'hand_pose')
input=session.get_inputs()[0];feed={input.name:np.zeros((1,3,256,256),dtype='float32')}
times=[]
for _ in range(6):
    start=time.perf_counter();result=session.run(None,feed);times.append((time.perf_counter()-start)*1000)
profile=Path(session.end_profiling());events=json.loads(profile.read_text())
counts=collections.Counter(e.get('args',{}).get('provider') for e in events if e.get('args',{}).get('provider'))
report=dict(providers=session.get_providers(),node_events=dict(counts),warm_mean_ms=sum(times[1:])/5,
    outputs=[list(v.shape) for v in result],scope='Synthetic hand-model inference on local DirectML provider; not remote GPU, hand accuracy or full pipeline FPS')
(out/'result.json').write_text(json.dumps(report,indent=2));print(json.dumps(report),flush=True)
if not counts.get('DmlExecutionProvider'):raise RuntimeError('No model node ran on DirectML')
