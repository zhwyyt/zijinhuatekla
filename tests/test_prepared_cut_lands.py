import unittest

from zijinhua_tekla.geometry_facts.prepared_cut_lands import backed_cut_lands
from zijinhua_tekla.geometry_facts.material_boundary import plate_data
from zijinhua_tekla.t3.judge.joint_roles import joint_candidates
from test_staged_part_roles import slab


def face(fid, normal, vertices):
    return dict(id=fid, normal=normal, loops=[dict(vertices=vertices)])


def fixture():
    a,b,c,d = [[x,0,z] for x,z in ((0,0),(50,0),(50,2),(0,2))]
    faces = [
        face("support",[0,0,-1],[[0,-30,0],[50,-30,0],b,a]),
        face("land",[0,1,0],[a,b,c,d]),
        face("cut",[0,2**-.5,2**-.5],[d,c,[50,-8,10],[0,-8,10]]),
    ]
    host = dict(finalFaces=faces,booleanOperations=[dict(remainingFaces=["cut"])])
    strip = slab(0,50,-15,15,-4,0)
    hit = dict(faces=["support","top"],contactState="COPLANAR",areaMm2=750,
               boundary=[[0,-15,0],[50,-15,0],b,a])
    return strip, {"host":host}, [dict(host="host",contacts=[hit],relations=[])]


