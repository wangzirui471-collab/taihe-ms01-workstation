import json,os,struct,tempfile,threading,unittest,zlib,urllib.request,urllib.error
from pathlib import Path
import numpy as np

class ProtocolTests(unittest.TestCase):
    def packet(self):
        from live_frames import HEADER
        raw=np.arange(640*480,dtype='uint16').reshape(480,640)
        return HEADER.pack(b'MSIR',1,640,480,raw.nbytes,7,321,1)+raw.tobytes()

    def test_compressed_sdk_packet_is_lossless_and_bounded(self):
        from protocol import decode_packet,encode_packet
        packet=self.packet();self.assertEqual(decode_packet(encode_packet(packet)),packet)
        with self.assertRaises(ValueError):decode_packet(zlib.compress(b'x'*4_000_001))
        with self.assertRaises(ValueError):decode_packet(zlib.compress(packet)+b'junk')

    def test_rejects_wrong_camera_layout_and_truncated_packet(self):
        from protocol import decode_packet
        for packet in (b'bad',self.packet()[:-1]):
            with self.assertRaises(ValueError):decode_packet(zlib.compress(packet))

    def test_results_require_same_session_and_sequence(self):
        from protocol import validate_result
        result=dict(protocol=1,session='a'*32,sequence=7,people=[],details=[])
        self.assertEqual(validate_result(result,'a'*32,7),result)
        with self.assertRaises(ValueError):validate_result(result,'b'*32,7)
        with self.assertRaises(ValueError):validate_result(result,'a'*32,8)
        with self.assertRaises(ValueError):validate_result(result,'a'*32,7,sdk_timestamp=321)
        result['people']=[dict(id=1,pose33=[[0,0,0,1]]*32)]
        with self.assertRaises(ValueError):validate_result(result,'a'*32,7)

    def test_lan_url_and_auth_do_not_accept_arbitrary_destinations(self):
        from protocol import normalize_url,authorized
        self.assertEqual(normalize_url('http://192.168.0.10:8890'),'http://192.168.0.10:8890')
        for url in ('http://8.8.8.8:8890','file:///tmp/a','http://user:pass@127.0.0.1','http://127.0.0.1/path'):
            with self.assertRaises(ValueError):normalize_url(url)
        self.assertFalse(authorized('Bearer '+('a'*32),'b'*32))
        self.assertTrue(authorized('Bearer '+('a'*32),'a'*32))
        self.assertFalse(authorized('Bearer short','short'))

class GpuTests(unittest.TestCase):
    def test_directml_disables_mem_pattern_and_silent_fallback_is_rejected(self):
        from gpu_runtime import create_session
        from types import SimpleNamespace
        captured=[]
        class Options:pass
        def make(path,sess_options,providers):
            captured.append(sess_options)
            return SimpleNamespace(get_providers=lambda:providers,disable_fallback=lambda:None)
        ort=SimpleNamespace(SessionOptions=Options,ExecutionMode=SimpleNamespace(ORT_SEQUENTIAL=17),
            get_available_providers=lambda:['DmlExecutionProvider','CPUExecutionProvider'],InferenceSession=make)
        create_session('test.onnx',ort,choice='directml')
        self.assertFalse(captured[0].enable_mem_pattern);self.assertEqual(captured[0].execution_mode,17)
        ort.InferenceSession=lambda *a,**k:SimpleNamespace(get_providers=lambda:['CPUExecutionProvider'])
        with self.assertRaises(RuntimeError):create_session('test.onnx',ort,choice='directml')

    def test_gpu_required_never_silently_uses_cpu(self):
        from gpu_runtime import choose_provider
        self.assertEqual(choose_provider(['CUDAExecutionProvider','CPUExecutionProvider'],'auto'),'CUDAExecutionProvider')
        self.assertEqual(choose_provider(['DmlExecutionProvider','CPUExecutionProvider'],'auto'),'DmlExecutionProvider')
        with self.assertRaises(RuntimeError):choose_provider(['CPUExecutionProvider'],'auto')
        self.assertEqual(choose_provider(['CPUExecutionProvider'],'cpu-test'),'CPUExecutionProvider')

