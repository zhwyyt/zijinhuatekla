import unittest

import numpy as np

from zijinhua_tekla.geometry_facts.lug_profile import ring_arcs
from zijinhua_tekla.geometry_facts.opening_rims import host_openings
from zijinhua_tekla.geometry_facts.profile_attachments import component_root_facts
from zijinhua_tekla.t3.judge.plate_joint_roles import (erection_plate, lifting_eye, opening_frame, opening_reinforcement,
                                                       rib_cap, transverse_rib, wall_diaphragm_rib)


def lug_outline(head, eye, height, slit):
    """Base on y=0, rounded head of radius `head`, eye of radius `eye` opened to the base by a slit."""
    top = [(head*np.cos(a), height + head*np.sin(a)) for a in np.linspace(0, np.pi, 15)]
    start = np.arcsin(slit/2/eye)
    ring = [(-slit/2, 0)]
    ring += [(eye*np.sin(a), height - eye*np.cos(a)) for a in np.linspace(-np.pi + start, np.pi - start, 24)[::-1]]
    ring += [(slit/2, 0), (head, 0)] + top + [(-head, 0)]
    return np.array(ring)


def facts(arcs):
    pairs = [dict(concave=i, convex=j, centerOffsetMm=float(np.linalg.norm(np.subtract(a["centerMm"], b["centerMm"]))))
             for i, a in enumerate(arcs) if a["kind"] == "CONCAVE" for j, b in enumerate(arcs) if b["kind"] == "CONVEX"]
    return dict(host="flange", hostFace="F1", feet=["F2"], arcs=arcs, arcPairs=pairs)


class LiftingEyeTests(unittest.TestCase):
    def test_concentric_eye_and_head_at_any_size(self):
        # T2-5B-211 / T3-DR-6 (R45, r15, centre 40 mm up) and T3-DR-1 (R60, r20, 60 mm up).
        for head, eye, height, slit in ((45, 15, 40, 5), (60, 20, 60, 8), (450, 150, 400, 50)):
            with self.subTest(head=head):
                arcs = ring_arcs(lug_outline(head, eye, height, slit))
                self.assertEqual(sorted(a["kind"] for a in arcs), ["CONCAVE", "CONVEX"])
                proof = lifting_eye(facts(arcs))
                self.assertAlmostEqual(proof["eyeRadiusMm"], eye, places=3)
                self.assertAlmostEqual(proof["headRadiusMm"], head, places=3)
                self.assertAlmostEqual(proof["eyeHeightMm"], height, places=3)

    def test_closed_eye_hole(self):
        hole = [(15*np.cos(a), 40 + 15*np.sin(a)) for a in np.linspace(0, 2*np.pi, 24, endpoint=False)]
        arcs = ring_arcs(lug_outline(45, 15, 40, 5)[-17:])  # head only, no eye notch
        arcs += ring_arcs(hole, closed_hole=True)
        self.assertEqual(lifting_eye(facts(arcs))["eyeSweepDeg"], 360)

    def test_rejects_offset_low_or_shallow_eye_and_missing_head(self):
        arcs = ring_arcs(lug_outline(45, 15, 40, 5))
        eye = next(a for a in arcs if a["kind"] == "CONCAVE")
        head = next(a for a in arcs if a["kind"] == "CONVEX")
        for change in (dict(centerMm=[eye["centerMm"][0] + 3, eye["centerMm"][1]]),
                       dict(centerMm=[eye["centerMm"][0], 10.0]),
                       dict(sweepDeg=120.0)):
            with self.subTest(change=change):
                self.assertIsNone(lifting_eye(facts([dict(eye, **change), head])))
        self.assertIsNone(lifting_eye(facts([eye])))
        self.assertIsNone(lifting_eye(facts([eye, dict(head, radiusMm=10.0)])))


class ErectionPlateTests(unittest.TestCase):
    def test_standing_along_axis_past_the_body_end(self):
        # T2-4GKL-1 T2-4B-401: PL8 standing on the top flange, 155 mm past the beam end.
        standing = dict(host="beam", hostFace="F1", feet=["F3"], axisNormalCos=0.0,
                        arcs=[dict(kind="CONCAVE", centerMm=[0, 0], radiusMm=35, sweepDeg=180, ring="OUTER")])
        overhang = dict(overhangMm=155.0, endSide="END")
        proof = erection_plate(standing, overhang, True)
        self.assertEqual((proof["overhangMm"], len(proof["notches"])), (155.0, 1))
        self.assertIsNone(erection_plate(standing, dict(overhang, overhangMm=0.5), True))   # lies on the beam: a lug
        self.assertIsNone(erection_plate(dict(standing, axisNormalCos=1.0), overhang, True))  # across the axis
        self.assertIsNone(erection_plate(standing, overhang, False))                      # bolted or touching others
        self.assertIsNone(erection_plate(None, overhang, True))                           # not standing on its edge

