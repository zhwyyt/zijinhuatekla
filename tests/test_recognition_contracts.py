"""Behavioral contracts shared by the geometry, feature and role consumers."""
import unittest

import numpy as np

from test_staged_part_roles import slab
from zijinhua_tekla.interpretation.instance_directions import instance_directions
from zijinhua_tekla.classifiers.plate_joint_roles import plate_data, solid_points
from zijinhua_tekla.classifiers.review_features import part_features
from zijinhua_tekla.reports.assembly_part_roles import _joint_candidates


def folded_plate_without_confirmed_faces():
    # Two orthogonal legs, thickness 2 and width 20. The evidence includes
    # complete material boundaries and midpoint candidates for both legs.
    section = [(0, -1), (101, -1), (101, 60), (99, 60), (99, 1), (0, 1)]
    near = [[x, -10, z] for x, z in section]
    far = [[x, 10, z] for x, z in section]
    faces = []

    def add_face(identity, vertices):
        points = np.array(vertices, dtype=float)
        normal = np.cross(points, np.roll(points, -1, axis=0)).sum(axis=0)
        faces.append(dict(id=identity, normal=(normal / np.linalg.norm(normal)).tolist(),
                          loops=[dict(vertices=vertices)]))

    add_face("near", near)
    add_face("far", far[::-1])
    for i, label in enumerate(("bottom", "outer", "end2", "inner", "top", "end1")):
        j = (i + 1) % len(section)
        add_face(label, [near[i], far[i], far[j], near[j]])
    segments = [
        dict(kind="控制直段", controls=[0, 1], lengthMm=100,
             parallelFacesAtControlMidstation=["near", "far", "bottom", "top"]),
        dict(kind="控制直段", controls=[1, 2], lengthMm=60,
             parallelFacesAtControlMidstation=["near", "far", "outer", "inner"]),
    ]
    return dict(id="fold", part="fold", assembly="beam", family="折板",
                native=dict(profile="PL2*20", contourPoints=[[0, 0, 0], [100, 0, 0], [100, 0, 60]]),
                frame=dict(origin=[0, 0, 0], axisY=[0, 1, 0]), segments=segments,
                finalFaces=faces, openings=[], boltGroups=[])


def backing_role(welds, under_joint=True, half_width=10):
    # The bevel opens away from the strip. Its lower edge coincides with the
    # boundary of the opposing plate for the length of the strip.
    a = slab(-110, 110, -100, 0, 0, 10)
    for face in a["finalFaces"]:
        for point in face["loops"][0]["vertices"]:
            if point[1:] == [0, 10]:
                point[1] = -10
        if face["id"] == "back":
            face["normal"] = [0, 2 ** -0.5, 2 ** -0.5]
    a["geometryFeatures"] = dict(thicknessCuts=dict(faces=[dict(faceId="back")]))
    b = slab(-110, 110, 0, 100, 0, 10)
    low, high = (-half_width, half_width) if under_joint else (30, 30 + 2*half_width)
    strip = dict(slab(-100, 100, low, high, -2, 0), boltGroups=[])
    geometry = {"strip": strip, "a": a, "b": b, "remote": slab(800, 900, 0, 100, 0, 10)}
    roots = [
        dict(host=host, contacts=[dict(faces=["bottom", "top"],areaMm2=200*min(half_width,100))],
             relations=[dict(kind="模型焊缝", id=wid)
                        for wid in welds.get(frozenset(("strip", host)), [])])
        for host in (("a", "b") if under_joint else ("b",))
    ]
    bounds = {pid: (solid_points(part).min(0), solid_points(part).max(0))
              for pid, part in geometry.items()}
    from zijinhua_tekla.geometry_facts.joint_lands import joint_land_facts
    from zijinhua_tekla.classifiers.plate_joint_roles import local_contacts
    row = dict(roots=roots, externalRelations=[])
    row["jointLands"] = joint_land_facts("strip",plate_data(strip),local_contacts("strip", row),geometry,bounds)
    return _joint_candidates(
        "strip", plate_data(strip), strip, row,
        body={},  sections=dict(primary=dict(direction=[1, 0, 0])),
        findings={}, system="BOX", geometry=geometry, welds=welds, template=None,
        bounds=bounds, local_links={}, adjacent=[],
    )


