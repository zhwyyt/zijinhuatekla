import unittest
from unittest.mock import patch

import numpy as np
from shapely.affinity import rotate, translate
from shapely.geometry import Point, Polygon, box, mapping

from zijinhua_tekla.classifiers.profile_body_sections import angle_dimensions, dominant_profile, profile_body_sections, stable_sections
from zijinhua_tekla.geometry_facts.profile_junctions import end_face_contact


def profile(lo, hi, outline, offset=0):
    faces = []
    for x, normal in [(lo, -1), (hi, 1)]:
        faces.append(dict(id=str(x), normal=[normal, 0, 0], loops=[
            dict(vertices=[[x, y+offset, z] for y, z in list(ring.coords)[:-1]])
            for ring in [outline.exterior, *outline.interiors]]))
    return dict(native=dict(pathStart=[lo, offset, 0], pathEnd=[hi, offset, 0]),
                localGeometry=dict(facePlanes={f["id"]: dict(normal=f["normal"]) for f in faces}),
                finalFaces=faces)


def scan_at(sections):
    return dict(direction=[1., 0., 0.], basis=[[0., 0.], [1., 0.], [0., 1.]],
                frames=[dict(stationMm=s, sections={p: mapping(v) for p,v in items.items()}, issues={})
                        for s, items in sections])


def recognize(scan, parts, leaders, roles=None, links=None, **context):
    group = dict(members={p: dict(partId=p, source="型材延伸") for p in leaders},
                 components=[dict(partIds=[p], prioritySupportMm=size) for p,size in leaders.items()])
    frames = [dict(roles=r) for r in (roles or [{} for _ in scan["frames"]])]
    return profile_body_sections(scan, group, parts, frames, links or {}, roles is None, **context)


