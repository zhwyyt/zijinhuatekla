import math
import unittest

from zijinhua_tekla import tolerances as tol


class ToleranceTableTest(unittest.TestCase):
    """Values must match section 1.2 of the 2026-11-26 tolerance design."""

    def test_fixed_values(self):
        self.assertEqual((tol.MEASURE_MM, tol.MEASURE_DEG), (0.1, 0.01))
        self.assertEqual(tol.PARALLEL_DEG, 0.1)
        self.assertEqual(tol.COPLANAR_MM, 1.0)
        self.assertEqual(tol.CONTACT_GAP_MM, 3.0)
        self.assertEqual(tol.BEVEL_MIN_MM, 1.0)
        self.assertEqual(tol.ARC_STRIP_FLAT_MM, 1.0)
        self.assertEqual(tol.FOLD_TURN_DEG, 0.1)
        self.assertEqual(tol.RIGHT_ANGLE_DEG, 0.1)
        self.assertEqual((tol.CUT_FACE_MM, tol.CUT_FACE_DEG), (1.0, 0.1))
        self.assertEqual(tol.CUT_SEPARATION_MM, 1.0)

    def test_angle_helpers(self):
        self.assertAlmostEqual(tol.PARALLEL_COS, math.cos(math.radians(0.1)))
        self.assertAlmostEqual(tol.PARALLEL_SIN, math.sin(math.radians(0.1)))

    def test_scaled_values(self):
        self.assertEqual(tol.thickness_match_mm(10), 1.0)
        self.assertAlmostEqual(tol.thickness_match_mm(40), 2.0)
        self.assertEqual(tol.radius_fit_mm(20), 0.5)
        self.assertAlmostEqual(tol.radius_fit_mm(100), 1.0)
        self.assertEqual(tol.main_length_tie_mm(500), 10.0)
        self.assertAlmostEqual(tol.main_length_tie_mm(12000), 120.0)


if __name__ == "__main__":
    unittest.main()
