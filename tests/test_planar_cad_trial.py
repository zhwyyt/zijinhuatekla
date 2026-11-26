"""Optional OCP experiment tests. Run with the isolated trial package path."""
import copy
import importlib.util
import unittest

import numpy as np

from test_native_section_trial import prism, rectangle
from zijinhua_tekla.classifiers.native_section_trial import prepare_part

OCP_AVAILABLE = importlib.util.find_spec("OCP") is not None
if OCP_AVAILABLE:
    from tools.planar_cad_trial import build_solid, kernel_section


@unittest.skipUnless(OCP_AVAILABLE, "isolated OCP trial dependency not on Python path")
class PlanarCadTrialTests(unittest.TestCase):
    def test_rectangular_volume_area_and_section_are_analytic(self):
        part = prepare_part("plate", prism("plate", rectangle(0, 0, 200, 400), length=10))
        solid, _, report = build_solid(part)
        self.assertAlmostEqual(800000, report["volumeMm3"], places=4)
        self.assertAlmostEqual(172000, report["areaMm2"], places=4)
        section, _ = kernel_section(solid, [0, 0, 1], 0)
        self.assertAlmostEqual(80000, section.area, places=4)

    def test_through_hole_survives_faces_volume_and_section(self):
        part = prepare_part("hole", prism("hole", rectangle(0, 0, 200, 400), length=10,
                                          inner=rectangle(30, 30, 60, 80)))
        solid, _, report = build_solid(part)
        self.assertAlmostEqual(785000, report["volumeMm3"], places=4)
        self.assertAlmostEqual(170600, report["areaMm2"], places=4)
        self.assertEqual(2, sum(f["ringCount"] == 2 for f in report["faceChecks"]))
        section, _ = kernel_section(solid, [0, 0, 1], 0)
        self.assertEqual(1, len(section.interiors))
        self.assertAlmostEqual(78500, section.area, places=4)

    def test_oblique_cut_solid_does_not_require_rectangular_plate(self):
        part = prepare_part("cut", prism("cut", [(0, 0), (200, 0), (180, 10), (0, 10)], length=400))
        solid, _, report = build_solid(part)
        self.assertAlmostEqual(760000, report["volumeMm3"], places=4)
        section, _ = kernel_section(solid, [0, 0, 1], 0)
        self.assertAlmostEqual(1900, section.area, places=4)

    def test_missing_face_is_rejected(self):
        evidence = prism("open", rectangle(0, 0, 200, 400), length=10)
        evidence["value"]["finalSolid"]["value"]["faces"]["value"].pop()
        with self.assertRaisesRegex(ValueError, "SOURCE_SHELL_NOT_READY"):
            build_solid(prepare_part("open", evidence))

    def test_model_tolerance_does_not_authorize_silent_plane_repair(self):
        evidence = prism("warped", rectangle(0, 0, 200, 400), length=10)
        for face in evidence["value"]["finalSolid"]["value"]["faces"]["value"]:
            for loop in face["loops"]["value"]:
                for p in loop["vertices"]["value"]:
                    if p == [200, 400, 10]:
                        p[2] += .03
        part = prepare_part("warped", evidence)
        self.assertEqual("PLANAR_SHELL_READY", part["state"])
        with self.assertRaisesRegex(ValueError, "FACE_NOT_PLANAR"):
            build_solid(part)

    def test_large_translation_preserves_measurements(self):
        evidence = prism("p", rectangle(0, 0, 200, 400), length=10)
        moved = copy.deepcopy(evidence)
        shift = np.array([30000., 80000., -40000.])
        for face in moved["value"]["finalSolid"]["value"]["faces"]["value"]:
            for loop in face["loops"]["value"]:
                loop["vertices"]["value"] = (np.array(loop["vertices"]["value"])+shift).tolist()
        _, origin1, a = build_solid(prepare_part("p", evidence))
        _, origin2, b = build_solid(prepare_part("p", moved))
        np.testing.assert_allclose(origin2-origin1, shift)
        self.assertAlmostEqual(a["volumeMm3"], b["volumeMm3"], places=4)
        self.assertAlmostEqual(a["areaMm2"], b["areaMm2"], places=4)


if __name__ == "__main__":
    unittest.main()
