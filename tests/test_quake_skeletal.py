"""Synthetic, asset-free MD5 loader checks."""
import unittest
import numpy as np
from mapforge.quake.skeletal import load

HEADER=b'MD5Version 10 commandline "" '
MESH=HEADER+b"""
numJoints 2 numMeshes 1 joints {
 "root" -1 ( 0 0 0 ) ( 0 0 0 )
 "hand" 0 ( 1 0 0 ) ( 0 0 0 )
}
mesh {
 shader "ignored"
 numverts 3
 vert 0 ( 0 0 ) 0 1
 vert 1 ( 1 0 ) 1 1
 vert 2 ( 0 1 ) 2 2
 numtris 1 tri 0 0 1 2
 numweights 4
 weight 0 0 1 ( 0 0 0 )
 weight 1 1 1 ( 1 0 0 )
 weight 2 0 .25 ( 0 1 0 )
 weight 3 1 .75 ( 0 1 0 )
}"""
ANIM=HEADER+b"""
numFrames 2 numJoints 2 frameRate 12 numAnimatedComponents 2
hierarchy { "root" -1 33 0 "hand" 0 0 0 }
bounds { ( 0 0 0 ) ( 2 1 0 ) ( 3 -2 0 ) ( 4 0 0 ) }
baseframe {
 ( 0 0 0 ) ( 0 0 0 )
 ( 1 0 0 ) ( 0 0 0 )
}
frame 0 { 0 0 }
frame 1 { 3 .7071067811865476 }
"""


class SkeletalTest(unittest.TestCase):
    def test_parent_rotation_translation_and_blending(self):
        points,uv,tri,info=load(MESH,ANIM,2)
        np.testing.assert_allclose(points,[[[0,0,0],[2,0,0],[.75,1,0]],
                                          [[3,0,0],[3,-2,0],[4,-.75,0]]],atol=1e-6)
        self.assertEqual(info['joints'],2)
        self.assertEqual(tri.tolist(),[[0,1,2]])
        self.assertEqual(uv[1].tolist(),[1,0])

    def test_reject_incompatible_data(self):
        for mesh,anim,n in [(MESH,ANIM,1),(MESH,ANIM[:-3],2),
                            (MESH,ANIM.replace(b'hand',b'tail'),2),
                            (MESH.replace(b'.75',b'.3'),ANIM,2),
                            (MESH.replace(b'.25',b'nan'),ANIM,2),
                            (MESH.replace(b'hand" 0',b'hand" 1'),ANIM,2)]:
            with self.assertRaises(ValueError):
                load(mesh,anim,n)
