import unittest
import numpy as np

class GpuBodyTests(unittest.TestCase):
    def test_body33_rows_use_real_wholebody_observations_and_keep_handedness(self):
        from gpu_body import to_body33,BODY33_FROM_WHOLEBODY
        points=np.arange(266,dtype=float).reshape(133,2);scores=np.linspace(.1,.9,133)
        arr=to_body33(points,scores,640,480)
        self.assertEqual(arr.shape,(33,4));self.assertEqual(len(set(BODY33_FROM_WHOLEBODY)),33)
        np.testing.assert_allclose(arr[:,:2],points[list(BODY33_FROM_WHOLEBODY)]/[640,480])
        self.assertTrue(np.all(arr[:,2]==0))
        self.assertEqual(BODY33_FROM_WHOLEBODY[17],111) # left pinky tip
        self.assertEqual(BODY33_FROM_WHOLEBODY[18],132) # right pinky tip
        self.assertEqual(BODY33_FROM_WHOLEBODY[29],19)  # left heel
        self.assertEqual(BODY33_FROM_WHOLEBODY[30],22)  # right heel

    def test_bad_wholebody_output_is_rejected_instead_of_inventing_points(self):
        from gpu_body import to_body33
        with self.assertRaises(ValueError):to_body33(np.zeros((17,2)),np.ones(17),640,480)
        points=np.zeros((133,2));points[0,0]=np.nan
        with self.assertRaises(ValueError):to_body33(points,np.ones(133),640,480)

    def test_low_detection_threshold_also_applies_to_end_to_end_detector_output(self):
        from gpu_body import decode_person_boxes
        output=np.array([[[10,20,200,420,.28],[250,30,400,430,.19]]],dtype='float32')
        boxes,scores=decode_person_boxes(output,(640,640),1.,threshold=.25)
        self.assertEqual(len(boxes),1);self.assertAlmostEqual(scores[0],.28,places=5)

    def test_confirmation_requires_multiple_current_detections_and_never_caches_coordinates(self):
        from gpu_body import PersonAdmission
        gate=PersonAdmission(required_hits=3)
        first=np.array([10.,10.,100.,300.]);second=first+[2,0,2,0]
        self.assertEqual(gate.update([first],0),[False])
        self.assertEqual(gate.update([second],.1),[False])
        self.assertEqual(gate.update([second],.2),[True])
        self.assertEqual(gate.update([],.3),[])
        self.assertEqual(gate.update([second],1.2),[False])

if __name__=='__main__':unittest.main()