class OpeningReinforcementTests(unittest.TestCase):
    def test_rim_concentric_with_host_opening_at_any_size(self):
        # T2-5B-377: half ring R137 / r87 around a web opening of radius 75 (hole-only bolt group).
        for outer, inner, hole in ((137, 87, 75), (212, 162, 150), (30, 12, 10)):
            with self.subTest(outer=outer):
                ring = [(outer*np.cos(a), outer*np.sin(a)) for a in np.linspace(0, np.pi, 19)]
                ring += [(inner*np.cos(a), inner*np.sin(a)) for a in np.linspace(np.pi, 0, 19)]
                rim = next(a for a in ring_arcs(np.array(ring)) if a["kind"] == "CONCAVE")
                fact = dict(host="web", opening=dict(source="孔组开孔", centerMm=[0.0, 0.0], radiusMm=hole),
                            arc=rim, centerOffsetMm=float(np.linalg.norm(rim["centerMm"])))
                proof = opening_reinforcement([fact])
                self.assertAlmostEqual(proof["rimRadiusMm"], inner, places=3)
                self.assertIsNone(opening_reinforcement([dict(fact, centerOffsetMm=hole/2)]))          # off centre
                self.assertIsNone(opening_reinforcement([dict(fact, opening=dict(fact["opening"], radiusMm=inner*1.2))]))  # covers the hole
                self.assertIsNone(opening_reinforcement([dict(fact, arc=dict(rim, sweepDeg=45.0))]))  # a short notch
        self.assertIsNone(opening_reinforcement([]))

class HostOpeningTests(unittest.TestCase):
    def test_face_loops_and_host_owned_hole_groups(self):
        # T2-4GKL-1 web F86: a rounded-rectangle opening in the face and Ø300 hole-only groups.
        def loop(points):
            return dict(vertices=[[x, y, 0.0] for x, y in points])
        rounded = [(100 + 10*np.cos(a), 10 + 10*np.sin(a)) for a in np.linspace(-np.pi/2, 0, 4)]
        rounded += [(110, 90)] + [(-10, 90), (-10, 10), (0, 0)]
        circle = [(400 + 50*np.cos(a), 50*np.sin(a)) for a in np.linspace(0, 2*np.pi, 32, endpoint=False)]
        face = dict(id="F1", normal=[0, 0, 1], loops=[loop([(-500, -500), (900, -500), (900, 500), (-500, 500)]),
                                                     loop(rounded), loop(circle)])
        own = dict(id="9", targets=dict(partToBoltTo=9, partToBeBolted=9, otherParts=[]))
        groups = [dict(own, id=1, positions=[[-300, 0, 3.0]], declaredHole=dict(baseDiameterMm=150), boltObject=False),
                  dict(own, id=2, positions=[[-300, 0, 0]], declaredHole=dict(baseDiameterMm=29), boltObject=True),
                  dict(id=3, positions=[[-200, 0, 0]], declaredHole=dict(baseDiameterMm=150), boltObject=False,
                       targets=dict(partToBoltTo=9, partToBeBolted=7, otherParts=[])),
                  dict(own, id=4, positions=[[2000, 0, 0]], declaredHole=dict(baseDiameterMm=150), boltObject=False)]
        host = dict(id="9", finalFaces=[face], boltGroups=groups)
        uv = np.array([[1.0, 0], [0, 1.0], [0, 0]])
        found = host_openings(host, "F1", np.zeros(3), uv)
        solid = [o for o in found if o["source"] == "实体开孔"]
        self.assertEqual([o["circle"] is None for o in solid], [True, False])
        self.assertAlmostEqual(solid[1]["circle"]["radiusMm"], 50, places=3)
        self.assertEqual(sorted(round(s["lengthMm"]) for s in solid[0]["sides"]), [80, 80, 100, 120])
        self.assertEqual([(o["boltGroup"], o["circle"]["radiusMm"]) for o in found if o["source"] == "孔组开孔"], [(1, 75)])


class OpeningFrameTests(unittest.TestCase):
    def test_standing_plate_along_an_opening_side(self):
        # T2-4B-130: root parallel to a 650 mm side, covering it, 12 mm outside, 125 mm high.
        fact = dict(host="web", source="实体开孔", sideLengthMm=650.0, coveredMm=650.0, gapMm=12.0,
                    outside=True, rootAlignment=1.0, standingHeightMm=125.0)
        self.assertEqual(opening_frame([fact])["gapMm"], 12.0)
        for change in (dict(outside=False), dict(rootAlignment=0.99), dict(coveredMm=400.0), dict(gapMm=300.0)):
            with self.subTest(change=change):
                self.assertIsNone(opening_frame([dict(fact, **change)]))