class PreviewTests(unittest.TestCase):
    def test_single_fusion_preview_can_publish_one_640_pixel_wide_scene(self):
        from preview_bus import PreviewWriter,read_preview
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'preview.mmap'
            with PreviewWriter(path,allow_narrow=True) as writer:
                writer.write(np.full((480,640,3),80,dtype='uint8'),12)
                image,sequence=read_preview(path)
                self.assertEqual(image.shape,(480,640,3));self.assertEqual(sequence,12)

    def test_inference_rate_expires_when_lan_stops_delivering_results(self):
        from client import Rate
        rate=Rate();rate.add(1,1.0);rate.add(2,1.1)
        self.assertAlmostEqual(rate.get(now=1.2),10)
        self.assertEqual(rate.get(now=3),0)

    def test_export_is_marked_stale_after_result_lifetime(self):
        from client import expire_keypoints
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'keypoints.json';p.write_text('{"people":[{"id":1}]}')
            self.assertTrue(expire_keypoints(Path(d),'a'*32,7,1.0,1.6))
            data=json.loads(p.read_text());self.assertTrue(data['stale']);self.assertEqual(data['people'],[])
    def test_shared_memory_header_and_pixels_have_matching_version(self):
        from preview_bus import PreviewWriter,read_preview
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'preview.mmap';image=np.full((10,20,3),73,dtype='uint8')
            with PreviewWriter(p,20,10) as writer:
                writer.write(image,7)
                frame,seq=read_preview(p)
                self.assertEqual(seq,7);np.testing.assert_array_equal(frame,image)
                with p.open('r+b') as stream:stream.seek(24);stream.write(struct.pack('<Q',3))
                with self.assertRaises(ValueError):read_preview(p)

