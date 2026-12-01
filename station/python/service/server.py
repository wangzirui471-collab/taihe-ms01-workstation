"""Authenticated bounded LAN model service. Never opens the camera."""
import threading,time
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import numpy as np
from live_frames import decode_frame
from protocol import MAX_WIRE,authorized,decode_packet,json_bytes,session_id

class StationServer(ThreadingHTTPServer):
    daemon_threads=True;request_queue_size=4
    def __init__(self,address,token,engine_factory,provider,body_stage='Not reported',gpu_devices=None,gpu_verified=False):
        if len(token)<24:raise ValueError('Pairing token must have at least 24 characters')
        self.token=token;self.factory=engine_factory;self.provider=provider
        self.body_stage=body_stage;self.gpu_devices=gpu_devices or [];self.gpu_verified=gpu_verified
        self.engines={};self.last_seen={};self.idle_seconds=120;self.closing=False
        self.inference_lock=threading.Lock();self.slots=threading.BoundedSemaphore(8)
        self.started=time.monotonic();super().__init__(address,Handler)
    def process_request(self,request,address):
        if not self.slots.acquire(False):self.shutdown_request(request);return
        try:super().process_request(request,address)
        except BaseException:self.slots.release();raise
    def process_request_thread(self,request,address):
        try:super().process_request_thread(request,address)
        finally:self.slots.release()
    def server_close(self):
        self.closing=True
        super().server_close()
        # Daemon HTTP threads may still be inside native MediaPipe/ORT calls.
        # Drain the single active inference before destroying its model graphs.
        with self.inference_lock:
            for engine in self.engines.values():engine.close()
            self.engines.clear();self.last_seen.clear()

class Handler(BaseHTTPRequestHandler):
    server_version='MS01Station/1'
    def setup(self):super().setup();self.connection.settimeout(5)
    def log_message(self,*args):pass
    def reply(self,status,data):
        payload=json_bytes(data);self.send_response(status)
        self.send_header('Content-Type','application/json; charset=utf-8')
        self.send_header('Content-Length',str(len(payload)));self.send_header('Cache-Control','no-store')
        self.end_headers()
        try:self.wfile.write(payload)
        except (BrokenPipeError,ConnectionResetError):pass
    def check_auth(self):
        if authorized(self.headers.get('Authorization'),self.server.token):return True
        self.reply(401,dict(error='Pairing token missing or invalid'));return False
    def do_GET(self):
        if not self.check_auth():return
        if self.path!='/health':self.reply(404,dict(error='Unknown endpoint'));return
        self.reply(200,dict(protocol=1,provider=self.server.provider,body_stage=self.server.body_stage,
                            gpu_devices=self.server.gpu_devices,gpu_verified=self.server.gpu_verified,
                            sessions=len(self.server.engines),uptime_seconds=round(time.monotonic()-self.server.started,1)))
    def do_POST(self):
        if not self.check_auth():return
        if self.server.closing:self.reply(503,dict(error='Service stopping'));return
        if self.path=='/release':
            try:sid=session_id(self.headers.get('X-MS01-Session'))
            except ValueError as e:self.reply(400,dict(error=str(e)));return
            if not self.server.inference_lock.acquire(timeout=2):self.reply(429,dict(error='Inference still busy'));return
            try:
                engine=self.server.engines.pop(sid,None);self.server.last_seen.pop(sid,None)
                if engine:engine.close()
                self.reply(200,dict(released=engine is not None))
            finally:self.server.inference_lock.release()
            return
        if self.path!='/infer':self.reply(404,dict(error='Unknown endpoint'));return
        if not self.server.inference_lock.acquire(False):self.reply(429,dict(error='GPU busy; discard this frame and send a newer one'));return
        try:
            if self.server.closing:self.reply(503,dict(error='Service stopping'));return
            length=int(self.headers.get('Content-Length','0'))
            if not 1<=length<=MAX_WIRE:raise ValueError('Invalid Content-Length')
            sid=session_id(self.headers.get('X-MS01-Session'))
            rotation=int(self.headers.get('X-MS01-Rotation','0'))
            if rotation not in (0,180):raise ValueError('Invalid rotation')
            payload=self.rfile.read(length)
            if len(payload)!=length:raise ValueError('Truncated request')
            frame=decode_frame(decode_packet(payload))
            if sid not in self.server.engines:
                for old in list(self.server.engines):
                    if time.monotonic()-self.server.last_seen.get(old,0)>self.server.idle_seconds:
                        self.server.engines.pop(old).close();self.server.last_seen.pop(old,None)
                if len(self.server.engines)>=2:self.reply(503,dict(error='Two clients active; close one client or wait for idle expiry'));return
                self.server.engines[sid]=self.server.factory()
            self.server.last_seen[sid]=time.monotonic()
            engine=self.server.engines[sid]
            raw=frame.ir;depth=frame.depth;confidence=frame.confidence
            if rotation:
                raw=np.ascontiguousarray(np.rot90(raw,2))
                if depth is not None:depth=np.ascontiguousarray(np.rot90(depth,2))
                if confidence is not None:confidence=np.ascontiguousarray(np.rot90(confidence,2))
            tick=time.perf_counter()
            # Physical depth scale is still unverified, so range cannot gate ID association.
            _,people,details,_=engine.process(raw,depth=depth,depth_scale_m=None,confidence=confidence)
            self.reply(200,dict(protocol=1,session=sid,sequence=frame.sequence,sdk_timestamp=frame.timestamp,
                people=[dict(id=int(pid),pose33=arr.tolist()) for pid,arr,_ in people],
                details=[d for d in details if d.get('kind')=='hand'],
                provider=self.server.provider,model_ms=round((time.perf_counter()-tick)*1000,2),
                body_stage=self.server.body_stage,gpu_devices=self.server.gpu_devices,gpu_verified=self.server.gpu_verified,
                metrics=engine.last_metrics,body_sources=engine.last_body_sources,
                body_stability=engine.last_body_stability,body_counts=engine.last_counts))
        except (ValueError,TimeoutError,OSError) as e:self.reply(400,dict(error=str(e)[:240]))
        except Exception as e:self.reply(500,dict(error='Model failure: '+str(e)[:240]))
        finally:self.server.inference_lock.release()
