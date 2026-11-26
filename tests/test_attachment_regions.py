import unittest

import numpy as np

from tools.run_attachment_units import describe_component, relation_index
from zijinhua_tekla.classifiers.attachment_regions import (
    attachment_clusters, end_witnesses, finite_contacts, group_branches,
)


def square(x, sign):
    ring = np.array([[x,0,0], [x,1,0], [x,1,1], [x,0,1]], dtype=float)
    return [("end", np.array([sign,0,0]), [ring], ring.min(0), ring.max(0))]


class AttachmentRegionTests(unittest.TestCase):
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
        self.assertFalse(relation_index({"boltGroups":[hole_only], "welds":[]}))

    def test_two_instances_one_common_plate(self):
        branches = {p:dict(direction=[1,0,0], rootEndVertices=[[0,0,0]], projectedLengthMm=10,
                           members=[p], shared=[], contactNeighbors=[]) for p in ("a","b")}
        parts = {p:dict(part="same position", finalFaces=[dict(id="f", normal=[0,n,0])])
                 for p,n in (("a",1),("b",-1))}
        parts["plate"] = dict(family="轮廓板")
        hits = [dict(point=[5,0,0], faces=["f","p"])]
        shared = group_branches(branches, parts, {("a","plate"):hits, ("b","plate"):hits}, {})
        self.assertEqual(shared, [dict(plate="plate", branches=["a","b"])])
        self.assertEqual([b["members"] for b in branches.values()], [["a"],["b"]])

    def test_outer_plates_with_no_interface_remain_for_review(self):
        rows = {p:dict(family="直板", spatialState="主体外侧") for p in ["a","b"]}
        self.assertEqual(describe_component(dict(members=["a","b"]), rows), "外侧或跨界板组，功能待核")
