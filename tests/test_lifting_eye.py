import unittest

import numpy as np

from zijinhua_tekla.geometry_facts.lug_profile import ring_arcs
from zijinhua_tekla.t3.judge.plate_joint_roles import lifting_eye


def lug_outline(head, eye, height, slit):
    """Base on y=0, rounded head of radius `head`, eye of radius `eye` opened to the base by a slit."""
    top = [(head*np.cos(a), height + head*np.sin(a)) for a in np.linspace(0, np.pi, 15)]
    start = np.arcsin(slit/2/eye)
    ring = [(-slit/2, 0)]
    ring += [(eye*np.sin(a), height - eye*np.cos(a)) for a in np.linspace(-np.pi + start, np.pi - start, 24)[::-1]]
    ring += [(slit/2, 0), (head, 0)] + top + [(-head, 0)]
    return np.array(ring)


def facts(arcs):
    pairs = [dict(concave=i, convex=j, centerOffsetMm=float(np.linalg.norm(np.subtract(a["centerMm"], b["centerMm"]))))
             for i, a in enumerate(arcs) if a["kind"] == "CONCAVE" for j, b in enumerate(arcs) if b["kind"] == "CONVEX"]
    return dict(host="flange", hostFace="F1", feet=["F2"], arcs=arcs, arcPairs=pairs)


class LiftingEyeTests(unittest.TestCase):
    def test_concentric_eye_and_head_at_any_size(self):
        # T2-5B-211 / T3-DR-6 (R45, r15, centre 40 mm up) and T3-DR-1 (R60, r20, 60 mm up).
        for head, eye, height, slit in ((45, 15, 40, 5), (60, 20, 60, 8), (450, 150, 400, 50)):
            with self.subTest(head=head):
                arcs = ring_arcs(lug_outline(head, eye, height, slit))
                self.assertEqual(sorted(a["kind"] for a in arcs), ["CONCAVE", "CONVEX"])
                proof = lifting_eye(facts(arcs))
                self.assertAlmostEqual(proof["eyeRadiusMm"], eye, places=3)
                self.assertAlmostEqual(proof["headRadiusMm"], head, places=3)
                self.assertAlmostEqual(proof["eyeHeightMm"], height, places=3)

    def test_closed_eye_hole(self):
        hole = [(15*np.cos(a), 40 + 15*np.sin(a)) for a in np.linspace(0, 2*np.pi, 24, endpoint=False)]
        arcs = ring_arcs(lug_outline(45, 15, 40, 5)[-17:])  # head only, no eye notch
        arcs += ring_arcs(hole, closed_hole=True)
        self.assertEqual(lifting_eye(facts(arcs))["eyeSweepDeg"], 360)

    def test_rejects_offset_low_or_shallow_eye_and_missing_head(self):
        arcs = ring_arcs(lug_outline(45, 15, 40, 5))
        eye = next(a for a in arcs if a["kind"] == "CONCAVE")
        head = next(a for a in arcs if a["kind"] == "CONVEX")
        for change in (dict(centerMm=[eye["centerMm"][0] + 3, eye["centerMm"][1]]),
                       dict(centerMm=[eye["centerMm"][0], 10.0]),
                       dict(sweepDeg=120.0)):
            with self.subTest(change=change):
                self.assertIsNone(lifting_eye(facts([dict(eye, **change), head])))
        self.assertIsNone(lifting_eye(facts([eye])))
        self.assertIsNone(lifting_eye(facts([eye, dict(head, radiusMm=10.0)])))


if __name__ == "__main__":
    unittest.main()
