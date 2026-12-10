import unittest

from zijinhua_tekla.reports.part_role_review import review_data


class PartRoleReviewTest(unittest.TestCase):
    def setUp(self):
        role = dict(assembly="A", position="P-1", role="待核", main=False,
                    evidence=dict(reason="缺少可追溯的对侧接口", candidate="连接板"))
        outer = [[0, 0, 0], [5, 0, 0], [0, 5, 0]]
        hole = [[1, 1, 0], [2, 1, 0], [1, 2, 0]]
        face = dict(normal=[0, 0, 1], loops=[dict(vertices=v) for v in (outer, hole)])
        part = dict(assembly="A", part="P-1", family="轮廓板", material="钢",
                    native=dict(profile="PL8"), finalFaces=[face])
        self.roles = dict(batchId="b", parts=[dict(role, id=i) for i in ("111", "222")])
        self.geo = dict(batchId="b", units="mm", coordinateSpace="GLOBAL",
                        parts=[dict(part, id=i) for i in ("222", "111")])

    def test_same_mark_keeps_both_instances_hole_and_unconfirmed_role(self):
        rows = review_data(self.roles, self.geo)["parts"]
        self.assertEqual([r["id"] for r in rows], ["111", "222"])
        self.assertEqual(rows[0]["faces"][0][1], [[0, 1, 2], [3, 4, 5]])
        self.assertEqual(rows[0]["role"], "待核")
        self.assertIn("对侧", rows[0]["check"])
        self.assertIn("候选", rows[0]["clues"])

    def test_lap_joint_contacts_are_not_read_as_splice_joints(self):
        lap = dict(hosts=["h1", "h2"], joints=[[dict(kind="有限面贴合", id="h1/p")], [dict(kind="有限面贴合", id="h2/p")]])
        splice = dict(joints=[dict(boltGroups=[7, 8], covers=["c1", "c2"])])
        for evidence, expected in ((lap, None), (splice, "两处螺栓组 7、8 共用夹板 c1、c2")):
            with self.subTest(expected=expected):
                for part in self.roles["parts"]:
                    part.update(role="连接板", evidence=evidence)
                clues = review_data(self.roles, self.geo)["parts"][0]["clues"]
                if expected:
                    self.assertIn(expected, clues)
                else:
                    self.assertNotIn("螺栓组", clues)

    def test_lug_and_erection_plate_evidence_without_template(self):
        # Geometric lugs (step 13) and erection plates (step 14) carry feet but no template.
        seat = dict(host="beam", hostFace="F1", feet=["F3"])
        for role, evidence, expected in (
                ("吊耳", dict(seat, eyeRadiusMm=15.0, headRadiusMm=45.0, eyeHeightMm=40.0), "R45 与吊孔 r15"),
                ("马板", dict(seat, overhangMm=155.0), "越过主体端头 155 mm"),
                ("吊耳", dict(seat, template="模板 A"), "模板 A")):
            with self.subTest(role=role, expected=expected):
                for part in self.roles["parts"]:
                    part.update(role=role, evidence=evidence)
                self.assertIn(expected, review_data(self.roles, self.geo)["parts"][0]["clues"])

    def test_mismatched_or_duplicate_instance_and_batch_rejected(self):
        for key, value in [("batchId", "other"), ("coordinateSpace", "LOCAL"),
                           ("parts", self.geo["parts"][:1] * 2)]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                review_data(self.roles, dict(self.geo, **{key: value}))
        self.geo["parts"][0]["assembly"] = "B"
        with self.assertRaisesRegex(ValueError, "222"):
            review_data(self.roles, self.geo)