class PreparedCutLandsTest(unittest.TestCase):
    def test_contact_continues_through_land_to_cut(self):
        strip, hosts, roots = fixture()
        hits = backed_cut_lands("strip",plate_data(strip),roots,hosts,{})
        h, = hits
        self.assertEqual((h["hostFace"],h["landFace"],h["bevelFace"]),("support","land","cut"))
        self.assertAlmostEqual(h["rootLengthMm"],48)
        self.assertEqual(h["landHeightRangeMm"], [2,2])

    def test_finite_land_excludes_runs_through_a_hole(self):
        strip, hosts, roots = fixture()
        hosts["host"]["finalFaces"][1]["loops"].append(
            dict(vertices=[[10,0,.5],[30,0,.5],[30,0,1.5],[10,0,1.5]]))
        hits = backed_cut_lands("strip",plate_data(strip),roots,hosts,{})
        self.assertEqual(len(hits),2)
        self.assertAlmostEqual(sum(h["rootLengthMm"] for h in hits),28,places=3)

    def test_mixed_subdivision_preserves_coverage_under_rotation_and_renumbering(self):
        import numpy as np

        for angle in (0, 0.71):
            strip, hosts, roots = fixture()
            support, land, cut = hosts["host"]["finalFaces"]
            # Both face pairs break their common edge at different points.
            land["loops"][0]["vertices"].insert(1,[23,0,0])
            support["loops"][0]["vertices"].insert(3,[31,0,0])
            cut["loops"][0]["vertices"].insert(1,[36,0,2])
            co, si = np.cos(angle), np.sin(angle)
            rotation = np.array([[co,-si,0],[0,0,-1],[si,co,0]])
            def point(p):
                return (rotation @ p + [3421,-171,799]).tolist()
            ids = {"support":"plane-91","land":"plane-4","cut":"plane-16"}
            for f in hosts["host"]["finalFaces"]:
                f["id"] = ids[f["id"]]
                f["normal"] = (rotation @ f["normal"]).tolist()
                for loop in f["loops"]:
                    loop["vertices"] = [point(v) for v in reversed(loop["vertices"])]
            # Transform the published plate frame as well as the contact boundary.
            data = plate_data(strip)
            for f in data["faces"].values():
                f["point"] = point(f["point"])
                f["normal"] = (rotation @ f["normal"]).tolist()
            for surf in data["broadSurfaces"].values():
                surf["rings"] = [[point(v) for v in ring] for ring in surf["rings"]]
            hit = roots[0]["contacts"][0]
            hit.update(faces=["top","plane-91"],boundary=[point(v) for v in hit["boundary"]])
            hosts["host"]["booleanOperations"][0]["remainingFaces"] = ["plane-16"]
            hits = backed_cut_lands("a",data,roots,hosts,{})
            self.assertAlmostEqual(sum(h["rootLengthMm"] for h in hits),48,places=3)
            self.assertTrue(all(h["landFace"]=="plane-4" for h in hits))

    def test_nearby_parallel_boundary_is_not_a_shared_edge(self):
        strip, hosts, roots = fixture()
        loop = hosts["host"]["finalFaces"][1]["loops"][0]
        loop["vertices"] = [[x, y + .01, z] for x, y, z in loop["vertices"]]
        self.assertFalse(backed_cut_lands("strip",plate_data(strip),roots,hosts,{}))

    def test_missing_cut_source_line_contact_and_flush_plate(self):
        strip, hosts, roots = fixture()
        hosts["host"]["booleanOperations"].clear()
        self.assertFalse(backed_cut_lands("strip",plate_data(strip),roots,hosts,{}))
        strip, hosts, roots = fixture()
        self.assertFalse(backed_cut_lands("strip",plate_data(slab(0,50,-15,0,-4,0)),roots,hosts,{}))
        hit = roots[0]["contacts"][0]
        hit["contactState"] = "INTERFERENCE"
        self.assertFalse(backed_cut_lands("strip",plate_data(strip),roots,hosts,{}))
        hit.update(contactState="COPLANAR",areaMm2=0)
        self.assertFalse(backed_cut_lands("strip",plate_data(strip),roots,hosts,{}))

    def test_consumer_needs_published_land_and_accepts_missing_or_wrong_weld(self):
        strip, geometry, roots = fixture()
        data = plate_data(strip)
        lands = backed_cut_lands("strip",data,roots,geometry,{})
        strip["boltGroups"] = []
        row = dict(roots=roots,externalRelations=[],jointLands={})
        def decide(welds):
            return joint_candidates("strip", data, strip, row, {"host":"腹板"}, {}, {}, "H",
                                     geometry, welds, None, {}, {}, [])[0]
        self.assertEqual(decide({}), "待核")
        row["backedCutLands"] = lands
        strip.pop("finalFaces")
        geometry["host"].pop("finalFaces")
        for welds in ({}, {frozenset(("strip","unrelated")):[777]}):
            self.assertEqual(decide(welds), "焊接垫板")

    def test_diaphragm_on_opposed_walls_absorbs_cut_root_backing(self):
        # T2-3GKZ-12 T2-3P-521 at the cross-to-box transition (user decision 2026-12-10).
        strip, geometry, roots = fixture()
        data = plate_data(strip)
        strip["boltGroups"] = []
        row = dict(roots=roots, externalRelations=[], jointLands={},
                   backedCutLands=backed_cut_lands("strip", data, roots, geometry, {}))
        panel = dict(stationMm=0, hosts=["w1", "w2", "w3", "w4"], rootIds=["w1", "w3"], cavityCoverage=1.0)
        def decide(hit):
            return joint_candidates("strip", data, strip, row, {"host":"腹板"}, {}, {"横向内隔板":[hit]}, "BOX",
                                    geometry, {}, None, {}, {}, [])
        role, proof = decide(dict(panel, opposedRootIds=["w1", "w3"]))
        self.assertEqual(role, "横向内隔板")
        self.assertEqual(proof["托住剖口根部"]["hosts"], ["host"])
        role, proof = decide(panel)
        self.assertEqual(role, "待核")
        self.assertEqual(set(proof["competing"]), {"焊接垫板", "横向内隔板"})

    def test_bolted_plate_with_counterpart_outside_export_is_connection(self):
        # T2-3P-501 / T2-3P-151: hole-only bolt groups on a plate standing out of the column.
        strip, geometry, roots = fixture()
        data = plate_data(strip)
        group = dict(id=9, targets=dict(partToBoltTo="strip", partToBeBolted="strip", otherParts=[]))
        strip["boltGroups"] = [group]
        row = dict(roots=roots, externalRelations=[], jointLands={}, spatialState="主体外侧")
        def decide():
            return joint_candidates("strip", data, strip, row, {"host":"腹板"}, {}, {}, "BOX",
                                    geometry, {}, None, {}, {}, [])
        role, proof = decide()
        self.assertEqual((role, proof["boltGroups"], proof["counterparts"]), ("连接板", [9], []))
        for state in ("主体包络内", "无完整主体同站"):
            row["spatialState"] = state
            self.assertEqual(decide()[0], "待核")
        row["spatialState"] = "跨主体包络"
        group["targets"]["otherParts"] = ["host"]
        self.assertEqual(decide()[1]["candidate"], "连接板")
        group["targets"]["otherParts"] = ["not-exported"]
        self.assertEqual(decide()[0], "连接板")

    def test_no_evidence_for_any_role_is_an_attachment(self):
        # User decision 2026-12-10: no evidence at all -> 附件; partial evidence stays 待核.
        strip, geometry, roots = fixture()
        strip["boltGroups"] = []
        def decide(row):
            return joint_candidates("strip", plate_data(strip), strip, row, {"host":"腹板"}, {}, {}, "BOX",
                                    geometry, {}, None, {}, {}, [])
        role, proof = decide(dict(roots=[], externalRelations=[], jointLands={}))
        self.assertEqual((role, proof["reason"]), ("附件", "已定义角色的判据均未命中，按附件计"))
        role, proof = decide(dict(roots=roots, externalRelations=[], jointLands={}))   # lies on its host
        self.assertEqual(role, "待核")
