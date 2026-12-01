import unittest

class PortableStartTests(unittest.TestCase):
    def test_default_uses_cpu_when_no_gpu_provider_is_available(self):
        from portable_start import local_provider
        self.assertEqual(local_provider(['CPUExecutionProvider']),'CPUExecutionProvider')

    def test_default_uses_nvidia_cuda_when_available(self):
        from portable_start import local_provider
        self.assertEqual(local_provider(['CUDAExecutionProvider','CPUExecutionProvider']),'CUDAExecutionProvider')

    def test_cpu_is_available_only_as_explicit_diagnostic(self):
        from portable_start import local_provider
        self.assertEqual(local_provider(['CPUExecutionProvider'],cpu=True),'CPUExecutionProvider')

    def test_offline_default_starts_recognition_and_not_only_preview(self):
        from portable_start import viewer_options
        options=viewer_options('CPUExecutionProvider',[])
        self.assertIn('--native-capture',options)
        self.assertIn('--hand-backend',options)
        self.assertEqual(options[options.index('--hand-backend')+1],'rtmpose')
        self.assertEqual(options[options.index('--pose-backend')+1],'auto')

    def test_gpu_default_keeps_mediapipe_body_and_gpu_hands(self):
        from portable_start import viewer_options
        for provider in ('CUDAExecutionProvider','DmlExecutionProvider'):
            options=viewer_options(provider,[])
            self.assertEqual(options[options.index('--pose-backend')+1],'auto')
            self.assertEqual(options[options.index('--hand-backend')+1],'rtmpose')
            self.assertEqual(options[options.index('--hand-budget')+1],'8')

    def test_auto_body_backend_is_mediapipe_without_gpu(self):
        from portable_start import resolve_body_backend
        self.assertEqual(resolve_body_backend('auto','CPUExecutionProvider'),'mediapipe')

    def test_auto_body_backend_uses_gpu_only_when_fast_enough(self):
        from unittest.mock import patch
        import portable_start
        with patch.object(portable_start,'probe_onnx_body_ms',return_value=180.0):
            self.assertEqual(portable_start.resolve_body_backend('auto','DmlExecutionProvider'),'rtmw')
        with patch.object(portable_start,'probe_onnx_body_ms',return_value=582.0):
            # Too slow for RTMW, but still a GPU model: YOLO, never MediaPipe/CPU.
            self.assertEqual(portable_start.resolve_body_backend('auto','DmlExecutionProvider'),'yolo')

    def test_auto_body_backend_degrades_when_probe_fails(self):
        from unittest.mock import patch
        import portable_start
        with patch.object(portable_start,'probe_onnx_body_ms',side_effect=RuntimeError('no model')):
            self.assertEqual(portable_start.resolve_body_backend('auto','DmlExecutionProvider'),'yolo')

    def test_explicit_body_backend_is_still_honoured_for_experiments(self):
        from portable_start import resolve_body_backend
        self.assertEqual(resolve_body_backend('rtmw','CPUExecutionProvider'),'rtmw')
        self.assertEqual(resolve_body_backend('yolo','CPUExecutionProvider'),'yolo')

    def test_image_validation_does_not_open_usb_camera(self):
        from portable_start import viewer_options
        options=viewer_options('CPUExecutionProvider',['--image','fixture.pgm','--headless'])
        self.assertNotIn('--native-capture',options)
        self.assertIn('fixture.pgm',options)

if __name__=='__main__':unittest.main()
