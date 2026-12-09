import gzip
import json
from pathlib import Path
import unittest

import numpy as np

from zijinhua_tekla.t3.judge.profile_corbel_roles import (
    H_SECTION, TOL_MM, _contact_index, prepare_corbel_evidence, prepare_profile_evidence, recognize_assembly_corbels, recognize_profile_corbels,
)
from zijinhua_tekla.geometry_facts.face_measurements import face_area_facts
from zijinhua_tekla.geometry_facts.profile_attachments import profile_branch_position_facts, profile_plate_position
from zijinhua_tekla.t3.judge.attachment_regions import profile_branch
from zijinhua_tekla.rules import norm_spec


# Frozen expectations: core -> interface plate, stiffener, shared plate (if present).
EXPECTED = {
    "T3-5GKZ-2": {
        "68263925": ("70860935", "70861006", "71005205"),
        "68263938": ("70860833", "70860901", "71005205"),
        "68294544": ("71191175", "71191322", "71511560"),
        "68294557": ("71191584", "71191702", "71511560"),
    },
    "T3-5GKZ-10": {
        "68294737": ("71179416", "71179481", "71512006"),
        "68294750": ("71179316", "71179382", "71512006"),
    },
    "T3-6GL-199": {"70986972": ("70987028", "70987088", None)},
}

MEASURED_PROFILE_PLATES = {
    "71179416": (200.0, ["F3"], ["F2", "F4"]),
    "71179481": (0.0, ["F9"], ["F8", "F10"]),
    "71179316": (199.997695, ["F9"], ["F8", "F10"]),
    "71179382": (0.0, ["F3"], ["F2", "F4"]),
    "70860935": (199.998847, ["F2"], ["F1", "F3"]),
    "70861006": (-0.000001, ["F8"], ["F7", "F9"]),
    "70860833": (199.998496, ["F8"], ["F7", "F9"]),
    "70860901": (0.0, ["F2"], ["F1", "F3"]),
    "71191175": (199.999361, ["F2"], ["F1", "F3"]),
    "71191322": (0.00001, ["F8"], ["F7", "F9"]),
    "71191584": (199.999145, ["F8"], ["F7", "F9"]),
    "71191702": (0.0, ["F2"], ["F1", "F3"]),
    "70987028": (129.999466, ["F13"], ["F2"]),
    "70987088": (0.0, ["F11"], ["F6"]),
}


def plate_box(part_id, bounds, largest_face, axis_x, axis_y, thickness):
    x0,x1,y0,y1,z0,z1 = bounds
    vertices = np.array([[x0,y0,z0],[x1,y0,z0],[x1,y1,z0],[x0,y1,z0],
                         [x0,y0,z1],[x1,y0,z1],[x1,y1,z1],[x0,y1,z1]])
    faces = []
    for fid, indices, normal in (
        ("bottom",[0,1,2,3],[0,0,-1]),("top",[4,5,6,7],[0,0,1]),
        ("left",[0,3,7,4],[-1,0,0]),("right",[1,2,6,5],[1,0,0]),
        ("front",[0,1,5,4],[0,-1,0]),("back",[2,3,7,6],[0,1,0]),
    ):
        faces.append(dict(id=fid,normal=normal,loops=[dict(vertices=vertices[indices].tolist())]))
    return dict(id=part_id,part=part_id,family="直板",largestFace=largest_face,finalFaces=faces,
                faceAreaFacts=face_area_facts(faces),
                native={"nominalThicknessMm":thickness},
                frame={"axisX":axis_x,"axisY":axis_y,"origin":[x0,y0,z0]})


from test_staged_part_roles import supply_plate_facts


