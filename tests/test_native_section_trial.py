import copy
import unittest

import numpy as np
from zijinhua_tekla.classifiers.native_section_trial import (
    axis_candidates, merged_intervals, prepare_part, run_trial, section_evidence, slice_part,
)


def field(value):
    return {"status": "READ", "value": value}


def prism(part_id, outer, length=2000, inner=None, shift=None, rotation=None):
    rings = [outer] + ([inner] if inner else [])
    loops = [[[[x, y, z] for x, y in ring] for ring in rings] for z in (0, length)]
    faces = [loops[0], loops[1]]
    for ring in rings:
        for a, b in zip(ring, ring[1:]+ring[:1]):
            faces.append([[[a[0], a[1], 0], [b[0], b[1], 0], [b[0], b[1], length], [a[0], a[1], length]]])
    rotation = np.eye(3) if rotation is None else rotation
    shift = np.zeros(3) if shift is None else shift
    native_faces = []
    for index, face in enumerate(faces):
        points = [np.asarray(loop) @ rotation.T + shift for loop in face]
        normal = np.cross(points[0][1]-points[0][0], points[0][2]-points[0][0])
        normal /= np.linalg.norm(normal)
        native_faces.append({"id": f"F{index}", "normal": field(normal.tolist()),
                             "loops": field([{"vertices": field(loop.tolist())} for loop in points])})
    return field({"reports": {"PART_POS": field(part_id)}, "profile": field("PL10"),
                  "runtimeType": "ContourPlate", "finalSolid": field({"faces": field(native_faces)})})


def rectangle(x0, y0, x1, y1):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def box_parts(inner=False):
    shapes = {"bottom": rectangle(-100, -100, 100, -90), "top": rectangle(-100, 90, 100, 100),
              "left": rectangle(-100, -90, -90, 90), "right": rectangle(90, -90, 100, 90)}
    if inner:
        shapes["internal"] = rectangle(-90, -5, 90, 5)
    return [prepare_part(pid, prism(pid, shape)) for pid, shape in shapes.items()]


def sections(parts, station=1000, origin=(0, 0, 0), direction=(0, 0, 1)):
    return {p["partId"]: slice_part(p, origin, direction, station)["geometry"] for p in parts}


