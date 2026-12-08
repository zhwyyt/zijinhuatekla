"""Independent joint witnesses and incomplete lookalikes for the confirmed node roles."""
import unittest

from zijinhua_tekla.geometry_facts.part_relations import horizontal_edge_lands
from zijinhua_tekla.interpretation.node_roles import bolted_web_and_flanges, primary_node_role


def patch(a, b):
    return dict(faces=[a, b], contactState="COPLANAR", areaMm2=16)


class NodeRolesTest(unittest.TestCase):
    def test_perimeter_attachments_must_account_for_every_lap_on_its_own_face(self):
        row = dict(roots=[], externalRelations=[], jointLands=dict(coplanarLandPairs=[
            dict(hosts=["left", "right"], face="inside")]))
        panel = dict(hosts=["wall1", "wall2"])
        roles = {"横向内隔板": panel, "连接板": dict(joints=[1, 2])}
        perimeter = {s: dict(diaphragm="panel", seamWall=w,
                             perimeterLands=[dict(contactFaces=["base", "inside"])])
                     for s,w in zip(("left", "right"), panel["hosts"])}

        def decide(links=None):
            return primary_node_role("panel", roles, row, ({}, perimeter), [], set(), links or {})
        self.assertEqual(decide()[0], "横向内隔板")
        self.assertEqual(decide({"left": [dict(kind="模型焊缝", points=[[0,0,0]])]})[0], "横向内隔板")
        self.assertIsNone(decide({"left": [dict(kind="模型螺栓", points=[[0,0,0]])]}))
        perimeter["left"]["perimeterLands"][0]["contactFaces"][1] = "other side"
        self.assertIsNone(decide())
        del perimeter["left"]
        self.assertIsNone(decide())

    def test_tee_end_must_share_the_panel_face_at_the_prepared_stem(self):
        root = dict(hosts=["stem","panel"], rootFace="cap back", opposingFace="panel face")
        tee = dict(stem="stem", cap="cap", wall="wall", intervalsMm=[[2,8]])
        roles = {"加劲板": tee, "焊接垫板": root}
        panels = {"panel": dict(hosts=["wall"], broadFaceIds=["panel face"])}
        hit = patch("cap end", "panel face")
        def decide(other):
            return primary_node_role("cap", roles, dict(roots=[],externalRelations=[]), (panels, {}),
                                     [(other, *hit["faces"], hit)], {"cap back"}, {})
        self.assertEqual(decide("panel")[1]["memberRole"], "纵向加劲肋盖板")
        self.assertIsNone(decide("other panel"))
        hit["contactState"] = "INTERFERENCE"
        self.assertIsNone(decide("panel"))

    def test_backing_requires_both_ends_on_both_seam_hosts(self):
        edge = lambda h, face: dict(part=h, faces=[face, "mate"])
        interfaces = [dict(local=edge("a","one"), external=edge("z","two")),
                      dict(local=edge("a","two"), external=edge("z","one"))]
        row = dict(roots=[dict(host="a",contacts=[patch("a face","back")])],
                   externalRelations=[dict(other="z",contacts=[patch("back","z face")])])
        roles = {"焊接垫板": dict(hosts=["a","z"],rootFace="back"),
                 "连接板": dict(hosts=["a"],counterparts=["z"],edgeInterfaces=interfaces)}
        def decide():
            return primary_node_role("m", roles, row, ({},{}), [], {"back"}, {})
        self.assertEqual(decide()[0], "焊接垫板")
        row["externalRelations"][0]["boltWitnesses"] = [dict(id=7, points=[[0,0,0]])]
        self.assertIsNone(decide())
        row["externalRelations"][0]["boltWitnesses"].clear()
        interfaces.pop()
        self.assertIsNone(decide())

    def test_root_external_bolts_and_two_distinct_flange_lands(self):
        panel = dict(broadFaceIds=["front"],opposedEdgeFaceIds=[["top","bottom"]])
        regions = {"m":dict(localGeometry=dict(regions=[panel]))}
        upper = dict(part="m", edgeFace="top", other="u", broadFace="base", level="UP")
        lower = dict(part="m", edgeFace="bottom", other="d", broadFace="cap", level="DOWN")
        unit = dict(externalJoints={"m":{}}, members=["d","m","u"])
        external = dict(other="z",contacts=[patch("front","base")],boltWitnesses=[dict(id=9,points=[[0,0,0]])])
        rows = {"m":dict(roots=[dict(host="a",connectionFaces=[patch("wall","root")])],
                         externalRelations=[external])}
        def decide(lands):
            return bolted_web_and_flanges(unit,regions,rows,lands)
        self.assertEqual(decide([lower,upper])["upper"]["other"], "u")
        self.assertIsNone(decide([upper]))
        self.assertIsNone(decide([upper,lower,dict(upper,other="d")]))
        external["boltWitnesses"].clear()
        self.assertIsNone(decide([upper,lower]))

    def test_contact_orientation_is_an_upstream_fact(self):
        def plate(broad, opposed, planes):
            return dict(localGeometry=dict(regions=[dict(broadFaceIds=broad,opposedEdgeFaceIds=opposed)],
                                           facePlanes=planes), finalFaces=["display only"])
        parts = {"web":plate(["web face"],[["top","bottom"]],{"top":dict(normal=[0,0,1])}),
                 "flange":plate(["base"],[],{"base":dict(normal=[0,0,-1])})}
        hit = patch("top","base")
        def measure():
            return horizontal_edge_lands(["web","flange"],[hit],parts)
        self.assertEqual(measure()[0]["level"], "UP")
        hit["areaMm2"] = 0
        self.assertFalse(measure())
        hit["areaMm2"] = 16
        parts["web"]["localGeometry"]["facePlanes"].clear()
        self.assertFalse(measure())
