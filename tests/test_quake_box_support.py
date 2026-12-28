"""Synthetic brush regressions. Run with python -m unittest discover -s tests -p test_quake_box_support.py."""
import math
import unittest
from mapforge.quake.rbsp import box_support


class BoxSupport(unittest.TestCase):
    def test_diagonal_bridge_mouth(self):
        # The two diagonal walls leave a 64-unit opening, with room for
        # a 32-unit player. Expanding loose axial limits closed the gap.
        bounds=(-160.,160.,0.,368.,-24.,132.)
        t=math.sqrt(.5)
        for side in (-1,1):
            box,edges=box_support(bounds,[(side*t,t,0.,-32*t)])
            self.assertAlmostEqual(box[1 if side>0 else 0],-side*32.)
            self.assertAlmostEqual(box[3],128.)
            self.assertFalse(edges)

    def test_compound_slope(self):
        # z <= x and z >= y implies y <= x after projection along z.
        t=math.sqrt(.5)
        box,edges=box_support((-4.,4.,-4.,4.,-4.,4.),
                              [(-t,0.,t,0.),(0.,t,-t,0.)])
        self.assertEqual(box,[-4.,4.,-4.,4.,-4.,4.])
        self.assertTrue(any(math.dist(n,(-t,t,0.))<1e-6 and abs(d)<1e-6
                            for n,d in edges))

    def test_empty_cell(self):
        box,_=box_support((0.,4.,0.,4.,0.,4.),[(1.,1.,0.,-1.)])
        self.assertIsNone(box)

    def test_sloped_roof(self):
        box,_=box_support((1.,4.,1.,4.,1.,4.),[(1.,1.,1.,4.)])
        self.assertEqual(box,[1.,2.,1.,2.,1.,2.])
