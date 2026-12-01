"""Run the actual four GPU sessions and a recorded SDK frame through HTTP."""
import argparse,json,os,secrets,subprocess,sys,time,urllib.request
from pathlib import Path

STATION=Path(__file__).resolve().parent;WORK=STATION.parent;ROOT=WORK.parent
sys.path[:0]=[str(STATION),str(WORK),str(ROOT/'outputs/windows_delivery/MS01_Windows_Portable/app/pose-win-deps')]
from remote_transport import request_inference

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--provider',default='directml')
    parser.add_argument('--gpu-deps',required=True)
    parser.add_argument('--out',required=True)
    args=parser.parse_args()
    out=Path(args.out).resolve();out.mkdir(parents=True,exist_ok=True)
    env=os.environ.copy();env['MS01_GPU_DEPS']=str(Path(args.gpu_deps).resolve())
    env['MS01_PAIR_TOKEN']=secrets.token_hex(32);env['PYTHONIOENCODING']='utf-8'
    command=[sys.executable,str(STATION/'entry.py'),'server','--provider',args.provider,
             '--body-backend','rtmw','--port','0','--bind','127.0.0.1','--out',str(out),'--seconds','120']
    rows=[]
    with (out/'service.log').open('w',encoding='utf-8') as log:
        service=subprocess.Popen(command,env=env,stdout=log,stderr=subprocess.STDOUT,
                                 creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        try:
            started=time.monotonic()
            while time.monotonic()-started<100:
                if service.poll() is not None:raise RuntimeError('Service exited; inspect service.log')
                try:
                    stats=json.loads((out/'stats.json').read_text())
                    if stats.get('state')=='error':raise RuntimeError(str(stats))
                    if stats.get('state')=='server_ready':break
                except (OSError,ValueError):pass
                time.sleep(.2)
            else:raise RuntimeError('GPU startup timed out')
            print(json.dumps(dict(startup=stats)),flush=True)
            url='http://127.0.0.1:'+str(stats['port']);token=env['MS01_PAIR_TOKEN'];sid='d'*32
            fixture=ROOT/'outputs/quality_repair_20261030/session/1.bin'
            for index in range(3):
                result,frame,rtt=request_inference(url,token,fixture.read_bytes(),sid,180)
                rows.append(dict(sequence=frame.sequence,provider=result['provider'],model_ms=result['model_ms'],
                    roundtrip_ms=round(rtt,1),people=len(result['people']),hands=len(result['details']),
                    metrics=result['metrics'],gpu_verified=result['gpu_verified']))
                print(json.dumps(rows[-1]),flush=True)
            report=dict(passed=True,provider=stats['provider'],body_stage=stats['body_stage'],
                gpu_proof=json.loads((out/'gpu_startup.json').read_text()),frames=rows,
                scope='Local GPU recorded-frame loopback; remote RTX5060/LAN not measured')
            (out/'result.json').write_text(json.dumps(report,indent=2))
        finally:
            (out/'stop.request').touch()
            try:service.wait(timeout=12)
            except subprocess.TimeoutExpired:service.terminate();service.wait(timeout=5)

if __name__=='__main__':main()
