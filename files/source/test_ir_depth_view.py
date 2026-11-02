import unittest
import numpy as np

class FusionTests(unittest.TestCase):
    def test_depth_without_sdk_alignment_is_never_overlaid_on_ir(self):
        from ir_depth_view import aligned_depth
        from types import SimpleNamespace
        depth=np.ones((6,8),dtype='uint16')
        self.assertIsNone(aligned_depth(SimpleNamespace(depth=depth,depth_aligned=False)))
        self.assertIs(aligned_depth(SimpleNamespace(depth=depth,depth_aligned=True)),depth)

    def test_invalid_or_absent_depth_retains_ir_without_invented_colors(self):
        from ir_depth_view import fuse_ir_depth
        ir=np.full((6,8,3),120,dtype='uint8')
        depth=np.zeros((6,8),dtype='uint16');depth[:,4:]=65535
        image,info=fuse_ir_depth(ir,depth,.001)
        np.testing.assert_array_equal(image,ir);self.assertEqual(info['valid_pixels'],0)
        np.testing.assert_array_equal(fuse_ir_depth(ir,None,.001)[0],ir)

    def test_one_view_contains_ir_texture_and_depth_color(self):
        from ir_depth_view import fuse_ir_depth
        ir=np.full((6,8,3),80,dtype='uint8');ir[1:3]=170
        depth=np.full((6,8),1000,dtype='uint16');depth[:,4:]=3000
        image,info=fuse_ir_depth(ir,depth,.001)
        self.assertGreater(int(image[1,1].sum()),int(image[0,1].sum()))
        self.assertFalse(np.array_equal(image[0,1],image[0,6]))
        self.assertFalse(np.all(image[0,1]==image[0,1,0]))
        self.assertEqual(image.shape,ir.shape);self.assertEqual(info['unit'],'cm')

    def test_color_scale_is_fixed_and_inputs_are_not_modified(self):
        from ir_depth_view import fuse_ir_depth
        ir=np.full((6,8,3),100,dtype='uint8');depth=np.full((6,8),1000,dtype='uint16')
        original=depth.copy();a,_=fuse_ir_depth(ir,depth,.001)
        depth[5,7]=5000;b,_=fuse_ir_depth(ir,depth,.001)
        np.testing.assert_array_equal(a[0,0],b[0,0])
        np.testing.assert_array_equal(depth[:5],original[:5])
        with self.assertRaises(ValueError):fuse_ir_depth(ir,depth[:3],.001)

    def test_classic_result_becomes_one_fused_scene_with_the_same_skeleton(self):
        from ir_depth_view import fused_canvas
        ir=np.full((480,640,3),110,dtype='uint8');depth=np.full((480,640),1000,dtype='uint16')
        old=np.zeros((552,1280,3),dtype='uint8');old[32+100,640+200]=(10,240,60)
        image=fused_canvas(old,ir,depth,.001)
        self.assertEqual(image.shape,(592,640,3))
        np.testing.assert_array_equal(image[32+100,200],(10,240,60))

if __name__=='__main__':unittest.main()
