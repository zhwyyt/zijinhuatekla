import copy
import unittest

import numpy as np

from test_native_section_trial import prism, rectangle, field
from zijinhua_tekla.classifiers.native_section_trial import prepare_part
from zijinhua_tekla.classifiers.direction_groups import analyze_direction_groups, surface_moments


class DirectionGroupTests(unittest.TestCase):
    def test_box_surface_moments_match_analytic_integrals(self):
        part = prepare_part("p", prism("p", rectangle(0, 0, 100, 300)))
        center, covariance, area = surface_moments(part)
        a, b, c = 100, 300, 2000
        expected_area = 2*(a*b+a*c+b*c)
        expected = [(2*y*z*x*x/4 + 2*x*(y+z)*x*x/12)/expected_area
                    for x, y, z in [(a, b, c), (b, a, c), (c, a, b)]]
        np.testing.assert_allclose(center, [50, 150, 1000], atol=1e-8)
        self.assertAlmostEqual(expected_area, area)
        np.testing.assert_allclose(covariance, np.diag(expected), atol=1e-7)

    def test_same_shape_extra_edge_vertices_do_not_change_direction(self):
        evidence = prism("p", rectangle(0, 0, 100, 300))
        before = prepare_part("p", evidence)
        a, b = [0, 0, 0], [0, 0, 2000]
        extra = [[0, 0, float(2000*t)] for t in np.linspace(.01, .2, 20)]
        for face in evidence["value"]["finalSolid"]["value"]["faces"]["value"]:
            for loop in face["loops"]["value"]:
                vertices = loop["vertices"]["value"]
                replaced = []
                for left, right in zip(vertices, vertices[1:]+vertices[:1]):
                    replaced.append(left)
                    if left == a and right == b:
                        replaced.extend(extra)
                    elif left == b and right == a:
                        replaced.extend(reversed(extra))
                loop["vertices"]["value"] = replaced
        after = prepare_part("p", evidence)
        self.assertEqual("PLANAR_SHELL_READY", after["state"])
        for original, changed in zip(surface_moments(before), surface_moments(after)):
            np.testing.assert_allclose(original, changed, atol=1e-7)
        first = analyze_direction_groups([before])["rows"][0]["direction"]
        second = analyze_direction_groups([after])["rows"][0]["direction"]
        np.testing.assert_allclose(first, second, atol=1e-10)

    def test_face_triangulation_preserves_moments(self):
        evidence = prism("p", rectangle(0, 0, 100, 300))
        before = prepare_part("p", evidence)
        faces = evidence["value"]["finalSolid"]["value"]["faces"]["value"]
        triangles = []
        for face in faces:
            v = face["loops"]["value"][0]["vertices"]["value"]
            for i in (1, 2):
                triangle = copy.deepcopy(face)
                triangle["id"] += str(i)
                triangle["loops"] = field([{"vertices": field([v[0], v[i], v[i+1]])}])
                triangles.append(triangle)
        evidence["value"]["finalSolid"]["value"]["faces"]["value"] = triangles
        after = prepare_part("p", evidence)
        self.assertEqual("PLANAR_SHELL_READY", after["state"])
        for a, b in zip(surface_moments(before), surface_moments(after)):
            np.testing.assert_allclose(a, b, atol=1e-7)

    def test_void_faces_are_subtracted_from_surface_area(self):
        part = prepare_part("tube", prism("tube", rectangle(-100, -100, 100, 100),
                                          inner=rectangle(-90, -90, 90, 90)))
        center, _, area = surface_moments(part)
        self.assertAlmostEqual(2*(40000-32400)+(800+720)*2000, area)
        np.testing.assert_allclose(center, [0, 0, 1000], atol=1e-8)

    def test_rotation_and_large_translation_transform_candidate(self):
        theta = np.deg2rad(27)
        rotation = np.array([[np.cos(theta), 0, np.sin(theta)], [0, 1, 0], [-np.sin(theta), 0, np.cos(theta)]])
        part = prepare_part("p", prism("p", rectangle(0, 0, 100, 300), rotation=rotation,
                                        shift=np.array([30000., 80000., -40000.])))
        row = analyze_direction_groups([part])["rows"][0]
        np.testing.assert_allclose(row["direction"], rotation[:, 2], atol=1e-9)

    def test_symmetric_shape_is_unresolved_and_not_grouped(self):
        cube = prepare_part("c", prism("c", rectangle(0, 0, 100, 100), length=100))
        result = analyze_direction_groups([cube])
        self.assertEqual("NON_UNIQUE_SHAPE_DIRECTION", result["rows"][0]["reason"])
        self.assertEqual([], result["groups"])
        self.assertIsNone(result["globalCandidate"]["direction"])

    def test_all_groups_keep_members_and_gaps_without_spatial_claim(self):
        parts = [prepare_part("a", prism("a", rectangle(0, 0, 10, 20), length=100)),
                 prepare_part("b", prism("b", rectangle(1000, 0, 1010, 20), length=100, shift=np.array([0, 0, 200])))]
        result = analyze_direction_groups(parts)
        group = result["groups"][0]
        self.assertEqual({"a", "b"}, set(group["supportIds"]))
        self.assertAlmostEqual(200, group["coverageMm"])
        self.assertAlmostEqual(300, group["envelopeSpanMm"])
        self.assertAlmostEqual(100, group["totalGapMm"])
        self.assertEqual("DIRECTION_GROUP_ONLY", group["state"])
        for part in parts:
            part["position"] = "RENAMED"
        self.assertEqual(result["groups"], analyze_direction_groups(parts[::-1])["groups"])

    def test_missing_geometry_stays_in_instance_accounting(self):
        part = {"partId": "missing", "state": "UNRESOLVED", "reason": "UNAVAILABLE"}
        result = analyze_direction_groups([part])
        self.assertEqual(1, len(result["rows"]))
        self.assertEqual([], result["groups"])

    def test_whole_part_descriptor_never_claims_local_geometry_step_accepted(self):
        part = prepare_part("p", prism("p", rectangle(0, 0, 100, 300)))
        result = analyze_direction_groups([part])
        self.assertEqual("WHOLE_PART_SUMMARY", result["rows"][0]["directionScope"])
        self.assertEqual("NOT_ANALYZED", result["rows"][0]["localDirectionsState"])
        self.assertEqual("NOT_ACCEPTED", result["stepAcceptance"])
        self.assertFalse(result["bodyGroupingAllowed"])


if __name__ == "__main__":
    unittest.main()
