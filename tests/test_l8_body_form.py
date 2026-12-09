import unittest

import numpy as np
from shapely.geometry import box, mapping

from zijinhua_tekla.t3.judge.section_main_material import describe_longitudinal_form
from zijinhua_tekla.geometry_facts.body_form import body_form_facts


def run_form(widths, *, names=("H",), path=None, missing_leg=None, missing_station=None):
    scans, frames = [], []
    parts = {"body":{"native":{}}}
    for i in range(len(path)-1 if path else 1):
        raw = []
        for j,width in enumerate(widths):
            raw.append(dict(stationMm=j*100,issues={},sections={
                "body":mapping(box(-width/2,-10,width/2,10)),
                "outside":mapping(box(100,0,200+j*100,20))}))
            supported = i!=missing_leg and j!=missing_station
            frames.append(dict(scan=i, roles={"body":"主体板"} if supported else {}))
        scan = dict(frames=raw)
        if path:
            scan["profileSegment"] = dict(partId="body",index=i+1,start=path[i],end=path[i+1])
        scans.append(scan)
    if path:
        parts["body"]["native"]["contourPoints"] = path
    facts = body_form_facts(dict(primary=scans[0],local=scans[1:]),frames,{"body"},parts)
    return describe_longitudinal_form([dict(sectionType=n) for n in names],facts)


class BodyFormTests(unittest.TestCase):
    def test_straight_body_and_changes_in_section(self):
        fixed = run_form([200,200,200])
        self.assertEqual((fixed["form"],fixed["axis"]["shape"],fixed["axis"]["bendCount"]),("同截面","直线",0))
        for widths,names in [([200,230,260],("H",)),([200]*3,("带翼缘十字","BOX"))]:
            self.assertEqual(run_form(widths,names=names)["sectionVariation"],"变截面")

    def test_native_turns_require_all_legs_and_keep_variation(self):
        points = [[0,0,0],[100,0,0],[100,100,0],[200,100,0]]
        one = run_form([100]*3,path=points[:3])
        # The form is the section variation; bends stay on the axis (user definition, 2026-12-09).
        self.assertEqual((one["form"],one["axis"]["bendCount"]),(one["sectionVariation"],1))
        both = run_form([100,120,140],path=points)
        self.assertEqual((both["form"],both["sectionVariation"],both["axis"]["bendCount"]),("变截面","变截面",2))
        self.assertIsNone(run_form([100]*3,path=points,missing_leg=1)["axis"]["bendCount"])

    def test_unsupported_middle_and_single_station(self):
        for f in [run_form([100]),run_form([100]*3,missing_station=1)]:
            self.assertEqual((f["sectionVariation"],f["axis"]["bendCount"]),("未知",None))


    def test_four_walls_share_a_terminal_turn(self):
        from zijinhua_tekla.geometry_facts.body_form import _box_wall_turn
        walls = frozenset("abcd")
        primary = dict(direction=[0,0,1],origin=[0,0,0],basis=[[1,0],[0,1],[0,0]])
        local = dict(partIds=sorted(walls),direction=(np.array([.2,0,1])/np.hypot(.2,1)).tolist())
        centres = {walls:[(z,max(0,z)*.2,0) for z in (-60,-40,-20,20,40,60)]}
        parts = {p:dict(native=dict(contourPoints=[[x,0,-60],[x,0,0],[x+12,0,60]],
                                    contourFeatures=[dict(chamferType="CHAMFER_NONE")]*3))
                 for p,x in zip(sorted(walls),(-5,-5,5,5))}
        axis = _box_wall_turn(primary,local,centres,walls,parts)
        self.assertEqual(axis["bendCount"],1)
        np.testing.assert_allclose(axis["turnPointsGlobalMm"],[[0,0,0]],atol=.001)
        parts["a"]["native"]["contourPoints"][-1][0] -= 12
        self.assertIsNone(_box_wall_turn(primary,local,centres,walls,parts))
        del parts["a"]["native"]["contourPoints"]
        self.assertIsNone(_box_wall_turn(primary,local,centres,walls,parts))

class BenchmarkFormRules(unittest.TestCase):
    """Rules confirmed on the Xuhui T2 benchmark (docs/verification/2026-12-09-benchmark-xuhui-t2.md)."""

    def test_one_straight_side_each_way_keeps_a_haunched_member_straight(self):
        import numpy as np
        from zijinhua_tekla.geometry_facts.body_form import envelope_sides
        stations = np.arange(0., 1001., 100.)
        def rows(v_max, u_shift=lambda s: 0.):
            return [(s, np.array([u_shift(s), 0.]), np.array([u_shift(s)+200., v_max(s)])) for s in stations]
        haunch = envelope_sides(rows(lambda s: 450.+max(0., s-600.)*.2))
        self.assertLessEqual(min(haunch["uMin"], haunch["uMax"]), 1.)
        self.assertLessEqual(min(haunch["vMin"], haunch["vMax"]), 1.)
        bent = envelope_sides(rows(lambda s: 450., u_shift=lambda s: max(0., s-500.)*.2))
        self.assertGreater(min(bent["uMin"], bent["uMax"]), 1.)       # both lateral sides turn together
        end_cut = rows(lambda s: 450.)
        end_cut[0] = (0., np.array([10., 24.]), np.array([190., 474.]))  # shifted end station
        self.assertEqual(max(envelope_sides(end_cut).values()), 0.)
        self.assertIsNone(envelope_sides(end_cut[:3]))

    def test_single_prismatic_profile_is_same_section(self):
        from zijinhua_tekla.geometry_facts.body_form import prismatic_profile
        from zijinhua_tekla.t3.judge.section_main_material import describe_longitudinal_form
        self.assertTrue(prismatic_profile("BH400*150*8*8"))
        self.assertFalse(prismatic_profile("PHI500-300-10*200"))
        axis = dict(shape="圆弧与直段组合", bendCount=1)
        facts = dict(scans=[dict(complete=True, partIds=["p"])], mainIds=["p"], axis=axis, prismaticProfile=True)
        self.assertEqual(describe_longitudinal_form([], facts)["form"], "同截面")
        self.assertEqual(describe_longitudinal_form([], dict(facts, prismaticProfile=False))["form"], "未知")

    def test_arc_meeting_straight_leg_counts_one_bend(self):
        from zijinhua_tekla.geometry_facts.curved_path import bend_count
        arc, line = dict(kind="三点圆弧"), dict(kind="控制直段")
        self.assertEqual(bend_count([arc, line], [0.3]), 1)
        self.assertEqual(bend_count([line, line], [0.3]), 0)
        self.assertEqual(bend_count([line, line], [12.]), 1)