class ProfileCorbelRolesTests(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).parent/"fixtures/corbels/t3-branches.json.gz"
        self.cases = json.loads(gzip.decompress(path.read_bytes()))
        for case in self.cases:
            for p in case["geometry"].values():
                if p["family"] in ("直板","轮廓板") and p.get("finalFaces"):
                    supply_plate_facts(p)
                if p.get("finalFaces") and "localGeometry" not in p:
                    faces = p["finalFaces"]
                    p["localGeometry"] = dict(
                        facePlanes={face["id"]:dict(normal=face["normal"])
                                    for face in faces},
                    )

    def test_all_seven_real_branches_and_each_exclusive_and_shared_member(self):
        count = 0
        for case in self.cases:
            data = case["attachments"]
            kind = "梁" if data["assembly"] == "T3-6GL-199" else "柱"
            data = prepare_profile_evidence(data, case["geometry"])
            for part in case["geometry"].values():
                part.pop("finalFaces",None)
                part.pop("localGeometry",None)
            result = recognize_profile_corbels(data, case["geometry"], kind)
            expected = EXPECTED[data["assembly"]]
            self.assertEqual([], result["review"])
            self.assertEqual(set(expected), {u["core"] for u in result["units"]})
            members = result["materialInstances"]
            count += len(members)
            for unit in result["units"]:
                core = unit["core"]
                plate, stiffener, shared = expected[core]
                roles = {core: "牛腿主体型钢", plate: "接口连接板", stiffener: "横向加劲板"}
                if shared:
                    roles[shared] = "共用板"
                    self.assertEqual(2, len(members[shared]["unitRoles"]))
                self.assertEqual(roles, {p:v["role"] for p,v in unit["roles"].items()})
                self.assertEqual(kind+"牛腿", unit["type"])
                self.assertTrue(unit["roles"][plate]["externalJoints"])
                self.assertFalse(unit["roles"][stiffener]["externalJoints"])
                expected_flange_faces = 1 if kind == "梁" else 2
                self.assertEqual(expected_flange_faces, len(unit["roles"][stiffener]["flangeFaces"]))
        self.assertEqual(count, 24)

    def test_profile_plate_measurements_match_frozen_values(self):
        measured_ids = set()
        for case in self.cases:
            geometry = case["geometry"]
            attachments = case["attachments"]
            contacts = _contact_index(attachments)
            contacts.update({tuple(edge["parts"]): edge["contacts"]
                             for edge in attachments.get("branchInterfaces", [])})
            for core_id, (plate_id, stiffener_id, _) in EXPECTED[attachments["assembly"]].items():
                core = geometry[core_id]
                profile = norm_spec(core["native"]["profile"])
                dims = tuple(map(float, H_SECTION.fullmatch(profile).groups()))
                for member_id in (plate_id, stiffener_id):
                    pair = tuple(sorted((member_id, core_id)))
                    finding = profile_plate_position(
                        geometry[member_id], core, dims, contacts[pair], pair.index(core_id), TOL_MM)
                    self.assertEqual("READY", finding["state"], member_id)
                    self.assertTrue(finding["onWebSide"], member_id)
                    overhang, web_faces, flange_faces = MEASURED_PROFILE_PLATES[member_id]
                    self.assertAlmostEqual(overhang, finding["beyondFlangeMm"], delta=.01)
                    self.assertEqual(web_faces, finding["webFaces"], member_id)
                    self.assertEqual(flange_faces, finding["flangeFaces"], member_id)
                    measured_ids.add(member_id)
        self.assertEqual(set(MEASURED_PROFILE_PLATES), measured_ids)

    def test_profile_branch_measurement_replays_all_seven_frozen_branches(self):
        measured = 0
        for case in self.cases:
            for core_id, expected in case["attachments"]["profileBranches"].items():
                part = case["geometry"][core_id]
                part["id"] = core_id
                axis = np.asarray(expected["direction"], dtype=float)
                axis /= np.linalg.norm(axis)
                limits = [expected["rootEndVertices"], expected["outerEndVertices"]]
                start = np.mean(limits[0], axis=0)
                part["native"].update(pathStart=start.tolist(),
                                      pathEnd=(start + axis * expected["projectedLengthMm"]).tolist())
                part["straightBeamAxialExtremeVertices"] = limits
                witnesses = expected["endWitnesses"]
                roots = []
                for witness in witnesses:
                    roots.append(dict(host=witness["host"], contacts=[], interfaces=[dict(
                        faces=witness["faces"], areaMm2=witness["overlapMm2"], point=witness["point"],
                        signedOffsetsMm=witness["signedOffsetsMm"], kind="FACE_CONTACT")]))
                if not roots:
                    root_point = np.mean(limits[0], axis=0).tolist()
                    roots = [dict(host=host, interfaces=[], contacts=[dict(point=root_point)])
                             for host in expected["rootHosts"]]
                axis_origin = np.asarray(witnesses[0]["point"] if witnesses else root_point)
                body_axis = np.cross(axis, np.array([0., 0., 1.]))
                if np.linalg.norm(body_axis) < 1e-8:
                    body_axis = np.cross(axis, np.array([0., 1., 0.]))
                body_axis /= np.linalg.norm(body_axis)
                facts = profile_branch_position_facts(part, axis_origin, body_axis, roots)
                branch = profile_branch(core_id, facts, "主体外侧", part["family"])
                self.assertIsNotNone(branch, core_id)
                np.testing.assert_allclose(branch["direction"], expected["direction"], atol=1e-6)
                self.assertAlmostEqual(branch["projectedLengthMm"], expected["projectedLengthMm"], places=5)
                self.assertEqual(set(expected["rootHosts"]), set(branch["rootHosts"]))
                self.assertEqual(set(map(tuple, branch["rootEndVertices"])),
                                 set(map(tuple, expected["rootEndVertices"])))
                self.assertEqual(set(map(tuple, branch["outerEndVertices"])),
                                 set(map(tuple, expected["outerEndVertices"])))
                measured += 1
        self.assertEqual(7, measured)

    def test_lost_interface_preserves_branch_for_review(self):
        case = self.cases[0]
        data = case["attachments"]
        core = next(iter(data["profileBranches"]))
        plate, _, _ = EXPECTED[data["assembly"]][core]
        data["parts"][plate]["externalRelations"] = []
        result = recognize_profile_corbels(prepare_profile_evidence(data, case["geometry"]), case["geometry"], "柱")
        self.assertEqual([core], [r["core"] for r in result["review"]])
        self.assertNotIn(core, {u["core"] for u in result["units"]})

    def test_old_plate_snapshot_without_local_geometry_is_left_for_review(self):
        case = self.cases[0]
        data = case["attachments"]
        core = next(iter(data["profileBranches"]))
        plate, _, _ = EXPECTED[data["assembly"]][core]
        case["geometry"][plate].pop("localGeometry")

        result = recognize_profile_corbels(prepare_profile_evidence(data, case["geometry"]), case["geometry"], "柱")

        finding = result["units"][0]["roles"][plate]
        self.assertEqual("待核附件", finding["role"])
        self.assertEqual("缺少局部面与材料顶点事实，需重建单件几何", finding["factIssue"])
        self.assertEqual(finding["factIssue"],result["materialInstances"][plate]["memberReview"])

    def test_unknown_host_type_does_not_guess_from_assembly_name(self):
        case = self.cases[0]
        result = recognize_profile_corbels(prepare_profile_evidence(case["attachments"], case["geometry"]), case["geometry"], None)
        self.assertFalse(result["units"])
        self.assertEqual(len(case["attachments"]["profileBranches"]), len(result["review"]))

    def test_two_corbels_bridged_by_a_welded_plate_split_per_joint(self):
        # T2-3GKZ-4 (2026-12-09 benchmark): two plate H corbels, each bolted to its own beam, with a
        # thin plate welded across both top flanges and hangers on it.
        from zijinhua_tekla.t3.judge.profile_corbel_roles import _split_by_interface
        rows = {p: dict(roots=[{"host": "wall"}] if p[0] in "ftwb" else []) for p in
                ["fA", "tA", "wA", "sA", "cA", "fB", "tB", "wB", "sB", "cB", "bridge", "hanger"]}
        rows["hanger"]["roots"] = []
        edges = [(x+u, y+u) for u in "AB" for x, y in
                 [("c","f"),("c","t"),("c","w"),("s","f"),("s","t"),("s","w"),("f","w"),("t","w")]]
        welded = [("tA","bridge"), ("tB","bridge"), ("bridge","hanger")]
        interfaces = {"cA": {"beam1": [1]}, "cB": {"beam2": [2]}}
        units = _split_by_interface(sorted(rows), interfaces, rows, {e: [] for e in edges}, welded)
        self.assertEqual([sorted(u) for u, _ in units],
                         [sorted(["cA","fA","sA","tA","wA"]), sorted(["cB","fB","sB","tB","wB"])])
        self.assertEqual([list(own) for _, own in units], [["cA"], ["cB"]])
        # One joint, or one counterpart for both, keeps the cluster whole.
        self.assertIsNone(_split_by_interface(sorted(rows), {"cA": {"beam1": [1]}}, rows, {e: [] for e in edges}, welded))
        self.assertIsNone(_split_by_interface(sorted(rows), {"cA": {"beam": [1]}, "cB": {"beam": [2]}},
                                              rows, {e: [] for e in edges}, welded))
        # Cores that would overlap are not split.
        edges.append(("cA", "wB"))
        self.assertIsNone(_split_by_interface(sorted(rows), interfaces, rows, {e: [] for e in edges}, welded))

    def test_plates_around_an_h_spine_are_named_by_joint_and_support(self):
        from zijinhua_tekla.t3.judge.profile_corbel_roles import _unit_plate_roles
        spine = {"w": "牛腿腹板", "f1": "牛腿翼缘", "f2": "牛腿翼缘"}
        geometry = {p: dict(family="直板") for p in ["w","f1","f2","joint","stiff","loose"]}
        edges = [("joint","w"),("joint","f1"),("joint","f2"),("stiff","w"),("stiff","f1"),("stiff","f2"),("loose","f1")]
        roles = _unit_plate_roles(list(geometry), spine, {"joint": {}}, geometry, edges)
        self.assertEqual(roles, {"joint": "牛腿连接板", "stiff": "牛腿加劲板"})
        self.assertEqual(_unit_plate_roles(list(geometry), {}, {"joint": {}}, geometry, edges), {})

    def test_plate_built_corbel_uses_connected_section_and_host_root(self):
        geometry = {
            "host": plate_box("host",(-100,0,-100,500,-100,1000),"right",
                               [100,0,0],[0,600,0],100),
            "lower": plate_box("lower",(0,500,0,400,0,30),"top",[500,0,0],[0,400,0],30),
            "upper": plate_box("upper",(0,500,0,400,890,920),"top",[500,0,0],[0,400,0],30),
            "web": plate_box("web",(0,500,0,16,30,890),"front",[500,0,0],[0,860,0],16),
        }
        for p in geometry.values():
            supply_plate_facts(p)
        attachments = dict(assembly="sample",bodyIds=["host"],profileBranches={},modelComponents=[],
            parts={
                "lower":dict(externalRelations=[],roots=[]),
                "upper":dict(externalRelations=[],roots=[]),
                "web":dict(externalRelations=[dict(other="interface",relations=[dict(kind="模型螺栓",id=1,points=[[450,8,450]])])],roots=[]),
            },
            betweenAttachments=[
                dict(parts=["web","lower"],contacts=[dict(faces=["bottom","top"],areaMm2=8000)]),
                dict(parts=["web","upper"],contacts=[dict(faces=["top","bottom"],areaMm2=8000)]),
            ])

        for row in attachments["parts"].values():
            row["spatialState"] = "主体外侧"
        # Even with all raw faces present, a missing relationship cannot be recovered by the role engine.
        with self.assertRaisesRegex(ValueError, "重建跨件关系"):
            recognize_assembly_corbels(attachments,geometry,"柱",[0,0,1])
        from zijinhua_tekla.geometry_facts.part_relations import build_relations, SCHEMA
        from zijinhua_tekla.t3.attachments import evidence
        graph = build_relations(geometry, set(geometry), [])
        roots = evidence(geometry, {"host"}, graph["relations"], {}, dict.fromkeys(geometry,"column"))[1]
        attachments["relationSchema"] = SCHEMA
        for pid, row in attachments["parts"].items():
            row["roots"] = roots[pid]
        def replay():
            published = prepare_corbel_evidence(attachments,geometry,[0,0,1])
            identities = {p:{k:part[k] for k in ("part","family","native")} for p,part in geometry.items()}
            return recognize_assembly_corbels(published,identities,"柱",[0,0,1])

        missing = recognize_assembly_corbels(attachments,geometry,"柱",[0,0,1])
        self.assertFalse(missing["units"])
        self.assertIn("缺少",missing["review"][0]["reason"])
        result = replay()

        self.assertEqual(1,len(result["units"]))
        unit = result["units"][0]
        self.assertEqual({"lower":"牛腿翼缘","upper":"牛腿翼缘","web":"牛腿腹板"},
                         {part:row["role"] for part,row in unit["roles"].items()})
        self.assertEqual(["host"],unit["rootHosts"])
        self.assertEqual({"lower","upper","web"},set(result["materialInstances"]))

        saved_area_facts = geometry["web"].pop("faceAreaFacts")
        unresolved = replay()
        unresolved_unit, = unresolved["units"]
        self.assertEqual("待核",unresolved_unit["section"])
        self.assertEqual("缺少单件有限面净面积事实，需重建单件几何",unresolved_unit["memberReview"])
        geometry["web"]["faceAreaFacts"] = saved_area_facts

        attachments["betweenAttachments"].pop()
        # Removing this interface removes the associated member proof, despite its intact solid.
        recovered, = replay()["units"]
        self.assertNotIn("upper",recovered["roles"])
        self.assertFalse(recovered["edgeBearings"])
        del attachments["parts"]["upper"]
        other, = replay()["units"]
        self.assertEqual("待核",other["section"])
        self.assertEqual({"lower","web"},set(other["members"]))
        del attachments["parts"]["lower"]
        single = replay()
        self.assertFalse(single["units"] or single["review"])
        self.assertEqual({"web":{"interface":[1]}},single["standaloneConnections"])
        attachments["parts"]["web"]["externalRelations"] = []
        self.assertFalse(replay()["units"])
