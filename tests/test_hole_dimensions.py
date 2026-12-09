import math
import sys
import unittest
from pathlib import Path

import numpy as np

from zijinhua_tekla.geometry_facts.hole_dimensions import declared_hole, measure_rim
from zijinhua_tekla.classifiers.review_features import _holes

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from audit_instance_geometry import openings
from zijinhua_tekla.geometry_facts.final_arc_features import explain_final_arcs


from zijinhua_tekla.geometry_facts.hole_sites import hole_sites


def measure_then_describe(part, axes, studs=frozenset()):
    return _holes(dict(part,holeSiteFacts=hole_sites(part,axes,studs)))


def slot(length, width, samples=9):
    radius = width/2
    straight = (length-width)/2
    return [(center+radius*math.cos(t), radius*math.sin(t))
            for center, start in [(straight, -math.pi/2), (-straight, math.pi/2)]
            for t in np.linspace(start, start+math.pi, samples)]


def rounded_rim(length, width, radii, samples=6):
    vertices = []
    for k, ((sx, sy), radius) in enumerate(zip([(1,1),(-1,1),(-1,-1),(1,-1)], radii)):
        center = np.array([sx*(length/2-radius), sy*(width/2-radius)])
        for t in np.linspace(k*math.pi/2, (k+1)*math.pi/2, samples):
            vertices.append(center + radius*np.array([math.cos(t), math.sin(t)]))
    return np.array(vertices)


def slab(bottom, top=None):
    top = bottom if top is None else top
    rings = [np.column_stack([coords, np.full(len(coords), z)]).tolist()
             for coords, z in [(bottom, 0.), (top, 12.)]]
    faces = []
    for idx, rim in enumerate(rings):
        exterior = [[x, y, idx*12.] for x, y in [(-200,-200),(200,-200),(200,200),(-200,200)]]
        faces.append(dict(id=f"F{idx}", normal=[0,0,2*idx-1], loops=[
            dict(id="outer", vertices=exterior), dict(id="inner", vertices=rim)]))
    for i in range(len(bottom)):
        j = (i+1) % len(bottom)
        vertices = [rings[0][i], rings[0][j], rings[1][j], rings[1][i]]
        faces.append(dict(id=f"W{i}", loops=[dict(id="wall", vertices=vertices)]))
    return faces