class RecognitionContractTests(unittest.TestCase):
    def test_panel_measurements_and_partial_segment_share_one_source(self):
        from zijinhua_tekla.geometry_facts.instance_geometry_facts import local_geometry
        from zijinhua_tekla.geometry_facts.single_part_features import geometry_features

        part = folded_plate_without_confirmed_faces()
        part["localGeometry"] = local_geometry(part)
        first, second = instance_directions(part)["regions"]
        for panel, expected in [(first, {"top", "bottom"}), (second, {"inner", "outer"})]:
            self.assertEqual(panel["status"], "CONFIRMED")
            self.assertEqual(set(panel["broadFaceIds"]), expected)
            self.assertAlmostEqual(panel["thicknessMm"], 2.)
            self.assertEqual(len(panel["candidates"]), 2)
        part["geometryFeatures"] = geometry_features(part)
        self.assertFalse({"bevel", "bevelReason", "bevelCuts"}.intersection(part["geometryFeatures"]))
        self.assertEqual(part_features(part, {})["bevel"], "无剖口")
        # Remove the finished long faces of the second leg. Its path is still known.
        part["finalFaces"] = [f for f in part["finalFaces"] if f["id"] not in ("outer", "inner")]
        part["localGeometry"] = local_geometry(part)
        part["geometryFeatures"] = geometry_features(part)
        healthy, missing = instance_directions(part)["regions"]
        self.assertEqual(set(healthy["broadFaceIds"]), set(first["broadFaceIds"]))
        self.assertAlmostEqual(healthy["thicknessMm"], first["thicknessMm"])
        self.assertEqual(missing["status"], "UNRESOLVED")
        self.assertIsNone(missing["plateNormal"])
        self.assertIn(missing["regionId"], part_features(part, {})["bevelReason"])

    def test_direction_consumer_cannot_choose_plate_normals_from_candidate_faces(self):
        part = folded_plate_without_confirmed_faces()
        directions = instance_directions(part)
        self.assertEqual(directions["partId"], part["id"])
        inferred = [region["regionId"] for region in directions["regions"]
                    if region.get("plateNormal") is not None]
        self.assertEqual(inferred, [], "未交付宽面和厚度方向，下游仍给出了折段法向")

    def test_missing_panel_facts_keep_bevel_pending_and_preserve_hole_result(self):
        part = folded_plate_without_confirmed_faces()
        from zijinhua_tekla.geometry_facts.hole_sites import hole_sites
        part["holeSiteFacts"] = hole_sites(part, {}, set())
        features = part_features(part)
        self.assertEqual(features["holes"], "无孔")
        self.assertEqual(features["form"], "折板")
        self.assertEqual(features["bevel"], "待复核")
        self.assertRegex(features["bevelReason"], "宽面|板面|厚度方向")
        self.assertEqual(features["bevelFaceIndices"], [])

    def check_root_geometry(self, welds, expected_weld_ids):
        role, proof = backing_role(welds)
        self.assertEqual(role, "焊接垫板", proof)
        self.assertEqual(set(proof["hosts"]), {"a", "b"})
        self.assertEqual(proof["rootFace"], "top")
        self.assertEqual(proof["bevelFace"], "back")
        self.assertEqual(proof["weldIds"], expected_weld_ids)

    def test_wide_plate_uses_the_cut_root_and_plain_contact_stays_pending(self):
        for half_width in (40, 100, 240):
            for welds in ({}, {frozenset(("a","remote")):[17]}):
                role, proof = backing_role(welds, half_width=half_width)
                self.assertEqual((role,proof["bevelFace"]),("焊接垫板","back"))
                self.assertNotEqual(backing_role(welds, False, half_width)[0], "焊接垫板")

    def test_backing_with_matching_weld_retains_geometric_evidence(self):
        self.check_root_geometry({frozenset(("a", "b")): [17]}, [17])

    def test_backing_without_model_weld_retains_geometric_evidence(self):
        self.check_root_geometry({}, [])

    def test_weld_pointing_to_wrong_part_cannot_replace_geometric_evidence(self):
        self.check_root_geometry({frozenset(("a", "remote")): [17]}, [])

    def test_weld_cannot_turn_interior_contact_into_root_backing(self):
        role, _ = backing_role({frozenset(("strip", "b")): [17]}, under_joint=False)
        self.assertNotEqual(role, "焊接垫板")
