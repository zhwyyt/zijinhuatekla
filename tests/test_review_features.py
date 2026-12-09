import unittest

import numpy as np

from zijinhua_tekla.t3.judge.review_features import _bevel_features, _holes, part_features
from zijinhua_tekla.geometry_facts.single_part_features import _cut_section, flat_outline


from zijinhua_tekla.geometry_facts.hole_sites import hole_sites


def measure_then_describe(part, axes, studs=frozenset()):
    return _holes(dict(part,holeSiteFacts=hole_sites(part,axes,studs)))


def face(identity, normal, points):
    return dict(id=identity, normal=normal, loops=[dict(vertices=points)])


class ReviewFeatureTest(unittest.TestCase):
    def test_thickness_slope_is_detected_from_its_two_point_cross_section(self):
        bevel = face("slope", [1, 0, 1], [[0, 0, 0], [0, 100, 0],
                                              [-8, 100, 8], [-8, 0, 8]])
        cut = _cut_section(bevel, np.array([0., 0., 1.]), (0, 10))
        self.assertEqual((cut["depthMm"], cut["setbackMm"], cut["landMm"]), (8.,8.,2.))
        self.assertEqual(cut["reachedSides"], ["LOW"])

    def test_full_partial_and_submillimetre_cuts_are_named_only_downstream(self):
        axis = np.array([0., 0., 1.])
        def inclined(name, lo, hi):
            return face(name, [1,0,1], [[-lo,0,lo],[-lo,100,lo],[-hi,100,hi],[-hi,0,hi]])
        records = []
        for name, lo, hi in [("full",0,12),("upper",4,12),("tiny",0,.05),("thinLand",0,11.95)]:
            record = _cut_section(inclined(name,lo,hi), axis, (0,12))
            records.append(dict(record, scope="LOCAL_EDGE"))
        self.assertEqual(records[0]["reachedSides"],["LOW","HIGH"])
        self.assertEqual(records[1]["reachedSides"],["HIGH"])
        self.assertAlmostEqual(records[3]["landMm"],.05)
        facts = dict(faces=records,unresolved=["另一段缺少厚度方向"])
        state, reason, labels = _bevel_features(facts)
        self.assertEqual(state,"有剖口")
        self.assertEqual([row["kind"] for row in labels],["全厚度剖口"]+["部分厚度剖口"]*3)
        self.assertIn("另一段",reason)
        state, _, hits = _bevel_features(dict(faces=[dict(records[0],scope="WHOLE_PANEL_END")],unresolved=[]))
        self.assertEqual((state,hits),("无剖口",[]))

    def test_shared_skin_vertex_locates_cut_on_slightly_warped_land(self):
        cut = face("slope",[1,0,1], [[0,0,12],[0,50,12],[8,50,4],[8,0,4]])
        top = face("top",[0,0,1], [[-1,0,11.9998],[0,0,12],[0,50,12],[-1,50,11.9998]])
        bottom = face("bottom",[0,0,-1], [[0,0,0],[0,50,0],[10,50,0],[10,0,0]])
        record = _cut_section(cut,np.array([0.,0.,1.]),(0,11.9998),[top,bottom])
        self.assertEqual(record["reachedSides"],["HIGH"])
        self.assertEqual((record["referenceFaceIds"],record["depthMm"],record["landMm"]),
                         (["bottom","top"],8.,4.))

    def test_old_label_or_incomplete_cut_cannot_supply_missing_facts(self):
        part = dict(family="平板", finalFaces=[dict(id="F1")], boltGroups=[], openings=[],
                    geometryFeatures=dict(form="平板",shape="方块",bevel="有剖口",bevelCuts=[dict(faceId="F1")]))
        self.assertEqual(part_features(part,{})["bevel"],"待复核")
        part["geometryFeatures"]["thicknessCuts"] = dict(faces=[dict(faceId="F1")],unresolved=[])
        result = part_features(part,{})
        self.assertEqual((result["bevel"],result["bevelFaceIndices"]),("待复核",[]))
        self.assertIn("F1",result["bevelReason"])

    def test_square_end_face_is_not_a_thickness_bevel(self):
        cap = face("cap", [1, 0, 0], [[0, 0, 0], [0, 100, 0],
                                          [0, 100, 10], [0, 0, 10]])
        self.assertIsNone(_cut_section(cap, np.array([0., 0., 1.]), (0, 10)))

    def test_face_with_nonuniform_thickness_profile_is_not_auto_labeled(self):
        face_with_transition = face("transition", [1, 0, 1],
                                    [[0, 0, 0], [0, 100, 0], [-8, 100, 8],
                                     [-8, 50, 8], [-2, 50, 2], [-2, 0, 2]])
        self.assertEqual(_cut_section(face_with_transition, np.array([0., 0., 1.]),
                                      (0, 10)), "切面沿边的厚度截面不一致")

    def test_bevel_running_out_at_its_ends_is_measured_at_full_depth(self):
        # T2-3P-148 (2026-12-09 benchmark): full-depth ridges over the edge, rounded run-out at both ends.
        runout = face("runout", [1, 0, 1], [[0, 0, 0], [0, 60, 0], [-8, 55, 8], [-4, 57, 4],
                                            [-4, 3, 4], [-8, 5, 8]])
        cut = _cut_section(runout, np.array([0., 0., 1.]), (0, 10))
        self.assertTrue(cut["depthVariesAlongEdge"])
        self.assertAlmostEqual(cut["depthMm"], 8.)

    def test_stud_groups_are_excluded_from_holes_and_unlocated_markers(self):
        group = dict(id=71, boltSizeMm=19, toleranceMm=2,
                     holeType="HOLE_TYPE_SLOTTED", positions=[[1, 2, 3]])
        part = dict(openings=[], boltGroups=[group], finalFaces=[])
        self.assertEqual(measure_then_describe(part, {}, {71}), ("无孔", dict(rims=[], bolts=[], unlocated=0)))

    def test_rectangular_plate_with_a_thickness_step_is_not_a_block(self):
        # T2-3P-511 (2026-12-09 benchmark): square outline, part of the plate thinned by 4 mm.
        bottom = face("bottom", [0, 0, -1], [[0, 0, 0], [80, 0, 0], [80, 40, 0], [0, 40, 0]])
        top = face("top", [0, 0, 1], [[0, 0, 16], [40, 0, 16], [40, 40, 16], [0, 40, 16]])
        step = face("step", [0, 0, 1], [[40, 0, 12], [80, 0, 12], [80, 40, 12], [40, 40, 12]])
        outline = flat_outline(dict(finalFaces=[bottom, top, step]), np.array([0., 0., 1.]))
        self.assertEqual((outline["shape"], len(outline["faceLevelsMm"])), ("异形", 3))
        level = face("top", [0, 0, 1], [[0, 0, 16], [80, 0, 16], [80, 40, 16], [0, 40, 16]])
        self.assertEqual(flat_outline(dict(finalFaces=[bottom, level]), np.array([0., 0., 1.]))["shape"], "方块")

    def test_hole_inside_rectangular_plate_does_not_change_outline_class(self):
        plate = face("land", [0, 0, 1], [[0, 0, 0], [80, 0, 0], [80, 40, 0], [0, 40, 0]])
        plate["loops"].append(dict(vertices=[[10, 10, 0], [15, 10, 0],
                                               [15, 15, 0], [10, 15, 0]]))
        self.assertEqual(flat_outline(dict(finalFaces=[plate]), np.array([0., 0., 1.]))["shape"], "方块")
        plate["loops"][0]["vertices"][0:1] = [[0, 4, 0], [4, 0, 0]]
        self.assertEqual(flat_outline(dict(finalFaces=[plate]), np.array([0., 0., 1.]))["shape"], "异形")