class ProfileBodyTests(unittest.TestCase):
    def test_end_face_fact_preserves_partial_and_full_coverage_semantics(self):
        section = box(-5, -5, 5, 5)
        profile_part = profile(0, 20, section)
        partial_host = profile(20, 40, box(-5, -5, 0, 5))
        full_host = profile(20, 40, section)

        partial = end_face_contact(profile_part, partial_host, [1, 0, 0])
        self.assertIsNotNone(partial)
        self.assertIsNone(end_face_contact(profile_part, partial_host, [1, 0, 0], full_face=True))
        self.assertIsNotNone(end_face_contact(profile_part, full_host, [1, 0, 0], full_face=True))

    def test_short_legs_of_one_profile_share_the_long_legs_instance(self):
        from zijinhua_tekla.geometry_facts.sections import profile_path_scans
        points = [[0,0,0],[250,0,0],[1650,1,0],[1950,1,0]]
        members = {str(i): dict(partId="p",regionId=f"p/{i}",source="型材路径直段") for i in (1,2,3)}
        group = dict(groupId="g",members=members,components=[
            dict(candidateIds=[str(i)],prioritySupportMm=size) for i,size in [(2,1400),(3,300),(1,250)]])
        axis = dict(origin=[0,0,0],groups=[group])
        for companions in ({}, {"endPlate":{}}):
            with patch("zijinhua_tekla.geometry_facts.sections.sample", return_value=scan_at([])) as sample:
                scans = profile_path_scans({},axis,group,{"p":dict(native=dict(contourPoints=points)),**companions})
            self.assertEqual([s["profileSegment"]["index"] for s in scans], [1,2,3])
            for call, vector in zip(sample.call_args_list,np.diff(points,axis=0)):
                np.testing.assert_allclose(call.args[2],vector/np.linalg.norm(vector))

    def test_material_alone_does_not_prove_a_stable_section(self):
        scan = scan_at([(0, {"p": box(0, 0, 8, 3)}), (10, {"p": box(0, 0, 7, 3)}),
                        (20, {"p": box(0, 0, 6, 3)})])
        scan["profileSegment"] = dict(partId="p", start=[0,0,0], end=[20,0,0])
        parts = {"p": dict(native=dict(kind="POLYBEAM_PATH_AND_PROFILE"))}
        hits, pending = recognize(scan, parts, {"p":20})
        self.assertFalse(hits)
        for frame in scan["frames"]:
            frame["sections"].clear()
        self.assertFalse(recognize(scan, parts, {"p":20})[0])

    def test_angle_legs_measured_from_repeated_sections_with_or_without_companions(self):
        angle = Polygon([(0,0),(80,0),(80,6),(6,6),(6,60),(0,60)])
        section = rotate(angle,27)
        self.assertEqual(angle_dimensions(section), (80,60,6))
        self.assertEqual(angle_dimensions(Polygon(section.exterior.coords[::-1])), (80,60,6))
        self.assertIsNone(angle_dimensions(box(0,0,80,6)))
        self.assertIsNone(angle_dimensions(box(0,0,80,60).difference(box(6,6,74,54))))
        for extra in ({}, {"plate":box(90,0,100,30)}):
            scan = scan_at([(0,{"p":box(0,0,10,6)}),(10,{"p":section,**extra}),(20,{"p":section})])
            scan["profileSegment"] = dict(partId="p",start=[0,0,0],end=[20,0,0])
            hit,_ = recognize(scan, {"p":{"native":{}},**extra}, {"p":20})
            self.assertEqual(hit["p"]["angleSectionMm"],dict(legs=[80,60],thickness=6,stations=[1,2]))
        competing = dict(members={"p":dict(partId="p",source="型材路径直段")},
                         components=[dict(partIds=[k],prioritySupportMm=20) for k in ("p","other")])
        hit,pending = profile_body_sections(scan,competing,{"p":{"native":{}},"other":{}},
                                             [dict(roles={}) for _ in scan["frames"]],{},True)
        self.assertFalse(hit)
        self.assertEqual(pending,{"p"})

    def test_local_profile_is_not_an_independent_body_seed(self):
        section=box(0,0,20,10)
        parts={"channel":profile(0,200,section)}
        scan=scan_at([(i*10,{"channel":section}) for i in range(1,20)])
        for roles in (None,[{"web":"腹板","top":"上翼缘","bottom":"下翼缘"}]*19):
            for links in ({},{frozenset(("web","channel")):[7]}):
                self.assertEqual(recognize(scan,parts,{"channel":200},roles,links,
                                           primary=False,established={"web","top","bottom"}),({},set()))

    def test_local_end_profiles_can_share_or_extend_beyond_beam_end(self):
        for angle in ([0,40],[-10,40],[960,1000]):
            self.assertEqual(dominant_profile({"beam":[[0,1000]],"angle":[angle]}),("beam",[0,1000]))
        for competitor in ([0,1000],[0,650],[990,1100]):
            self.assertIsNone(dominant_profile({"beam":[[0,1000]],"other":[competitor]}))

    def test_native_leg_uses_local_vector_and_keeps_changed_cross_sections_separate(self):
        tube = box(-5,-5,5,5).difference(box(-4,-4,4,4))
        solid = box(-5,-5,5,5)
        scan = scan_at([(x,{"p":s}) for x,s in [(0,tube),(10,tube),(20,solid),(30,solid)]])
        scan["profileSegment"] = dict(partId="p",start=[0,0,0],end=[30,0,0],index=2)
        intervals = []
        hits = stable_sections("p",{"native":{}},scan,intervals=intervals)
        self.assertEqual(len(hits[0].interiors),1)
        self.assertEqual(intervals,[[0,10],[20,30]])

    def test_solid_pipe_box_and_channel_are_all_profile_bodies(self):
        shapes = [Point(0, 0).buffer(5), Point(0, 0).buffer(8).difference(Point(0, 0).buffer(6)),
                  box(-8,-7,8,7).difference(box(-7,-6,7,6)),
                  Polygon([(0,0),(8,0),(8,1),(1,1),(1,7),(8,7),(8,8),(0,8)])]
        for section in shapes:
            with self.subTest(wkt=section.geom_type, area=section.area):
                scan = scan_at([(2, {"main": section}), (12, {"main": section})])
                hits, pending = recognize(scan, {"main": profile(0,20,section)}, {"main":20})
                self.assertEqual(hits["main"]["stations"], [0,1])
                self.assertFalse(pending)

    def test_end_to_end_geometry_without_weld_and_parallel_competition(self):
        section = box(-5,-5,5,5)
        parts = {p: profile(lo,hi,section) for p,lo,hi in [("a",0,20),("b",20,40)]}
        scan = scan_at([(5,{"a":section}),(15,{"a":section}),(25,{"b":section}),(35,{"b":section})])
        lands = {("a","b"): ["20"], ("b","a"): ["20"]}
        for part in parts.values():
            del part["finalFaces"]
        hits, pending = recognize(scan,parts,{"a":20,"b":20},lands=lands)
        self.assertEqual(set(hits),set(parts))
        self.assertEqual(hits["b"]["bodyPartIds"], ["a"])
        shifted = translate(section, yoff=40)
        parallel = scan_at([(5,{"a":section,"b":shifted}),(15,{"a":section,"b":shifted})])
        hits, pending = recognize(parallel,parts,{"a":20,"b":20})
        self.assertFalse(hits)
        self.assertEqual(pending,set(parts))

    def test_offset_disconnected_or_single_station_does_not_bridge(self):
        section = box(-5,-5,5,5)
        parts = {"a":profile(0,20,section), "b":profile(40,60,section)}
        scan = scan_at([(5,{"a":section}),(15,{"a":section}),(30,{}),(45,{"b":section}),(55,{"b":section})])
        hits,_ = recognize(scan,parts,{"a":21,"b":20},links={frozenset(parts):[1]})
        self.assertEqual(set(hits),{"a"})
        self.assertFalse(stable_sections("a",parts["a"],scan_at([(5,{"a":section})])))

    def test_connection_and_unrelated_occupancy_cannot_bridge_profiles(self):
        sect = box(-5,-5,5,5)
        scan = scan_at([(5,{"a":sect}),(15,{"a":sect}),(25,{"other":sect}),
                        (35,{"b":sect}),(45,{"b":sect})])
        parts = {"a":profile(0,25,sect), "b":profile(25,60,sect)}
        links = {frozenset(parts): ["model-link"]}
        lands = {("a","b"): ["25"], ("b","a"): ["25"]}
        hits,_ = recognize(scan,parts,{"a":25,"b":20},links=links,lands=lands)
        self.assertEqual(set(hits), {"a"})
        scan["frames"].pop(2)
        hits,_ = recognize(scan,parts,{"a":25,"b":20},links=links,lands={})
        self.assertEqual(set(hits), {"a"})

    def test_drift_and_holes_preserved(self):
        section = box(-9,-9,9,9).difference(box(-5,-5,5,5))
        part = dict(native=dict(pathStart=[0,0,0],pathEnd=[100,8,0]))
        scan = scan_at([(0,{"p":section}), (50,{"p":translate(section,xoff=4)}),
                        (100,{"p":box(-1,-9,17,9)})])
        self.assertEqual(set(stable_sections("p",part,scan)),{0,1})

    def test_mixed_body_rejects_side_by_side_profile(self):
        section = box(-8,-8,8,8)
        plates = {"web":box(-1,-7,1,7),"flange":box(-8,7,8,8)}
        after = {"p":section}
        parts = {p:profile(0,20,v) for p,v in plates.items()}
        parts["p"] = profile(20,60,section)
        scan = scan_at([(5,plates),(15,plates),(30,after),(50,after)])
        roles = [dict.fromkeys(plates,"板"),dict.fromkeys(plates,"板"),{},{}]
        lands = {("p",m): ["20"] for m in plates} | {(m,"p"): ["20"] for m in plates}
        hits,pending = recognize(scan,parts,{"p":40},roles,lands=lands)
        self.assertEqual(set(hits),{"p"})
        self.assertFalse(pending)
        self.assertEqual(set(recognize(scan,parts,{"p":40},roles,primary=False,established=set(plates),lands=lands)[0]),{"p"})
        alongside = scan_at([(5,{**plates,**after}),(15,{**plates,**after})])
        self.assertFalse(recognize(alongside,parts,{"p":40},roles[:2])[0])

    def test_mixed_body_through_opposite_faces_of_one_transverse_plate(self):
        section = box(-8,-8,8,8)
        faces = {"web":box(-1,-7,1,7),"flange":box(-8,7,8,8)}
        parts = {p:profile(0,20,v) for p,v in faces.items()}
        parts.update(p=profile(25,60,section), end=profile(20,25,section))
        scan = scan_at([(5,faces),(15,faces),(22,{"end":section}),(30,{"p":section}),(50,{"p":section})])
        roles = [dict.fromkeys(faces,"板")]*2 + [{},{},{}]
        lands = {("end","p"):["25"],("end","web"):["20"],("end","flange"):["20"]}
        hits,_ = recognize(scan,parts,{"p":35},roles,lands=lands)
        self.assertEqual(hits["p"]["intermediateLand"]["partId"],"end")
        del parts["end"]["localGeometry"]["facePlanes"]["20"]
        issues = {}
        missing,pending = recognize(scan,parts,{"p":35},roles,lands=lands,issues=issues)
        self.assertEqual((missing,pending), ({},{"p"}))
        self.assertIn("end/20", " ".join(issues["p"]))
        parts["end"]["localGeometry"]["facePlanes"]["20"] = dict(normal=[-1,0,0])
        del parts["end"]["finalFaces"]
        self.assertIn("p",recognize(scan,parts,{"p":35},roles,lands=lands)[0])
        lands["end","web"] = ["25"]
        self.assertFalse(recognize(scan,parts,{"p":35},roles,lands=lands)[0])

    def test_two_extensions_at_same_body_end_require_review(self):
        plates = {"web":box(-1,-7,1,7), "flange":box(-8,7,8,8)}
        sections = {"left":box(-8,-8,0,8), "right":box(0,-8,8,8)}
        parts = {p:profile(0,20,v) for p,v in plates.items()}
        parts.update({p:profile(20,60,v) for p,v in sections.items()})
        scan = scan_at([(5,plates),(15,plates),(30,sections),(50,sections)])
        roles = [dict.fromkeys(plates,"板"),dict.fromkeys(plates,"板"),{},{}]
        lands = {(pid,m): ["20"] for pid in sections for m in plates}
        lands.update({(m,pid): ["20"] for pid in sections for m in plates})
        hits,pending = recognize(scan,parts,dict.fromkeys(sections,40),roles,lands=lands)
        self.assertFalse(hits)
        self.assertEqual(pending,set(sections))
