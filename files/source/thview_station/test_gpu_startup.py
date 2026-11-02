"""GPU readiness means executed model kernels, not just a registered provider."""
import json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch,MagicMock
import numpy as np


class GpuStartupTests(unittest.TestCase):
    def test_gpu_warmup_execution_failure_is_reported_as_gpu_unavailable(self):
        from gpu_proof import prove_session
        from gpu_runtime import GpuInitializationError
        session=MagicMock();session.get_providers.return_value=['CUDAExecutionProvider']
        session.get_inputs.return_value=[type('Input',(),dict(name='input',shape=[1,3,16,16],type='tensor(float)'))()]
        session.run.side_effect=RuntimeError('device failed during first kernel')
        with self.assertRaises(GpuInitializationError):prove_session(session,'CUDAExecutionProvider')

    def test_sessions_disable_runtime_fallback_after_gpu_initialization(self):
        from gpu_runtime import create_session
        session=MagicMock();session.get_providers.return_value=['CUDAExecutionProvider','CPUExecutionProvider']
        ort=MagicMock();ort.get_available_providers.return_value=['CUDAExecutionProvider','CPUExecutionProvider']
        ort.InferenceSession.return_value=session
        create_session('model.onnx',ort,choice='cuda')
        session.disable_fallback.assert_called_once()

    def test_profile_counts_only_real_kernel_provider_events(self):
        from gpu_proof import profile_counts
        events=[dict(cat='Node',args=dict(provider='CUDAExecutionProvider')),
                dict(cat='Node',args=dict(provider='CPUExecutionProvider')),
                dict(cat='Session',args=dict(provider='CUDAExecutionProvider'))]
        self.assertEqual(profile_counts(events),{'CUDAExecutionProvider':1,'CPUExecutionProvider':1})

    def test_gpu_ready_rejects_cpu_only_execution_even_when_provider_is_registered(self):
        from gpu_proof import prove_session
        with tempfile.TemporaryDirectory() as folder:
            profile=Path(folder)/'profile.json';profile.write_text(json.dumps([
                dict(cat='Node',args=dict(provider='CPUExecutionProvider'))]))
            model=MagicMock()
            model.get_providers.return_value=['CUDAExecutionProvider','CPUExecutionProvider']
            model.get_inputs.return_value=[type('Input',(),dict(name='input',shape=[1,3,16,16],type='tensor(float)'))()]
            model.end_profiling.return_value=str(profile)
            with self.assertRaisesRegex(RuntimeError,'No verified'):
                prove_session(model,'CUDAExecutionProvider')
            model.run.assert_called_once()

    def test_rtmw_engine_does_not_load_cpu_mediapipe_pose_or_hand_models(self):
        import ms01_detail_viewer_v4 as detail
        with patch('rtm_hand21.RTMHand21') as hand, patch('gpu_body.RtmwBody') as body, \
             patch.object(detail.vision.PoseLandmarker,'create_from_options',side_effect=AssertionError('CPU pose loaded')), \
             patch.object(detail.vision.HandLandmarker,'create_from_options',side_effect=AssertionError('CPU hand loaded')):
            engine=detail.DetailEngine(hands_only=True,hand_backend='rtmpose',pose_backend='rtmw',hand_budget=8)
            self.assertIsNone(engine.pose);self.assertIsNone(engine.hand)
            self.assertIs(engine.yolo_body,body.return_value)
            self.assertIs(engine.hand21_backend,hand.return_value)
            engine.close()

    def test_mediapipe_body_proves_only_onnx_hand_models(self):
        # Default rollback build: body is MediaPipe CPU, so the GPU proof must
        # not claim a body model ran on the GPU.
        from gpu_proof import prove_engine
        engine=MagicMock();engine.yolo_body=None
        engine.hand21_backend.det.session=MagicMock();engine.hand21_backend.pose.session=MagicMock()
        with tempfile.TemporaryDirectory() as folder, \
             patch('gpu_proof.prove_session',side_effect=lambda session,provider:dict(provider=provider,kernel_events={provider:1},warmup_ms=1.,profile='p')), \
             patch('gpu_proof.nvidia_devices',return_value=[]):
            report=prove_engine(engine,'DmlExecutionProvider',str(Path(folder)/'gpu.json'))
        self.assertEqual(set(report['models']),{'hand_detector','hand_pose'})
        self.assertIn('MediaPipe',report['body_stage'])

    def test_onnx_body_still_proven_when_explicitly_selected(self):
        from gpu_proof import prove_engine
        engine=MagicMock();engine.yolo_body=MagicMock();engine.yolo_body.det.session=MagicMock()
        engine.yolo_body.pose.session=MagicMock()
        engine.hand21_backend.det.session=MagicMock();engine.hand21_backend.pose.session=MagicMock()
        with tempfile.TemporaryDirectory() as folder, \
             patch('gpu_proof.prove_session',side_effect=lambda session,provider:dict(provider=provider,kernel_events={provider:1},warmup_ms=1.,profile='p')), \
             patch('gpu_proof.nvidia_devices',return_value=[]):
            report=prove_engine(engine,'DmlExecutionProvider',str(Path(folder)/'gpu.json'))
        self.assertEqual(set(report['models']),{'body_detector','body_pose','hand_detector','hand_pose'})
        self.assertNotIn('MediaPipe',report['body_stage'])

if __name__=='__main__':unittest.main()
