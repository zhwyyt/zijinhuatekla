import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from audit_instance_geometry import base_form, openings, separation


def square(z, side):
    return [[-side,-side,z], [side,-side,z], [side,side,z], [-side,side,z]]


def ring_slab():
    lower, upper = square(0,2), square(3,2)
    faces = [{"id": name, "normal": [0,0,sign], "loops": [
        {"id": "inner", "vertices": rim},
        {"id": "outer", "vertices": square(z,5)}]}
        for name, sign, z, rim in [("top",1,3,upper), ("bottom",-1,0,lower)]]
    for i in range(4):
        j=(i+1)%4
        faces.append({"id": f"wall{i}", "loops": [{"id":"side", "vertices":[lower[i],lower[j],upper[j],upper[i]]}]})
    return faces


class InstanceGeometryTests(unittest.TestCase):
    def test_two_rims_and_one_wall_set_mean_one_square_through_hole(self):
        found=openings(ring_slab())
        self.assertEqual(len(found),1)
        self.assertTrue(found[0]["through"])
        self.assertIn("矩形", found[0]["rims"][0]["shape"])
        self.assertEqual(len(found[0]["walls"]),4)

    def test_ambiguous_adjacency_records_face_and_preserves_other_rim(self):
        faces = ring_slab()
        faces[0]["loops"][0]["vertices"][0] = [-1.5, -2, 3]
        issues = []
        result = openings(faces, issues)
        self.assertTrue(issues[0]["ambiguousEdges"])
        self.assertEqual(issues[0]["loopId"], "inner")
        self.assertEqual(len(result), 1)
        self.assertFalse(result[0]["through"])

    def test_single_rim_does_not_prove_through_hole(self):
        found=openings([f for f in ring_slab() if f["id"]!="bottom"])
        self.assertFalse(found[0]["through"])

    def test_polybeam_collinear_controls_do_not_imply_a_bend(self):
        points=[[0,0,0],[50,0,0],[80,0,0],[130,0,0]]
        native={"contourPoints":points,"contourFeatures":[{"chamferType":"CHAMFER_NONE"} for p in points]}
        family,_,segments=base_form({"kind":"PolyBeam","profile":"PL10*50","native":native})
        self.assertEqual(family,"直板")
        self.assertEqual(len(segments),3)

    def test_separating_plane_is_positive_evidence_only(self):
        def faces(z):
            return [{"normal":[0,0,1],"loops":[{"vertices":square(z,2)}]}]
        self.assertAlmostEqual(separation(faces(0),faces(10)),10)
        self.assertIsNone(separation(faces(0),faces(0)))