class TransverseRibTests(unittest.TestCase):
    def test_web_and_flange_or_held_between_flanges_whatever_the_body(self):
        # Rolled profile faces (T2-5B-228 on T2-5B-41) count like separate web and flange plates.
        web = dict(host="profile", hostFace="F23", normal=[1.0, 0, 0], beyondFaceMm=0.0)
        top = dict(host="profile", hostFace="F22", normal=[0, 0, -1.0], beyondFaceMm=0.0)
        bottom = dict(host="profile", hostFace="F40", normal=[0, 0, 1.0], beyondFaceMm=0.0)
        def facts(*faces, cos=1.0):
            pairs = [dict(faces=[i, j], normalCos=float(np.dot(a["normal"], b["normal"])))
                     for i, a in enumerate(faces) for j, b in enumerate(faces) if i < j]
            return dict(axisNormalCos=cos, faces=list(faces), pairs=pairs)
        self.assertEqual(transverse_rib(facts(web, top))["hosts"], ["profile"])
        self.assertIsNotNone(transverse_rib(facts(top, bottom)))                 # T2-5B-313: between flanges
        out = dict(beyondFaceMm=334.0)
        self.assertIsNone(transverse_rib(facts(dict(top, **out), dict(bottom, **out))))   # T2-4MB-25 reaches out
        self.assertIsNotNone(transverse_rib(facts(web, dict(top, **out))))      # touching the web is enough
        self.assertIsNone(transverse_rib(facts(web, top, cos=0.0)))             # a longitudinal plate
        self.assertIsNone(transverse_rib(facts(top)))

class WallDiaphragmRibTests(unittest.TestCase):
    def test_short_rib_between_wall_and_diaphragm_and_its_cap(self):
        # T2-3GKZ-4: T2-3P-416 rests on wall T2-3P-415 and diaphragm T2-3P-219; T2-3P-417 caps it.
        wall = dict(host="wall", hostFace="F1", normal=[1.0, 0, 0], beyondFaceMm=0.0)
        plate = dict(host="diaphragm", hostFace="F139", normal=[0, 0, 1.0], beyondFaceMm=0.0)
        other_wall = dict(host="wall2", hostFace="F2", normal=[0, 1.0, 0], beyondFaceMm=0.0)
        def facts(*faces, cos=0.0):
            pairs = [dict(faces=[i, j], normalCos=float(np.dot(a["normal"], b["normal"])))
                     for i, a in enumerate(faces) for j, b in enumerate(faces) if i < j]
            return dict(axisNormalCos=cos, faces=list(faces), pairs=pairs)
        body, diaphragms = {"wall": "箱型柱壁", "wall2": "箱型柱壁"}, {"diaphragm": {}}
        self.assertEqual(wall_diaphragm_rib(facts(wall, plate), body, diaphragms)["hosts"], ["diaphragm", "wall"])
        self.assertIsNone(wall_diaphragm_rib(facts(wall, plate, cos=1.0), body, diaphragms))   # transverse plate
        self.assertIsNone(wall_diaphragm_rib(facts(wall, other_wall), body, diaphragms))       # no diaphragm
        self.assertIsNone(wall_diaphragm_rib(facts(plate), body, diaphragms))                  # one face only
        stems = [dict(stem="rib", capFace="F2", stemFace="F14")]
        self.assertEqual(rib_cap(facts(plate), stems)["stems"], stems)
        self.assertIsNone(rib_cap(facts(plate), []))
        self.assertIsNone(rib_cap(facts(), stems))

class InclinedRootTests(unittest.TestCase):
    def test_line_contact_on_an_inclined_wall_roots_a_corbel(self):
        # T3-5GKZ-10 T3-P-4539: square-cut flanges meet the inclined column wall along one edge;
        # a side face also grazes the wall at a corner and must not count as a second root.
        member = dict(family="型材", localGeometry=dict(
            facePlanes={"F0": dict(normal=[-1.0, 0, 0]), "F1": dict(normal=[0.18, 0.98, 0])},
            materialVertices=[[x, y, z] for x in (0, 500) for y in (-100, 100) for z in (0, 30)]))
        geometry = {"flange": member, "wall": dict(localGeometry=dict(facePlanes={"F5": dict(normal=[0.98, 0.17, 0])}))}
        def hit(face, state="COPLANAR"):
            return dict(host="wall", faces=[face, "F5"], overlapMm2=0.0, lengthMm=30.0, contactState=state,
                        signedOffsetsMm=[0, 0], point=[0.0, 0.0, 0.0], kind="EDGE_GAP")
        def facts(*hits):
            return component_root_facts(geometry, ["flange"], {"flange": list(hits)}, [[480.0, -300.0, 15.0]],
                                        np.array([0, 0, 1.0]))
        result = facts(hit("F0"), hit("F1"))
        self.assertTrue(result["lateral"])
        self.assertEqual([r["faces"][0] for r in result["roots"]], ["F0"])
        self.assertEqual(facts(hit("F0", state="CLEARANCE"))["roots"], [])

if __name__ == "__main__":
    unittest.main()
