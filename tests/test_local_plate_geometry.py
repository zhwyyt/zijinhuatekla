import copy
import json
from pathlib import Path
import unittest

import numpy as np
from shapely.geometry import LineString, Polygon
from shapely.ops import unary_union

from test_native_section_trial import prism, rectangle, field
from zijinhua_tekla.classifiers.native_section_trial import prepare_part
from zijinhua_tekla.classifiers.local_plate_geometry import analyze_local_plate_geometry


def folded_evidence(path=None, width=100, thickness=10):
    path = path or [(0, 0), (200, 0), (400, 35)]
    section = LineString(path).buffer(thickness/2, cap_style=2, join_style=2)
    return prism("anonymous", list(section.exterior.coords)[:-1], length=width)


def analyze(evidence):
    return analyze_local_plate_geometry(prepare_part("anonymous", evidence))


class LocalPlateGeometryTests(unittest.TestCase):
    def test_flat_plate_keeps_one_local_region(self):
        result = analyze(prism("anonymous", rectangle(0, 0, 200, 400), length=10))
        self.assertEqual("FLAT_PLATE_GEOMETRY", result["shapeType"])
        self.assertAlmostEqual(10, result["thicknessMm"])
        self.assertEqual(1, len(result["localSegments"]))
        self.assertFalse(result["bodyGroupingAllowed"])

    def test_hole_is_preserved_in_final_plate(self):
        result = analyze(prism("anonymous", rectangle(0, 0, 200, 400), length=10,
                               inner=rectangle(30, 30, 60, 80)))
        self.assertEqual("FLAT_PLATE_GEOMETRY", result["shapeType"])
        self.assertEqual(2, len(result["sectionRegion"]["coordinates"]))

    def test_planar_end_chamfer_is_not_a_fold(self):
        shape = [(0, 0), (170, 0), (200, 30), (200, 400), (0, 400)]
        result = analyze(prism("anonymous", shape, length=10))
        self.assertEqual("FLAT_PLATE_GEOMETRY", result["shapeType"])
        self.assertEqual(1, len(result["localSegments"]))

    def test_two_fold_panels_keep_distinct_directions_and_parent(self):
        result = analyze(folded_evidence())
        self.assertEqual("FOLDED_PLATE_GEOMETRY", result["shapeType"])
        self.assertEqual(2, len(result["localSegments"]))
        self.assertAlmostEqual(10, result["thicknessMm"])
        self.assertAlmostEqual(np.rad2deg(np.arctan2(35, 200)), result["foldAnglesDeg"][0], places=4)
        self.assertEqual(1, len(result["foldRelations"]))
        relation = result["foldRelations"][0]
        self.assertEqual([s["localSegmentId"] for s in result["localSegments"]], relation["segmentIds"])
        self.assertEqual("SAME_PART_GEOMETRIC_FOLD", relation["relationType"])
        for segment in result["localSegments"]:
            self.assertEqual("anonymous", segment["parentPartId"])
            self.assertTrue(all(segment["broadFaceIds"]))
            self.assertEqual(2, len(segment["regionCaps"]))

    def test_multiple_folds_are_not_collapsed(self):
        result = analyze(folded_evidence([(0, 0), (300, 0), (300, 100), (500, 100)], width=200))
        self.assertEqual("FOLDED_PLATE_GEOMETRY", result["shapeType"])
        self.assertEqual(3, len(result["localSegments"]))
        np.testing.assert_allclose(result["foldAnglesDeg"], [90, 90], atol=1e-4)

    def test_tapered_solid_is_not_a_folded_plate(self):
        result = analyze(prism("anonymous", [(0, 0), (100, 0), (100, 10), (0, 20)], length=2000))
        self.assertEqual("UNRESOLVED", result["shapeType"])

    def test_thickness_bevel_does_not_create_a_second_panel(self):
        section = [(0, 0), (200, 0), (200, 3), (193, 10), (0, 10)]
        result = analyze(prism("anonymous", section, length=400))
        self.assertEqual("UNRESOLVED", result["shapeType"])
        self.assertEqual([], result["localSegments"])

    def test_square_plate_preserves_direction_ambiguity(self):
        result = analyze(prism("anonymous", rectangle(0, 0, 200, 200), length=10))
        self.assertEqual("FLAT_PLATE_GEOMETRY", result["shapeType"])
        self.assertEqual("NON_UNIQUE", result["localSegments"][0]["directionState"])

    def test_name_runtime_profile_do_not_decide_fold(self):
        evidence = folded_evidence()
        before = analyze(evidence)
        evidence["value"]["runtimeType"] = "ContourPlate"
        evidence["value"]["profile"] = field("UNKNOWN")
        evidence["value"]["reports"]["PART_POS"] = field("NOT-T3")
        after = analyze(evidence)
        self.assertEqual(before["shapeType"], after["shapeType"])
        self.assertEqual(before["localSegments"], after["localSegments"])

    def test_rotation_translation_preserve_fold_geometry(self):
        evidence = folded_evidence()
        original = analyze(evidence)
        theta = np.deg2rad(31)
        rot = np.array([[1, 0, 0], [0, np.cos(theta), -np.sin(theta)], [0, np.sin(theta), np.cos(theta)]])
        shift = np.array([31000, 55000, 22000])
        for face in evidence["value"]["finalSolid"]["value"]["faces"]["value"]:
            face["normal"]["value"] = (rot @ face["normal"]["value"]).tolist()
            for loop in face["loops"]["value"]:
                loop["vertices"]["value"] = (np.array(loop["vertices"]["value"]) @ rot.T+shift).tolist()
        result = analyze(evidence)
        self.assertEqual("FOLDED_PLATE_GEOMETRY", result["shapeType"])
        self.assertAlmostEqual(original["thicknessMm"], result["thicknessMm"], places=4)
        np.testing.assert_allclose(original["foldAnglesDeg"], result["foldAnglesDeg"], atol=1e-4)

    def test_cap_face_triangulation_and_reversal_preserve_plate(self):
        evidence = prism("anonymous", rectangle(0, 0, 200, 400), length=10)
        faces = evidence["value"]["finalSolid"]["value"]["faces"]["value"]
        triangles = []
        for face in faces:
            vertices = face["loops"]["value"][0]["vertices"]["value"]
            for i in (1, 2):
                triangle = copy.deepcopy(face)
                triangle["id"] += str(i)
                triangle["loops"] = field([{"vertices": field([vertices[i+1], vertices[i], vertices[0]])}])
                triangles.append(triangle)
        evidence["value"]["finalSolid"]["value"]["faces"]["value"] = triangles[::-1]
        result = analyze(evidence)
        self.assertEqual("FLAT_PLATE_GEOMETRY", result["shapeType"])

    def test_missing_face_does_not_produce_partial_success(self):
        evidence = folded_evidence()
        evidence["value"]["finalSolid"]["value"]["faces"]["value"].pop()
        self.assertEqual("UNRESOLVED", analyze(evidence)["shapeType"])

    def test_real_fold_panels_cover_original_cap_without_overlap(self):
        fixture = json.loads((Path(__file__).parent/"fixtures/local_plate_geometry/t3-p-4918.json").read_text(encoding="utf-8"))
        part = prepare_part(fixture["partId"], fixture["evidence"])
        result = analyze_local_plate_geometry(part)
        self.assertEqual("FOLDED_PLATE_GEOMETRY", result["shapeType"])
        self.assertEqual(2, len(result["localSegments"]))
        self.assertAlmostEqual(30, result["thicknessMm"], places=4)
        self.assertAlmostEqual(900, result["widthMm"], places=4)
        pairs = {frozenset(sum(s["broadFaceIds"], [])) for s in result["localSegments"]}
        self.assertEqual({frozenset(["F1", "F2"]), frozenset(["F3", "F5"])}, pairs)
        faces = {f["id"]: f for f in part["faces"]}
        angle = np.rad2deg(np.arccos(abs(faces["F1"]["normal"] @ faces["F3"]["normal"])))
        self.assertAlmostEqual(angle, result["foldAnglesDeg"][0], places=5)
        for index, ids in enumerate(result["capFaceIds"]):
            face = faces[ids[0]]
            regions = [Polygon((np.array(s["regionCaps"][index])-face["origin"]) @ face["uv"])
                       for s in result["localSegments"]]
            combined = unary_union(regions)
            self.assertLess(combined.boundary.hausdorff_distance(face["region"].boundary), 0.001)
            self.assertLess(combined.symmetric_difference(face["region"]).area, 0.01)
            self.assertLess(regions[0].intersection(regions[1]).area, 0.001)
        self.assertTrue(all(s["parentPartId"] == str(fixture["partId"]) for s in result["localSegments"]))

    def test_real_fold_is_independent_of_face_order_and_loop_winding(self):
        fixture = json.loads((Path(__file__).parent/"fixtures/local_plate_geometry/t3-p-4918.json").read_text(encoding="utf-8"))
        before = analyze_local_plate_geometry(prepare_part(fixture["partId"], fixture["evidence"]))
        faces = fixture["evidence"]["value"]["finalSolid"]["value"]["faces"]["value"]
        faces.reverse()
        for face in faces:
            for loop in face["loops"]["value"]:
                loop["vertices"]["value"].reverse()
        after = analyze_local_plate_geometry(prepare_part(fixture["partId"], fixture["evidence"]))
        self.assertEqual(before["shapeType"], after["shapeType"])
        np.testing.assert_allclose(before["foldAnglesDeg"], after["foldAnglesDeg"], atol=1e-5)
        for a, b in zip(before["localSegments"], after["localSegments"]):
            np.testing.assert_allclose(a["pathDirection"], b["pathDirection"], atol=1e-7)


if __name__ == "__main__":
    unittest.main()
