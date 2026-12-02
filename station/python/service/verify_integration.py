"""Bounded local CPU transport and real-camera preview acceptance."""
import json,os,secrets,subprocess,sys,time,urllib.request
from pathlib import Path
STATION=Path(__file__).resolve().parent;WORK=STATION.parent;ROOT=WORK.parent
RUNTIME=ROOT/'outputs/windows_delivery/MS01_Windows_Portable/runtime/python.exe'
sys.path[:0]=[str(STATION),str(WORK),str(ROOT/'outputs/windows_delivery/MS01_Windows_Portable/app/pose-win-deps')]
from protocol import validate_result
from client import request_inference,skeleton
from full_hand21 import Hand21Filter

def loopback():
    out=ROOT/'outputs/station_validation/loopback';out.mkdir(parents=True,exist_ok=True)
    env=os.environ.copy();token=secrets.token_hex(32);env['MS01_PAIR_TOKEN']=token;env['PYTHONIOENCODING']='utf-8'
    log=(out/'service.log').open('w',encoding='utf-8')
    proc=subprocess.Popen([str(RUNTIME),str(STATION/'entry.py'),'server','--provider','cpu-test','--bind','127.0.0.1','--port','0','--out',str(out),'--seconds','40'],env=env,stdout=log,stderr=subprocess.STDOUT,creationflags=subprocess.CREATE_NO_WINDOW)
    rows=[];start=time.monotonic()
    try:
        while time.monotonic()-start<25:
            if proc.poll() is not None:raise RuntimeError('Service exited; see '+str(out/'service.log'))
            try:
                stats=json.loads((out/'stats.json').read_text())
                if stats.get('state')=='server_ready':break
            except (OSError,ValueError):pass
            time.sleep(.1)
        else:raise RuntimeError('Service startup timed out')
        url='http://127.0.0.1:'+str(stats['port']);sid='c'*32;hand_filter=Hand21Filter()
        fixtures=sorted((WORK/'hand_diagnostics/sdk_pairs_20261028_090555').glob('*.bin'),key=lambda p:int(p.stem))[:3]
        if len(fixtures)!=3:raise FileNotFoundError('This integration test requires three recorded SDK fixtures; recordings are not shipped with the source.')
        for file in fixtures:
            result,frame,rtt=request_inference(url,token,file.read_bytes(),sid,180)
            validate_result(result,sid,frame.sequence)
            image,people,hands=skeleton(result,frame,180,hand_filter)
            rows.append(dict(sequence=frame.sequence,provider=result['provider'],people=len(people),hands=len(hands),roundtrip_ms=round(rtt,1),skeleton_shape=list(image.shape)))
        req=urllib.request.Request(url+'/release',data=b'',headers={'Authorization':'Bearer '+token,'X-MS01-Session':sid})
        with urllib.request.urlopen(req,timeout=3) as response:assert json.load(response)['released']
    finally:
        (out/'stop.request').touch()
        try:proc.wait(timeout=8)
        except subprocess.TimeoutExpired:proc.kill();proc.wait()
        log.close()
    assert proc.returncode==0
    (out/'result.json').write_text(json.dumps(dict(passed=True,scope='Real models, local HTTP, explicit CPU test; not remote GPU',frames=rows),indent=2))
    print(json.dumps(dict(loopback_passed=True,frames=rows)),flush=True)

def camera():
    out=ROOT/'outputs/station_validation/native_client';out.mkdir(parents=True,exist_ok=True)
    log=(out/'client.log').open('w',encoding='utf-8')
    proc=subprocess.Popen([str(RUNTIME),str(STATION/'entry.py'),'client','--out',str(out),'--seconds','15'],stdout=log,stderr=subprocess.STDOUT,creationflags=subprocess.CREATE_NO_WINDOW)
    samples=[];seen=None
    while proc.poll() is None:
        try:
            stats=json.loads((out/'stats.json').read_text())
            if stats.get('updated_at')!=seen:
                seen=stats.get('updated_at');samples.append(stats)
        except (OSError,ValueError):pass
        time.sleep(.1)
    log.close();valid=[s for s in samples if s.get('running') and s.get('state')=='connected']
    report=dict(passed=proc.returncode==0 and bool(valid),exit_code=proc.returncode,
        samples=len(valid),preview_fps=[s['preview_fps'] for s in valid],capture_fps=[s['capture_fps'] for s in valid],
        sdk_depth=any(s.get('depth_available') for s in valid),sdk_confidence=any(s.get('confidence_available') for s in valid),
        scope='Real MS01 on camera computer, no remote inference; not GPU/pose accuracy validation')
    (out/'result.json').write_text(json.dumps(report,indent=2));print(json.dumps(report),flush=True)
    if not report['passed']:raise RuntimeError('Native client failed; see '+str(out/'client.log'))

if __name__=='__main__':loopback();camera()
