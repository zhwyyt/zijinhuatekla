import unittest

import numpy as np

from zijinhua_tekla.t3.attachments import describe_component, evidence
from zijinhua_tekla.geometry_facts.bolt_interfaces import bolt_relations
from zijinhua_tekla.classifiers.attachment_regions import (
    attachment_clusters, end_witnesses, finite_contacts, group_branches, profile_branch,
)
from zijinhua_tekla.geometry_facts.profile_attachments import branch_contact_facts, profile_branch_position_facts


def square(x, sign):
    ring = np.array([[x,0,0], [x,1,0], [x,1,1], [x,0,1]], dtype=float)
    return [("end", np.array([sign,0,0]), [ring], ring.min(0), ring.max(0))]


class AttachmentRegionTests(unittest.TestCase):
    def test_profile_branch_interprets_l2_l3_measurements_without_solids(self):
        part = dict(id="branch", family="直型材",
                    native=dict(pathStart=[0,0,0], pathEnd=[0,100,0]),
                    straightBeamAxialExtremeVertices=[[[0,0,0]], [[0,100,0]]],
                    localGeometry=dict(facePlanes={"root":dict(normal=[0,1,0])}))
        roots = [dict(host="host", interfaces=[dict(faces=["root","host-face"], areaMm2=12,
                    signedOffsetsMm=[0,0], point=[0,4,0], kind="FACE_CONTACT")], contacts=[])]
        facts = profile_branch_position_facts(part, np.array([0,0,0]), np.array([0,0,1]), roots)

        branch = profile_branch("branch", facts, "主体外侧", "直型材")

        self.assertEqual("READY", facts["state"])
        self.assertEqual([0,1,0], branch["direction"])
        self.assertEqual(100, branch["projectedLengthMm"])
        self.assertEqual(["host"], branch["rootHosts"])
        self.assertEqual(["root", "host-face"], branch["endWitnesses"][0]["faces"])

    def test_profile_branch_missing_l2_facts_is_explicit(self):
        part = dict(id="branch", family="直型材", native=dict(pathStart=[0,0,0], pathEnd=[0,1,0]))

        facts = profile_branch_position_facts(part, np.zeros(3), np.array([0,0,1]), [])

        self.assertEqual("UNAVAILABLE", facts["state"])
        self.assertIn("局部面法向事实", facts["reason"])
        self.assertIsNone(profile_branch("branch", facts, "主体外侧", "直型材"))

    def test_body_does_not_bridge_components(self):
        components = attachment_clusters(["left","right"], [("left","body"),("body","right")])
        self.assertEqual(sorted(components), [["left"],["right"]])

    def test_projected_gap_is_not_contact(self):
        core, host = square(0,1), square(6.6,-1)
        self.assertFalse(finite_contacts(core,host))
        witness, = end_witnesses(core,{"wall":host},np.array([1,0,0]))
        np.testing.assert_allclose(witness["signedOffsetsMm"], [6.6,6.6])
        self.assertAlmostEqual(witness["endFraction"], 1.0)

    def test_bolt_holes_alone_do_not_join_instances(self):
        hole_only = {"properties":{"Bolt":{"value":False}}}
        self.assertFalse(bolt_relations([hole_only], {}))

    def test_two_instances_one_common_plate(self):
        branches = {p:dict(direction=[1,0,0], rootEndVertices=[[0,0,0]], projectedLengthMm=10,
                           members=[p], shared=[], contactNeighbors=[]) for p in ("a","b")}
        parts = {p:dict(part="same position", localGeometry=dict(facePlanes={"f":dict(normal=[0,n,0])}))
                 for p,n in (("a",1),("b",-1))}
        parts["plate"] = dict(family="轮廓板")
        hits = [dict(point=[5,0,0], faces=["f","p"])]
        facts = branch_contact_facts(branches, parts, {("a","plate"):hits, ("b","plate"):hits})
        shared = group_branches(branches, facts, {})
        self.assertEqual(shared, [dict(plate="plate", branches=["a","b"])])
        self.assertEqual([b["members"] for b in branches.values()], [["a"],["b"]])

    def test_located_external_bolt_survives_negative_offset_or_no_surface_pair(self):
        pair = ("a", "b")
        owners = {"a":"one","b":"two"}
        bolts = {pair:[dict(id=8,witnesses=[dict(points=[[0,0,0],[1,0,0]])])]}
        negative = dict(parts=pair,scope="BETWEEN_ASSEMBLIES",contacts=[dict(kind="NEGATIVE_OFFSET")])
        for edges in ([],[negative]):
            contacts,_,external,_ = evidence({"a":{}},set(),edges,bolts,owners)
            self.assertFalse(contacts)
            self.assertEqual(external["a"][0]["relations"][0]["id"],8)
            self.assertFalse(external["a"][0]["contacts"])
            self.assertFalse(evidence({"a":{}},set(),edges,{},owners)[2])

    def test_transverse_plate_seated_on_two_distinct_lands_near_root(self):
        part = dict(family="轮廓板",localGeometry={"regions":[dict(plateNormal=[1,0,0],broadFaceIds=["p"])]})
        parts = {"a":dict(localGeometry=dict(facePlanes={"web":dict(normal=[0,1,0]),"flange":dict(normal=[0,0,1])})),"p":part}
        def members(faces):
            branch = dict(direction=[1,0,0],rootEndVertices=[[0,0,0]],projectedLengthMm=10,
                          members=["a"],contactNeighbors=[],shared=[])
            hits = [dict(point=[2,0,0],faces=[face,"q"],kind="FACE_CONTACT",contactState="COPLANAR",areaMm2=2.) for face in faces]
            facts = branch_contact_facts({"a":branch},parts,{("a","p"):hits})
            group_branches({"a":branch},facts,{})
            return branch["members"]
        self.assertEqual(members(["web","flange"]),["a","p"])
        self.assertEqual(members(["web","web"]),["a"])
        del part["localGeometry"]
        self.assertEqual(members(["web","flange"]),["a"])

    def test_outer_plates_with_no_interface_remain_for_review(self):
        rows = {p:dict(family="直板", spatialState="主体外侧") for p in ["a","b"]}
        self.assertEqual(describe_component(dict(members=["a","b"]), rows), "外侧或跨界板组，功能待核")