class NativeSectionTrialTests(unittest.TestCase):
    def test_four_plates_form_one_real_cavity(self):
        parts = box_parts()
        self.assertTrue(all(p["state"] == "PLANAR_SHELL_READY" for p in parts))
        components = section_evidence(sections(parts))
        self.assertEqual(1, len(components))
        self.assertEqual(1, components[0]["cavityCount"])
        self.assertAlmostEqual(180*180, components[0]["cavityAreaMm2"])
        self.assertEqual(4, len(components[0]["contributors"]))

    def test_full_height_internal_plate_splits_cavity_but_is_not_outer_boundary(self):
        comp = section_evidence(sections(box_parts(inner=True)))[0]
        self.assertEqual(2, comp["cavityCount"])
        inner = next(c for c in comp["contributors"] if c["partId"] == "internal")
        self.assertAlmostEqual(0, inner["exteriorLengthMm"])
        self.assertAlmostEqual(360, inner["interiorLengthMm"])

    def test_open_box_is_not_closed_by_convex_hull(self):
        comp = section_evidence(sections(box_parts()[:-1]))[0]
        self.assertEqual(0, comp["cavityCount"])

    def test_gap_smaller_than_geometry_tolerance_is_preserved(self):
        parts = box_parts()[:-1]
        parts.append(prepare_part("right", prism("right", rectangle(90.05, -90, 100.05, 89.95))))
        comps = section_evidence(sections(parts))
        self.assertEqual(0, sum(c["cavityCount"] for c in comps))

    def test_hollow_profile_preserves_hole_and_single_identity(self):
        part = prepare_part("tube", prism("tube", rectangle(-100, -100, 100, 100), inner=rectangle(-90, -90, 90, 90)))
        result = slice_part(part, (0, 0, 0), (0, 0, 1), 1000)
        self.assertEqual("SECTION_READY", result["state"])
        self.assertAlmostEqual(7600, result["geometry"].area)
        comp = section_evidence({"tube": result["geometry"]})[0]
        self.assertEqual(1, comp["cavityCount"])
        self.assertEqual(1, len(comp["contributors"]))

    def test_short_segment_is_not_removed_by_length_filter(self):
        p = prepare_part("short", prism("short", rectangle(-100, -10, 100, 10), length=40))
        self.assertEqual("SECTION_READY", slice_part(p, (0, 0, 0), (0, 0, 1), 20)["state"])

    def test_rotated_translated_section_matches_area(self):
        theta = np.deg2rad(23)
        rotation = np.array([[1, 0, 0], [0, np.cos(theta), -np.sin(theta)], [0, np.sin(theta), np.cos(theta)]])
        shift = np.array([31000., 55000., 24000.])
        p = prepare_part("p", prism("p", rectangle(-30, -5, 30, 5), rotation=rotation, shift=shift))
        result = slice_part(p, shift, rotation[:, 2], 1000)
        self.assertEqual("SECTION_READY", result["state"])
        self.assertAlmostEqual(600, result["geometry"].area, places=3)

    def test_missing_or_open_shell_is_not_used(self):
        evidence = prism("p", rectangle(0, 0, 10, 100))
        missing = copy.deepcopy(evidence)
        missing["value"]["finalSolid"]["status"] = "UNAVAILABLE"
        self.assertEqual("UNRESOLVED", prepare_part("p", missing)["state"])
        evidence["value"]["finalSolid"]["value"]["faces"]["value"].pop()
        self.assertEqual("UNRESOLVED", prepare_part("p", evidence)["state"])

    def test_shared_raw_edges_close_with_small_face_plane_residual(self):
        evidence = prism("p", rectangle(0, 0, 100, 100))
        for face in evidence["value"]["finalSolid"]["value"]["faces"]["value"]:
            for loop in face["loops"]["value"]:
                for point in loop["vertices"]["value"]:
                    if point == [100, 100, 2000]:
                        point[0] += 0.03
        part = prepare_part("p", evidence)
        self.assertEqual("PLANAR_SHELL_READY", part["state"])
        self.assertGreater(part["maxPlaneResidualMm"], 0.01)
        section = slice_part(part, (0, 0, 0), (0, 0, 1), 1000)
        self.assertEqual("SECTION_READY", section["state"])
        self.assertAlmostEqual(10000.75, section["geometry"].area, places=3)

    def test_coplanar_station_is_unresolved(self):
        p = box_parts()[0]
        self.assertEqual("COPLANAR_STATION", slice_part(p, (0, 0, 0), (0, 0, 1), 0)["state"])

    def test_working_plane_uses_all_corners_but_section_uses_raw_edges(self):
        for warp, expected in ((.16, "PLANAR_SHELL_READY"), (2., "UNRESOLVED")):
            evidence = prism("p", rectangle(0, 0, 100, 100))
            for face in evidence["value"]["finalSolid"]["value"]["faces"]["value"]:
                for loop in face["loops"]["value"]:
                    for point in loop["vertices"]["value"]:
                        if point == [100,100,2000]:
                            point[0] += warp
            part = prepare_part("p", evidence)
            self.assertEqual(part["state"], expected)
            if expected == "PLANAR_SHELL_READY":
                section = slice_part(part, (0,0,0), (0,0,1), 1000)
                self.assertEqual(section["state"], "SECTION_READY")
                self.assertAlmostEqual(section["geometry"].area, 10004., places=3)

    def test_direction_candidates_do_not_assert_an_axis(self):
        parts = box_parts(inner=True)
        candidates = axis_candidates(parts)
        self.assertTrue(all(c["state"] == "CANDIDATE_ONLY" for c in candidates))
        cube = prepare_part("cube", prism("cube", rectangle(0, 0, 100, 100), length=100))
        self.assertTrue(all(c["state"] == "CANDIDATE_ONLY" for c in axis_candidates([cube])))

    def test_interval_coverage_does_not_count_gap(self):
        intervals = merged_intervals([(0, 40), (30, 60), (90, 100)])
        self.assertEqual([[0, 60], [90, 100]], intervals)

    def test_closed_geometry_does_not_auto_assign_manufacturing_role(self):
        assembly = {"assemblyId": "A", "position": "SYNTHETIC", "batchId": "fixture", "digests": {},
                    "parts": box_parts(inner=True), "welds": []}
        trial = run_trial(assembly, spacing=200, max_stations=12)
        self.assertTrue(all(p["mainMaterial"] == "UNRESOLVED" for p in trial["parts"]))
        self.assertTrue(all(a["candidate"]["state"] == "CANDIDATE_ONLY" for a in trial["axes"]))

    def test_numbering_changes_cannot_change_geometric_evidence(self):
        assembly = {"assemblyId": "A", "position": "SYNTHETIC", "batchId": "fixture", "digests": {},
                    "parts": box_parts(), "welds": []}
        before = run_trial(assembly, spacing=300, max_stations=8)
        for part in assembly["parts"]:
            part["position"] = "ANY-OTHER-NUMBER"
        after = run_trial(assembly, spacing=300, max_stations=8)
        self.assertEqual(before["axes"], after["axes"])


if __name__ == "__main__":
    unittest.main()