class HoleDimensionTest(unittest.TestCase):
    def test_four_radii_follow_their_corners_and_are_read_by_review(self):
        points = rounded_rim(80, 50, [3, 5, 7, 9])
        hole, = openings(slab(points))
        self.assertEqual(hole["dimensionStatus"], "MATCHED_RIMS")
        for rim in hole["rims"]:
            fact = rim["measurement"]
            self.assertEqual(fact["kind"], "ROUNDED_RECTANGLE")
            np.testing.assert_allclose([fact["lengthMm"], fact["widthMm"]], [80, 50])
            actual = {tuple(np.rint(c["corner"][:2]).astype(int)): round(c["radiusMm"], 5)
                      for c in fact["corners"]}
            self.assertEqual(actual, {(40,25):3, (-40,25):5, (-40,-25):7, (40,-25):9})
            self.assertTrue(all(c["source"] == "RIM_POINTS" and c["wallFaceIds"] for c in fact["corners"]))
            rim["shape"] = "旧展示值"
        label, _ = measure_then_describe(dict(finalFaces=slab(points), openings=[hole], boltGroups=[]), {})
        self.assertIn("四圆角矩形孔 80×50 mm", label)
        for r in (3,5,7,9):
            self.assertIn(f"R{r}", label)

    def test_square_on_rotated_plane_and_different_sampling_orders(self):
        points = rounded_rim(50, 50, [6]*4, samples=3)
        u, v = np.array([0.6,0.8,0]), np.array([0,0,1.])
        offset = np.array([12000,-17000,3000])
        world = [offset+x*u+y*v for x,y in points]
        for loop in [world, list(reversed(world)), world[3:]+world[:3]]:
            fact, center = measure_rim(loop, np.cross(u,v))
            self.assertEqual(fact["kind"], "ROUNDED_RECTANGLE")
            np.testing.assert_allclose([fact["lengthMm"],fact["widthMm"]], [50,50])
            np.testing.assert_allclose([c["radiusMm"] for c in fact["corners"]], [6]*4)
            np.testing.assert_allclose(center, offset)

    def test_cut_strip_is_consumed_by_face_identity_without_refitting(self):
        points = rounded_rim(80, 50, [3,5,7,9])
        faces = slab(points)
        # Tekla marks the internal seams of the five quarter-circle facets.
        for face in faces:
            face["originPartId"] = 91 if face["id"] in {f"W{i}" for i in range(5)} else 0
        edges = [dict(id=i, apiType="EDGE_TYPE_CURVED_SURFACE",
                      start=[*points[i],0], end=[*points[i],12]) for i in range(1,5)]
        arc, = explain_final_arcs(dict(edges=edges, faces=faces), [91])["features"]
        self.assertAlmostEqual(arc["radiusMm"],3.)
        arc["radiusMm"] += 0.002
        hole, = openings(faces, cut_arcs=[arc])
        for rim in hole["rims"]:
            linked, = [c for c in rim["measurement"]["corners"] if c["source"] == "CUT_ARC"]
            self.assertEqual(linked["cutArcIndex"],0)
            self.assertEqual(linked["radiusMm"],arc["radiusMm"])
            self.assertEqual(set(linked["wallFaceIds"]),set(arc["faceIds"]))
        arc["radiusMm"] += 4
        hole, = openings(faces, cut_arcs=[arc])
        self.assertNotEqual(hole["rims"][0]["measurement"]["kind"], "ROUNDED_RECTANGLE")

    def test_mixed_or_distorted_corner_cannot_be_named_as_four_rounds(self):
        points = rounded_rim(60, 40, [5]*4)
        cut_corner = np.concatenate([points[:1],points[5:]])
        distorted = points.copy()
        distorted[3] -= [3,2]
        for loop in (cut_corner, distorted):
            hole, = openings(slab(loop))
            self.assertEqual(hole["rims"][0]["measurement"]["kind"], "OTHER")
        tapered, = openings(slab(points, rounded_rim(60,40,[5,5,7,5])))
        self.assertEqual(tapered["dimensionStatus"],"DIFFERENT_RIMS")

    def test_rotated_slot_carries_total_length_width_and_end_radius(self):
        u, v = np.array([0.6,0.8,0]), np.array([0,0,1.])
        points = [np.array([12345,4000,-800])+x*u+y*v for x,y in slot(36,14)]
        for loop in [points, list(reversed(points)), points[5:]+points[:5]]:
            fact, center = measure_rim(loop, np.cross(u,v))
            self.assertEqual(fact["kind"], "SLOT")
            np.testing.assert_allclose([fact["lengthMm"],fact["widthMm"],fact["endRadiusMm"]], [36,14,7])
            np.testing.assert_allclose(center,[12345,4000,-800])

    def test_cut_circle_without_bolt_group_and_two_mouth_references(self):
        circle = [(12.5*math.cos(t),12.5*math.sin(t)) for t in np.arange(24)*math.tau/24]
        faces = slab(circle)
        hole, = openings(faces)
        self.assertEqual(hole["dimensionStatus"], "MATCHED_RIMS")
        for rim in hole["rims"]:
            self.assertEqual(rim["measurement"]["kind"], "CIRCLE")
            self.assertAlmostEqual(rim["measurement"]["diameterMm"],25)
            rim["shape"] = "Ø999"
        label, markers = measure_then_describe(dict(finalFaces=faces, openings=[hole], boltGroups=[]), {})
        self.assertIn("圆孔 Ø25 mm × 1 个",label)
        self.assertEqual(len(markers["rims"]), 2)

    def test_single_and_four_chamfers_keep_each_corner_and_setbacks(self):
        cases = [([(-20,-15),(20,-15),(20,12),(15,15),(-20,15)], 1),
                 ([(-17,-15),(18,-15),(20,-11),(20,12),(15,15),(-17,15),(-20,13),(-20,-12)], 4)]
        for points, count in cases:
            angle = 0.26
            rotated = np.array(points) @ [[math.cos(angle),math.sin(angle)],[-math.sin(angle),math.cos(angle)]]
            hole, = openings(slab(rotated))
            self.assertEqual(hole["dimensionStatus"], "MATCHED_RIMS")
            fact = hole["rims"][0]["measurement"]
            self.assertEqual(fact["kind"], "CHAMFERED_RECTANGLE")
            self.assertEqual(len(fact["chamfers"]), count)
            np.testing.assert_allclose([fact["lengthMm"],fact["widthMm"]],[40,30])
            self.assertIn([5.,3.], [np.round(c["setbacksMm"],5).tolist() for c in fact["chamfers"]])

    def test_single_rim_and_taper_retain_measured_mouths(self):
        square = np.array([[-4,-4],[4,-4],[4,4],[-4,4]])
        faces = slab(square, square*2)
        hole, = openings(faces)
        self.assertEqual(hole["dimensionStatus"], "DIFFERENT_RIMS")
        self.assertEqual([r["measurement"]["widthMm"] for r in hole["rims"]],[8,16])
        single, = openings(faces[1:])
        self.assertEqual(single["dimensionStatus"], "THROUGH_UNCONFIRMED")
        self.assertEqual(single["rims"][0]["measurement"]["widthMm"],16)

    def test_recess_and_irregular_polygon_are_not_chamfered_rectangles(self):
        outline = [(-8,-4),(8,-4),(8,4),(2,4),(2,1),(-2,1),(-2,4),(-8,4)]
        hole, = openings(slab(outline))
        self.assertEqual(hole["rims"][0]["measurement"],dict(kind="OTHER",lengthMm=16,widthMm=8,edgeCount=8))

    def test_missing_facts_cannot_be_recovered_from_display_text_or_group_inputs(self):
        faces = slab([(-3,-3),(3,-3),(3,3),(-3,3)])
        hole, = openings(faces)
        for rim in hole["rims"]:
            del rim["measurement"]
            rim["shape"] = "约 Ø999 圆形"
        group = dict(id=7, positions=[[0,0,0]], boltSizeMm=1000, toleranceMm=10)
        label, _ = measure_then_describe(dict(finalFaces=faces, openings=[hole], boltGroups=[group]), {7:np.array([0.,0.,1.])})
        self.assertIn("缺少单件层孔口尺寸", label)
        self.assertNotIn("999",label)
        group["positions"]=[[0,0,0]]
        label, _ = measure_then_describe(dict(finalFaces=[], openings=[], boltGroups=[group]), {})
        self.assertIn("缺少单件层孔组尺寸",label)
        self.assertNotIn("1010",label)

    def test_slotted_group_and_measured_slot_are_one_hole_at_same_axis(self):
        faces = slab(slot(36,14))
        group = dict(id=7,positions=[[0,0,0]],boltSizeMm=12,toleranceMm=2,
                     holeType="HOLE_TYPE_SLOTTED",slottedHoleXmm=22,slottedHoleYmm=0)
        group["declaredHole"] = declared_hole(group)
        self.assertEqual(group["declaredHole"]["lengthMm"],36)
        label, _ = measure_then_describe(dict(finalFaces=faces, openings=openings(faces), boltGroups=[group]),
                          {7:np.array([0.,0.,1.])})
        self.assertEqual(label.count("× 1 个"),1)
        self.assertIn("长圆孔 36×14 mm",label)
        group["boltSizeMm"]=800
        label, _ = measure_then_describe(dict(finalFaces=[],openings=[],boltGroups=[group]), {})
        self.assertIn("标称长圆孔 36×14 mm",label)
