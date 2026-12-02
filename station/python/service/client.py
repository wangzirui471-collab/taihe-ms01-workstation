"""USB camera/preview process. All model inference is requested over the LAN."""
import json,os,signal,subprocess,tempfile,time,uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import cv2,numpy as np
from atomic_json import publish_json
from camera_session import CameraSession
from capture_status import capture_failure
from live_frames import decode_frame
from protocol import normalize_url,session_id
from preview_bus import PreviewWriter
from ir_depth_view import aligned_depth
from frame_adaptation import fit_frame,frame_packet

from telemetry import Rate,expire_keypoints
from remote_transport import request_inference
from skeleton_render import skeleton

def run(args,root):
    from ms01_detail_viewer_v4 import rgb_ir
    from full_hand21 import Hand21Filter
    out=Path(args.out);out.mkdir(parents=True,exist_ok=True)
    stop_file=out/'stop.request';stop_file.unlink(missing_ok=True)
    sid=session_id(args.session or uuid.uuid4().hex)
    remote=normalize_url(args.remote) if args.remote else None
    token=os.environ.get('MS01_PAIR_TOKEN','')
    if remote and len(token)<24:raise ValueError('Enter the GPU server pairing code (at least 24 characters)')
    owner=CameraSession();child=None;capture_log=None;future=None
    rates={key:Rate() for key in ('capture','preview','inference')}
    stats=dict(running=True,state='starting',session=sid,temperature=dict(valid=False,value_celsius=None,source='MS01 SDK',reason='SoC temperature API not provided'),
               capture_fps=0,preview_fps=0,inference_hz=0,provider='Not connected',pending=0)
    publish_json(out/'keypoints.json',dict(stale=True,session=sid,people=[],hands21=[]))
    stopping=False
    def stop(*a):nonlocal stopping;stopping=True
    signal.signal(signal.SIGTERM,stop);signal.signal(signal.SIGINT,stop)
    start=time.monotonic();last_sequence=None;last_frame=start;last_stat=0;retry_at=0;model_count=0
    inferred=np.zeros((480,640,3),dtype='uint8');result_at=0;last_result={};hand_filter=Hand21Filter()
    last_canvas=None;camera_stale=False;latest_blob=None;latest_input_at=0;last_sent_sequence=None
    fused_result=None;latest_fused=None
    executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix='ms01-lan')
    scratch=tempfile.TemporaryDirectory(prefix='ms01-station-')
    try:
        if not args.shared_frame and not owner.acquire():raise RuntimeError('MS01 is already in use by this application')
        with PreviewWriter(out/'preview.mmap',allow_narrow=True) as preview:
            frame_path=Path(args.shared_frame) if args.shared_frame else Path(scratch.name)/'latest.bin'
            capture_stop=Path(scratch.name)/'capture.stop'
            if not args.shared_frame:
                capture=root/'app/windows_capture/ms01_capture_win.exe'
                if not capture.exists():capture=root/'windows_capture/ms01_capture_win.exe'
                capture_log=(out/'native_capture.log').open('w',encoding='utf-8')
                child=subprocess.Popen([str(capture),str(capture.parent/'config/LensType'),str(frame_path),str(capture_stop),str(os.getpid()),'0','0.001',str(args.camera_fps)],
                    cwd=capture.parent,stdout=capture_log,stderr=subprocess.STDOUT,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
            while not stopping and not stop_file.exists() and (not args.seconds or time.monotonic()-start<args.seconds):
                now=time.monotonic()
                if last_result and expire_keypoints(out,sid,last_result['sequence'],result_at,now):
                    last_result={};stats.update(result_stale=True,people=0,hands=0,inference_hz=0)
                    if last_canvas is not None:
                        if last_canvas.shape[1]==640:
                            last_canvas=latest_fused.copy() if latest_fused is not None else np.zeros((480,640,3),dtype='uint8')
                        else:last_canvas[:,640:]=0
                        preview.write(last_canvas,last_sequence or 0)
                if future and future.done():
                    try:
                        result,original,network_ms=future.result()
                        if now-result_at_pending<=.5:
                            inferred,people,hands=skeleton(result,original,args.rotate,hand_filter)
                            from ir_depth_view import fused_scene
                            original_raw=np.rot90(original.ir,2) if args.rotate else original.ir
                            original_depth=aligned_depth(original)
                            if args.rotate and original_depth is not None:original_depth=np.rot90(original_depth,2)
                            fused_result,_=fused_scene(rgb_ir(original_raw),original_depth,original.depth_scale_m,inferred)
                            result_at=result_at_pending;model_count+=1;rates['inference'].add(model_count,now)
                            last_result=result
                            publish_json(out/'keypoints.json',dict(stale=False,session=sid,sequence=result['sequence'],sdk_timestamp=result['sdk_timestamp'],
                                people=people,hands21=hands,range_unit='cm; physical scale provisional'))
                            stats.update(provider=result['provider'],network_ms=round(network_ms,1),model_ms=result['model_ms'],
                                         body_stage=result.get('body_stage','Not reported'),gpu_devices=result.get('gpu_devices',[]),
                                         gpu_verified=result.get('gpu_verified',False),
                                         result_sequence=result['sequence'],people=len(people),hands=len(hands),inference_error=None,result_stale=False)
                        else:stats['inference_error']='Result older than 500 ms discarded'
                    except Exception as e:stats['inference_error']=str(e)[:240];retry_at=now+.5
                    future=None
                try:
                    blob=frame_path.read_bytes();frame=decode_frame(blob)
                    stats['sdk_source_shape']=list(frame.ir.shape)
                    if frame.ir.shape!=(480,640):
                        frame=fit_frame(frame);blob=frame_packet(frame)
                    fresh=time.time()-frame_path.stat().st_mtime<1
                except (OSError,ValueError):fresh=False;frame=None
                if fresh and frame.sequence!=last_sequence:
                    last_sequence=frame.sequence;last_frame=now;camera_stale=False;rates['capture'].add(frame.sequence,now)
                    latest_blob=blob;latest_input_at=now
                    raw=np.rot90(frame.ir,2) if args.rotate else frame.ir
                    settings={}
                    try:settings=json.loads((out/'display.json').read_text())
                    except (OSError,ValueError):pass
                    image=rgb_ir(raw)
                    mode=settings.get('mode','depth' if settings.get('depth') else 'ir')
                    if mode=='fusion':
                        from ir_depth_view import fused_scene
                        depth=aligned_depth(frame)
                        if args.rotate and depth is not None:depth=np.rot90(depth,2)
                        latest_fused,_=fused_scene(image,depth,frame.depth_scale_m)
                    if settings.get('depth') and frame.depth is not None:
                        depth=np.rot90(frame.depth,2) if args.rotate else frame.depth
                        valid=(depth>0)&(depth<65535)
                        if valid.any():
                            lo,hi=np.percentile(depth[valid],[2,98]);gray=np.clip((depth.astype(float)-lo)*255/max(1,hi-lo),0,255).astype('uint8')
                            image=cv2.applyColorMap(gray,cv2.COLORMAP_TURBO);image[~valid]=0
                    age=(now-result_at)*1000 if result_at else None
                    display_sequence=frame.sequence
                    if mode=='fusion':
                        valid_result=last_result and age is not None and age<=500 and fused_result is not None
                        canvas=fused_result.copy() if valid_result else latest_fused.copy()
                        if valid_result:display_sequence=last_result['sequence']
                    else:
                        canvas=np.zeros((480,1280,3),dtype='uint8');canvas[:,:640]=image
                        if result_at and age<=500:canvas[:,640:]=inferred
                    preview.write(canvas,display_sequence);rates['preview'].add(display_sequence,now)
                    last_canvas=canvas
                    stats.update(state='connected',sequence=frame.sequence,sdk_timestamp=frame.timestamp,depth_available=frame.depth is not None,
                        confidence_available=frame.confidence is not None,result_age_ms=round(age,1) if age is not None else None,
                        capture_fps=rates['capture'].get(source=True),preview_fps=rates['preview'].get(),inference_hz=rates['inference'].get() if last_result else 0)
                elif now-last_frame>1:
                    stats.update(state='waiting',capture_fps=0,preview_fps=0,inference_hz=0)
                    if child and child.poll() is not None:
                        message=(out/'native_capture.log').read_text(errors='replace')[-8000:]
                        raise RuntimeError(capture_failure(child.returncode,message)['message'])
                    if not camera_stale:
                        last_canvas=np.zeros((480,1280,3),dtype='uint8');preview.write(last_canvas,last_sequence or 0);camera_stale=True
                # Receiving a new frame while busy must not consume it as a
                # future input. When the slot opens, take the latest already
                # received frame without waiting another camera period.
                if (remote and future is None and now>=retry_at and latest_blob is not None
                        and last_sequence!=last_sent_sequence and now-latest_input_at<.5):
                    result_at_pending=latest_input_at;last_sent_sequence=last_sequence
                    future=executor.submit(request_inference,remote,token,latest_blob,sid,args.rotate)
                if now-last_stat>=.3:
                    stats.update(pending=int(future is not None),updated_at=time.time(),uptime_seconds=round(now-start,2))
                    publish_json(out/'stats.json',stats);last_stat=now
                time.sleep(.002)
    except Exception as e:stats.update(state='error',error=str(e)[:300]);raise
    finally:
        executor.shutdown(wait=True,cancel_futures=True)
        if child:
            capture_stop.touch()
            try:child.wait(timeout=5)
            except subprocess.TimeoutExpired:child.kill();child.wait(timeout=3)
        if capture_log:capture_log.close()
        scratch.cleanup();owner.close();stats.update(running=False,state='error' if stats.get('error') else 'disconnected',capture_fps=0,preview_fps=0,inference_hz=0)
        publish_json(out/'stats.json',stats);publish_json(out/'keypoints.json',dict(stale=True,people=[],hands21=[]))
