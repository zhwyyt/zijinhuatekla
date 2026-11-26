import gzip
import json
from pathlib import Path
import unittest

import numpy as np

from zijinhua_tekla.classifiers.profile_corbel_roles import (
    recognize_assembly_corbels, recognize_profile_corbels,
)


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
                native={"nominalThicknessMm":thickness},
                frame={"axisX":axis_x,"axisY":axis_y,"origin":[x0,y0,z0]})


class ProfileCorbelRolesTests(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).parent/"fixtures/corbels/t3-branches.json.gz"
        self.cases = json.loads(gzip.decompress(path.read_bytes()))

    def test_all_seven_real_branches_and_each_exclusive_and_shared_member(self):
        count = 0
        for case in self.cases:
            data = case["attachments"]
            kind = "梁" if data["assembly"] == "T3-6GL-199" else "柱"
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

    def test_lost_interface_preserves_branch_for_review(self):
        case = self.cases[0]
        data = case["attachments"]
        core = next(iter(data["profileBranches"]))
        plate, _, _ = EXPECTED[data["assembly"]][core]
        data["parts"][plate]["externalRelations"] = []
        result = recognize_profile_corbels(data, case["geometry"], "柱")
        self.assertEqual([core], [r["core"] for r in result["review"]])
        self.assertNotIn(core, {u["core"] for u in result["units"]})

    def test_unknown_host_type_does_not_guess_from_assembly_name(self):
        case = self.cases[0]
        result = recognize_profile_corbels(case["attachments"], case["geometry"], None)
        self.assertFalse(result["units"])
        self.assertEqual(len(case["attachments"]["profileBranches"]), len(result["review"]))

    def test_plate_built_corbel_uses_connected_section_and_host_root(self):
        geometry = {
            "host": plate_box("host",(-100,0,-100,500,-100,1000),"right",
                               [100,0,0],[0,600,0],100),
            "lower": plate_box("lower",(0,500,0,400,0,30),"top",[500,0,0],[0,400,0],30),
            "upper": plate_box("upper",(0,500,0,400,890,920),"top",[500,0,0],[0,400,0],30),
            "web": plate_box("web",(0,500,0,16,30,890),"front",[500,0,0],[0,860,0],16),
        }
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
        result = recognize_assembly_corbels(attachments,geometry,"柱",[0,0,1])

        self.assertEqual(1,len(result["units"]))
        unit = result["units"][0]
        self.assertEqual({"lower":"牛腿翼缘","upper":"牛腿翼缘","web":"牛腿腹板"},
                         {part:row["role"] for part,row in unit["roles"].items()})
        self.assertEqual(["host"],unit["rootHosts"])
        self.assertEqual({"lower","upper","web"},set(result["materialInstances"]))

        attachments["betweenAttachments"].pop()
        # The snapshot omitted a bearing but the actual upper plate is still there.
        recovered, = recognize_assembly_corbels(attachments,geometry,"柱",[0,0,1])["units"]
        self.assertEqual("牛腿翼缘",recovered["roles"]["upper"]["role"])
        self.assertTrue(recovered["edgeBearings"])
        del attachments["parts"]["upper"]
        other, = recognize_assembly_corbels(attachments,geometry,"柱",[0,0,1])["units"]
        self.assertEqual("待核",other["section"])
        self.assertEqual({"lower","web"},set(other["members"]))
        del attachments["parts"]["lower"]
        single = recognize_assembly_corbels(attachments,geometry,"柱",[0,0,1])
        self.assertFalse(single["units"] or single["review"])
        self.assertEqual({"web":{"interface":[1]}},single["standaloneConnections"])
        attachments["parts"]["web"]["externalRelations"] = []
        self.assertFalse(recognize_assembly_corbels(attachments,geometry,"柱",[0,0,1])["units"])
