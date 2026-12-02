import unittest
import numpy as np
from live_frames import Frame,decode_frame

class FrameAdaptationTests(unittest.TestCase):
    def test_1280_ir_and_depth_are_scaled_together_without_averaging_ranges(self):
        from frame_adaptation import fit_frame
        ir=np.full((960,1280),100,dtype='uint16')
        depth=np.arange(960*1280,dtype='uint16').reshape(960,1280)
        confidence=np.ones((960,1280),dtype='float32')
        frame=Frame(17,23,31,ir,depth,confidence,.001,True)
        fitted=fit_frame(frame)
        self.assertEqual(fitted.ir.shape,(480,640));self.assertEqual(fitted.depth.shape,(480,640))
        self.assertEqual(fitted.depth[10,20],depth[20,40])
        self.assertEqual(fitted.sequence,17);self.assertEqual(fitted.timestamp,23)
        self.assertTrue(fitted.depth_aligned);self.assertEqual(fitted.depth_scale_m,.001)

    def test_fitted_transport_roundtrips_paired_planes_and_timestamps(self):
        from frame_adaptation import fit_frame,frame_packet
        frame=Frame(3,5,7,np.full((960,1280),11,dtype='uint16'),np.full((960,1280),1234,dtype='uint16'),None,.001,True)
        result=decode_frame(frame_packet(fit_frame(frame)))
        self.assertEqual(result.ir.shape,(480,640));self.assertTrue(np.all(result.depth==1234))
        self.assertEqual((result.sequence,result.timestamp,result.captured_ns),(3,5,7))

    def test_unexpected_aspect_is_rejected_instead_of_stretching_alignment(self):
        from frame_adaptation import fit_frame
        with self.assertRaises(ValueError):fit_frame(Frame(1,1,1,np.zeros((480,1280),dtype='uint16')))

if __name__=='__main__':unittest.main()