class ServiceTests(ProtocolTests):
    def test_finished_request_immediately_takes_latest_already_received_frame(self):
        import client,ms01_detail_viewer_v4,time
        from live_frames import HEADER,decode_frame
        from types import SimpleNamespace
        from unittest.mock import patch
        calls=[]
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'latest.bin';path.write_bytes(self.packet());out=Path(d)/'output'
            args=SimpleNamespace(out=str(out),shared_frame=str(path),remote='http://127.0.0.1:1',session='a'*32,rotate=0,seconds=.7,camera_fps=0)
            def infer(url,token,blob,sid,rotation):
                frame=decode_frame(blob);calls.append(frame.sequence)
                if frame.sequence==7:time.sleep(.2)
                return dict(sequence=frame.sequence,sdk_timestamp=frame.timestamp,provider='TEST',model_ms=0),frame,0
            def publish():
                time.sleep(.06);blob=self.packet();header=list(HEADER.unpack_from(blob));header[5]=8
                other=path.with_suffix('.next');other.write_bytes(HEADER.pack(*header)+blob[HEADER.size:])
                while True:
                    try:os.replace(other,path);break
                    except PermissionError:time.sleep(.002)
            producer=threading.Thread(target=publish);producer.start()
            with patch.dict(os.environ,{'MS01_PAIR_TOKEN':'k'*32}),patch.object(client,'request_inference',side_effect=infer),patch.object(client,'skeleton',return_value=(np.zeros((480,640,3),dtype='uint8'),[],[])):
                client.run(args,Path(d))
            producer.join(1);self.assertEqual(calls,[7,8])

    def test_stalled_camera_cannot_keep_expired_skeleton_visible(self):
        import client,ms01_detail_viewer_v4,time
        from preview_bus import read_preview
        from live_frames import HEADER,decode_frame
        from protocol import encode_packet
        from types import SimpleNamespace
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'latest.bin';path.write_bytes(self.packet());out=Path(d)/'output'
            args=SimpleNamespace(out=str(out),shared_frame=str(path),remote='http://127.0.0.1:1',session='a'*32,rotate=0,seconds=.9,camera_fps=0)
            def infer(url,token,blob,sid,rotation):
                frame=decode_frame(blob)
                return dict(sequence=frame.sequence,sdk_timestamp=frame.timestamp,provider='TEST',model_ms=0),frame,0
            def second_frame():
                time.sleep(.15);blob=self.packet();h=list(HEADER.unpack_from(blob));h[5]=8
                other=path.with_suffix('.next');other.write_bytes(HEADER.pack(*h)+blob[HEADER.size:])
                # Match the native writer's retry behavior when Windows denies
                # rename during a reader's short open handle.
                deadline=time.monotonic()+.5
                while True:
                    try:os.replace(other,path);break
                    except PermissionError:
                        if time.monotonic()>deadline:raise
                        time.sleep(.002)
            producer=threading.Thread(target=second_frame);producer.start()
            with patch.dict(os.environ,{'MS01_PAIR_TOKEN':'k'*32}),patch.object(client,'request_inference',side_effect=infer),patch.object(client,'skeleton',return_value=(np.full((480,640,3),73,dtype='uint8'),[],[])):
                client.run(args,Path(d))
            producer.join(1)
            image,sequence=read_preview(out/'preview.mmap')
            self.assertEqual(sequence,8);self.assertEqual(int(image[:,640:].max()),0)

    def test_shutdown_drains_inference_before_closing_native_engine(self):
        from server import StationServer
        from protocol import encode_packet
        entered=threading.Event();release=threading.Event();closed=threading.Event()
        class Engine:
            last_metrics={};last_counts={};last_body_sources={};last_body_stability={}
            def process(self,*a,**k):entered.set();release.wait(3);return None,[],[],[]
            def close(self):closed.set()
        server=StationServer(('127.0.0.1',0),'k'*32,Engine,provider='TEST')
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        req=urllib.request.Request('http://127.0.0.1:'+str(server.server_address[1])+'/infer',data=encode_packet(self.packet()),headers={'Authorization':'Bearer '+('k'*32),'X-MS01-Session':'a'*32})
        def infer():
            with urllib.request.urlopen(req,timeout=4) as response:response.read()
        active=threading.Thread(target=infer,daemon=True);active.start()
        try:
            self.assertTrue(entered.wait(2));server.shutdown();thread.join(2)
            closer=threading.Thread(target=server.server_close,daemon=True);closer.start()
            self.assertFalse(closed.wait(.15),'Engine must remain alive until inference completes')
            release.set();active.join(3);closer.join(3);self.assertTrue(closed.is_set())
        finally:release.set();server.server_close()

    def test_authentication_and_session_reuse_over_real_http(self):
        from server import StationServer
        from protocol import encode_packet,validate_result
        calls=[];created=[]
        class Engine:
            last_metrics={};last_counts={};last_body_sources={};last_body_stability={}
            def process(self,raw,**kwargs):calls.append(raw.copy());return None,[],[],[]
            def close(self):pass
        def factory():created.append(1);return Engine()
        server=StationServer(('127.0.0.1',0),'k'*32,factory,provider='TEST')
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        url='http://127.0.0.1:'+str(server.server_address[1])
        headers={'Authorization':'Bearer '+('k'*32),'X-MS01-Session':'a'*32,'X-MS01-Rotation':'0'}
        try:
            with self.assertRaises(urllib.error.HTTPError) as error:urllib.request.urlopen(url+'/health')
            self.assertEqual(error.exception.code,401);self.assertEqual(created,[])
            for _ in range(2):
                request=urllib.request.Request(url+'/infer',data=encode_packet(self.packet()),headers=headers)
                with urllib.request.urlopen(request,timeout=3) as response:data=json.load(response)
                validate_result(data,'a'*32,7)
            self.assertEqual(len(created),1);self.assertEqual(len(calls),2)
            request=urllib.request.Request(url+'/release',data=b'',headers=headers)
            with urllib.request.urlopen(request,timeout=3) as response:data=json.load(response)
            self.assertTrue(data['released']);self.assertEqual(len(server.engines),0)
        finally:server.shutdown();thread.join(3);server.server_close()

    def test_camera_client_can_preview_without_gpu_and_clear_on_exit(self):
        from client import run
        import ms01_detail_viewer_v4  # Production initializes imports before starting the camera.
        from preview_bus import read_preview
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'latest.bin';path.write_bytes(self.packet());out=Path(d)/'output'
            args=SimpleNamespace(out=str(out),shared_frame=str(path),remote='',session='a'*32,rotate=0,seconds=.1,camera_fps=0)
            run(args,Path(d))
            stats=json.loads((out/'stats.json').read_text())
            self.assertFalse(stats['running']);self.assertEqual(stats['state'],'disconnected')
            image,sequence=read_preview(out/'preview.mmap')
            self.assertEqual(sequence,7);self.assertGreater(int(image[:,:640].max()),0)
            self.assertEqual(int(image[:,640:].max()),0)
            self.assertTrue(json.loads((out/'keypoints.json').read_text())['stale'])

    def test_capture_failure_distinguishes_stream_negotiation_and_invalid_arguments(self):
        from capture_status import capture_failure
        stream_err = capture_failure(3, '[MS01] device opened\nget stream ctrl failed: -51\n')
        self.assertEqual(stream_err['reason'], 'stream_negotiation_failed')
        self.assertIn('-51', stream_err['message'])
        arg_err = capture_failure(2, 'unknown option --camera-fps')
        self.assertEqual(arg_err['reason'], 'invalid_arguments')

if __name__=='__main__':unittest.main()
