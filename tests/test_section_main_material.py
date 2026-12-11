import unittest

import numpy as np
from shapely.geometry import Polygon, box, mapping

from zijinhua_tekla.t3.judge.body_membership import exposed_members, longitudinal_body
from zijinhua_tekla.t3.judge import section_main_material as naming
from zijinhua_tekla.t3.judge.section_main_material import flat_spine_roles
from zijinhua_tekla.geometry_facts.sections import plate_layout_facts

from zijinhua_tekla.t3.judge.section_main_material import follow_shared_wall_cells, match_section, strip, trace_body_sections
from zijinhua_tekla.geometry_facts.body_occupancy import occupancy_facts, side_attachment_facts
from zijinhua_tekla.interpretation.body_occupancy import local_occupancy, local_side_attachment
from zijinhua_tekla.t3.l7_membership import settle_nonmembers


class MainSectionTests(unittest.TestCase):
    def test_single_profile_section_named_from_measured_shape(self):
        # No profile name is read. H: two flanges joined by a web, whatever their slope, width or
        # offset. Box: one hollow inside a non-circular outline. Everything else stays 整体型材.
        from shapely import affinity
        from shapely.geometry import Point
        from zijinhua_tekla.t3.publish import section_name
        web = box(-3,-90,3,90)
        def flange(y0, y1, tilt=0, x0=-50, x1=50):
            return affinity.rotate(box(x0,y0,x1,y1), tilt, origin=(0,(y0+y1)/2))
        def tube(outer, inner):
            return outer.difference(inner)
        tapered = Polygon([(-50,100),(50,100),(50,92),(3,84),(3,-84),(50,-92),(50,-100),(-50,-100),
                           (-50,-92),(-3,-84),(-3,84),(-50,92)])
        shapes = {
            "H型": [web.union(flange(90,100)).union(flange(-100,-90)), tapered,
                    web.union(flange(90,100,10)).union(flange(-100,-90)),
                    web.union(flange(90,100,25)).union(flange(-100,-90)),
                    web.union(flange(90,100,x0=-80,x1=80)).union(flange(-100,-90,x0=-40,x1=40)),
                    web.union(flange(90,100,x0=-20,x1=80)).union(flange(-100,-90))],
            "箱型": [tube(box(-100,-100,100,100), box(-90,-90,90,90)),
                     tube(box(-100,-100,100,100).buffer(-20).buffer(20), box(-90,-90,90,90).buffer(-10).buffer(10)),
                     tube(Polygon([(-100,-100),(100,-100),(70,100),(-70,100)]),
                          Polygon([(-90,-90),(90,-90),(63,90),(-63,90)]))],
            "整体型材": [tube(Point(0,0).buffer(100), Point(0,0).buffer(90)),
                         tube(Point(0,0).buffer(100,resolution=2), Point(0,0).buffer(90,resolution=2)),
                         box(-50,90,50,100).union(box(-3,-100,3,90)),                                     # tee
                         box(-40,90,10,100).union(box(-40,-100,10,-90)).union(box(-40,-90,-34,90)),       # channel
                         web.union(box(-3,90,50,100)).union(box(-50,-100,3,-90)),                         # zed
                         box(-50,-3,50,3).union(box(-3,-50,3,50)),                                        # cross
                         box(0,0,100,10).union(box(0,0,10,100))]}                                         # angle
        for expected, cases in shapes.items():
            for index, section in enumerate(cases):
                frames = [dict(stationMm=x, sections={"body": mapping(section)}) for x in (0, 100, 200)]
                ledger = dict(system="PROFILE", parts=[dict(partId="body", state="MAIN", profile="名称不参与")],
                              frames=[dict(scan=0, stationMm=x, roles={"body": "整体型材段"}) for x in (0, 100, 200)])
                with self.subTest(expected=expected, case=index):
                    self.assertEqual(section_name(ledger, dict(primary=dict(frames=frames), local=[])), expected)

    def test_corbel_with_a_second_joint_plate_on_its_web(self):
        # T2-4GKL-1: H spine T2-4B301 (web) / T2-4B251, T2-4B-12 (flanges); T2-4B287 off the web
        # reaches another member; T2-4B363 continues the web below the bottom flange.
        from test_staged_part_roles import slab
        from zijinhua_tekla.geometry_facts.profile_attachments import coplanar_plates
        from zijinhua_tekla.t3.judge.profile_corbel_roles import _interfaces_on_one_core
        interfaces = {"web": {"beam": [1]}, "tab": {"other": [2]}}
        core = dict(lateral=True, resolved=["web", "tab", "top", "bottom"])
        self.assertTrue(_interfaces_on_one_core(core, interfaces))
        self.assertTrue(_interfaces_on_one_core(dict(core, section=dict(layouts=[])), interfaces))  # type unknown
        self.assertFalse(_interfaces_on_one_core(dict(core, resolved=["web", "top"]), interfaces))  # tab not reached
        self.assertFalse(_interfaces_on_one_core(dict(core, lateral=False), interfaces))
        geometry = dict(web=slab(0,200,0,300,0,10), below=slab(0,200,300,400,0,10), apart=slab(0,200,300,400,20,30))
        for pid, part in geometry.items():
            part["family"] = "直板"
        self.assertEqual(coplanar_plates(geometry, "web", ["below", "apart"]), ["below"])

    def test_two_h_layouts_pick_the_web_with_the_outer_joint(self):
        # T3-5GKZ-2: web T3-P-4950 (outer joint) with both flanges, and a local H formed by
        # T3-P-4992 under the top flange and the mid-height plate T3-P-4694.
        from zijinhua_tekla.t3.judge.profile_corbel_roles import _section_roles
        full = [dict(coverage=1.0)]
        section = dict(layouts=[dict(web="web", flanges=["top", "bottom"], contacts=[full, full]),
                                dict(web="rib", flanges=["top", "mid"], contacts=[full, full])])
        self.assertEqual(_section_roles(section, {"web": {"beam": [1]}})[0], {"web":"牛腿腹板","top":"牛腿翼缘","bottom":"牛腿翼缘"})
        self.assertEqual(_section_roles(section, {"top": {"beam": [1]}})[0], {})   # joint not on a web: still open
        self.assertEqual(_section_roles(section)[0], {})

    def test_protrusion_between_sampled_stations_is_outside(self):
        # T2-4GKL-1 T2-4B366: a skewed plate whose protruding corner lies between sampled stations.
        from zijinhua_tekla.geometry_facts.sections import envelope_reach
        from zijinhua_tekla.t3.judge.attachment_regions import spatial_state
        frames = [dict(stationMm=x, sections={"beam": mapping(box(-150, -500, 150, 500))}) for x in (0, 50, 100)]
        scan = dict(origin=[0, 0, 0], direction=[1.0, 0, 0], basis=[[0, 0], [1, 0], [0, 1]], frames=frames,
                    framesByStation={f["stationMm"]: f for f in frames})
        ledger = dict(frames=[dict(scan=0, stationMm=x, roles={"beam": "整体型材段"}) for x in (0, 50, 100)])
        skew = dict(localGeometry=dict(materialVertices=[[40, -8, 0], [90, -210, 0], [40, -8, 300], [90, -210, 300]]))
        inside = dict(localGeometry=dict(materialVertices=[[40, -8, 0], [90, -140, 0]]))
        reach = envelope_reach(ledger, dict(primary=scan, local=[]), dict(skew=skew, inside=inside))
        self.assertAlmostEqual(reach["skew"], 60.0)
        self.assertEqual(reach["inside"], 0.0)
        sampled = [dict(areaMm2=100.0, outsideMm2=0.0)]
        self.assertEqual(spatial_state(sampled, reach["skew"]), "跨主体包络")
        self.assertEqual(spatial_state(sampled, reach["inside"]), "主体包络内")
        self.assertEqual(spatial_state(sampled), "主体包络内")

    def test_section_name_cannot_change_membership(self):
        import json
        from hashlib import sha256
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace
        from unittest.mock import patch
        from zijinhua_tekla.t3 import l7_l8_material as runner, l7_membership, l8_form

        plates = dict(web=box(-5,-50,5,50), top=box(-30,50,30,60), bottom=box(-30,-60,30,-50))
        axis = [0,0,1]
        polygons = {pid:mapping(g) for pid,g in plates.items()}
        group = dict(direction=axis, members={p:dict(partId=p,source="板") for p in plates},
                     components=[dict(partIds=list(plates),prioritySupportMm=100)])
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            def write(name, **payload):
                path = folder/name
                path.write_text(json.dumps(dict(batchId="batch",**payload)), encoding="utf8")
                return path
            geo = write("geo",parts=[dict(id=p,part=p,assembly="sample",native=dict(profile="PL"))
                                     for p in plates])
            dirs = write("dirs",sourceSha256=sha256(geo.read_bytes()).hexdigest(),
                         parts=[dict(partId=p,assembly="sample",regions=[dict(plateNormal=[1,0,0])]) for p in plates])
            candidate = write("axis",assemblies=[dict(assembly="sample",groups=[group],geometryRelations=[],boltRelations=[])])
            section = write("sections",assembly="sample",positions=list(plates),local=[],
                            candidateSha256=sha256(candidate.read_bytes()).hexdigest(),
                            primary=dict(direction=axis,basis=[[1,0],[0,1],[0,0]],frames=[
                                dict(stationMm=z,sections=polygons,issues={}) for z in [0,100,200]]))
            args = SimpleNamespace(geometry=geo,directions=dirs,candidates=candidate,section=section,output=folder)
            def result():
                runner.run(args)
                data = json.loads((folder/"sample.json").read_bytes())
                return data["system"], {p["partId"] for p in data["parts"] if p["state"]=="MAIN"}
            self.assertEqual(result(), ("H",set(plates)))
            first_frame = json.loads((folder/"sample.json").read_bytes())["frames"][0]
            self.assertEqual(first_frame["plateLayout"]["opposedStrips"][0]["center"], "web")
            self.assertIn("endLandCandidates",json.loads((folder/"sample.json").read_bytes())["missingFacts"])
            with patch.object(naming,"match_section",return_value=[]), patch.object(naming,"flat_spine_roles",return_value={}):
                self.assertEqual(result(), ("拼板（截面类型待定）",set(plates)))
            with patch.object(l8_form, "name_plate_segment", return_value=(
                    "任意名称", dict.fromkeys(plates, "整体型材段"))):
                self.assertEqual(result(), ("任意名称",set(plates)))
            with patch.object(l7_membership,"longitudinal_body",return_value=[]), patch.object(naming,"match_section") as name:
                self.assertEqual(result(), ("主体待核",set()))
                name.assert_not_called()
            # The source below still includes every section polygon.
            with patch.object(runner, "measure_body_layouts"):
                self.assertEqual(result(), ("拼板（截面事实缺项，需重建）", set(plates)))

    def test_cross_naming_uses_fixed_members_at_adjacent_stations(self):
        from shapely.affinity import rotate, translate
        core = dict(web=box(-75,-5,100,5), low=box(-5,-60,5,-5), high=box(-5,5,5,80))
        caps = dict(left=box(-85,-25,-75,25), right=box(100,-25,110,25),
                    bottom=box(-25,-70,25,-60), top=box(-25,80,25,90))

        def name(frames, members=None):
            members = frozenset(frames[0]) if members is None else members
            stations = []
            for i,frame in enumerate(frames):
                polygons = {p:rotate(g,31,origin=(0,0)) for p,g in frame.items()}
                strips = [s for p,g in polygons.items() if (s:=strip(p,g))]
                stations.append((100*i,plate_layout_facts(strips, polygons, {}, [0,1])))
            return naming.name_plate_segment(members,stations)

        full = core | caps
        kind,roles = name([full]*3)
        self.assertEqual(kind,"带翼缘十字")
        self.assertEqual({p for p,r in roles.items() if r=="十字柱端部翼缘"},set(caps))
        self.assertEqual(name([core]*3)[0],"十字形")
        self.assertEqual(name([dict(web=core["web"],across=box(-5,-60,5,80))]*3)[0],"十字形")
        offset = full | dict(low=translate(core["low"],xoff=25))
        detached = full | dict(top=translate(caps["top"],yoff=8))
        enclosure = full | dict(left=box(-85,-70,-75,90),right=box(100,-70,110,90),
                                top=box(-75,80,100,90),bottom=box(-75,-70,100,-60))
        for frames in ([offset]*3, [detached]*3, [enclosure]*3, [offset,full,offset]):
            self.assertNotIn(name(frames)[0],("十字形","带翼缘十字"))
        self.assertNotIn(name([full]*3, frozenset(full)|{"unmeasured"})[0],("十字形","带翼缘十字"))

    def test_single_strip_continues_through_local_end_attachments(self):
        wide = box(0, 0, 600, 40)
        end = box(200, 40, 216, 130)
        attached = {"wide":wide, "end":end}
        bare = {"wide":wide}
        group = dict(members={p:dict(partId=p) for p in attached})
        normals = {p:[[0,1,0]] for p in attached}
        def trace(stations, sections):
            frames = [dict(stationMm=z,issues={},sections={p:mapping(g) for p,g in parts.items()})
                      for z,parts in zip(stations,sections)]
            return longitudinal_body(dict(direction=[0,0,1],frames=frames),group,normals,{})
        self.assertEqual(trace([0,100,200,1500,3000,5000,5900,5995],
                               [attached,attached,bare,bare,bare,bare,attached,attached]),
                         [frozenset(bare)]*8)
        self.assertEqual(trace([0,1000,1001,1002,1003,1004,3000],
                               [{},bare,bare,bare,bare,bare,{}]), [])
        self.assertEqual(trace([0,2000,2500,3000,5000],[bare,bare,{},bare,bare]), [])
        self.assertEqual(trace([0,2000],[{"wide":box(0,0,40,40)}]*2), [frozenset(bare)]*2)
        mixed = trace(list(range(0,900,100)),[bare]*4+[attached]*5)
        self.assertTrue(all("wide" in m for m in mixed) and len(mixed)==9)
        for parts in (bare, attached, dict(attached,other=box(200,-90,216,0))):
            for p in parts:
                group["members"][p] = dict(partId=p)
                normals[p] = [[0,1,0]]
            observed = trace([0,1000,2000],[parts]*3)
            self.assertEqual(observed,[frozenset(parts)]*3)

    def test_box_tracks_witnessed_corners_through_gap_and_overlap(self):
        from shapely.affinity import translate
        base=dict(left=box(-100,-100,-90,100),right=box(90,-100,100,100),
                  top=box(-90,90,90,100),bottom=box(-90,-100,90,-90))
        def trace(offsets,links):
            frames=[]
            for i,dx in enumerate(offsets):
                sections=dict(base,right=translate(base["right"],xoff=dx))
                frames.append(dict(stationMm=i*100,issues={},sections={p:mapping(g) for p,g in sections.items()}))
            return longitudinal_body(dict(direction=[0,0,1],frames=frames),
                                     dict(members={p:dict(partId=p) for p in base}),
                                     {p:[[1,0,0]] for p in base},links)
        walls=frozenset(base)
        self.assertEqual(trace([0,0,1,2,-1,0],{}),[walls]*6)
        links={frozenset(("right",p)):[1] for p in ("top","bottom")}
        self.assertEqual(trace([2]*6,links),[walls]*6)
        self.assertFalse(trace([2]*6,{}))
        self.assertFalse(trace([8]*6,links))

    def test_measured_slightly_skew_box_keeps_all_four_exterior_walls(self):
        corners = [
            [(-822.471031,445.784391),(-822.478606,-422.215021),(-838.478606,-422.215469),(-838.471031,445.784531)],
            [(61.445923,445.785063),(61.474324,-422.214936),(45.438347,-422.214798),(45.445922,445.785202)],
            [(61.528370,461.777246),(61.469684,445.777246),(-838.471770,445.785101),(-838.471630,461.785101)],
            [(61.528230,-422.208672),(61.475935,-438.208672),(-838.471630,-438.216526),(-838.471770,-422.216526)],
        ]
        members={str(i):Polygon(loop) for i,loop in enumerate(corners)}
        self.assertEqual(exposed_members(members,{}),members.keys())

    def test_compact_profile_in_continuous_body_vs_member_change(self):
        part=dict(localGeometry=dict(materialVertices=[[x,y,z] for x in (45,55)
                     for y in (0,15) for z in (0,15)]))
        frames=[dict(stationMm=x,roles={"wall":"主体板"},participating=["wall"] if x!=50 else ["wall","p"])
                for x in (40,50,60)]
        scan=dict(origin=[0,0,0],direction=[1,0,0],basis=[[0,0],[1,0],[0,1]],
                  frames=[dict(issues={}) for _ in frames])
        check=lambda:local_occupancy(occupancy_facts("p",part,{"wall","new"},frames,scan,{},False))
        self.assertTrue(check())
        frames[-1]["roles"]={"new":"主体板"}
        self.assertIsNone(check())

    def test_side_plate_can_extend_beyond_host_but_an_aligned_successor_is_not_excluded(self):
        axis=[1.,0,0]
        scan=dict(direction=axis,basis=[[0,0],[1,0],[0,1]],origin=[0,0,0],
                  frames=[dict(sections={"host":mapping(box(0,0,10,10))},issues={}) for _ in range(2)])
        def member(lo,hi,y):
            return dict(localGeometry=dict(materialVertices=[[x,u,z] for x in (lo,hi)
                        for u in (y,y+10) for z in (0,10)]),
                        native=dict(kind="STRAIGHT_BEAM_PATH_AND_PROFILE",pathStart=[lo,0,0],pathEnd=[hi,0,0]))
        parts={"host":member(0,1000,0),"plate":member(970,1010,10)}
        links={frozenset(parts):[1]}
        frames=[dict(stationMm=x,roles={"host":"整体型材段"}) for x in (975,985)]
        def attachment():
            return local_side_attachment(side_attachment_facts("plate",{"host"},parts,links,scan,frames))
        self.assertTrue(attachment())
        parts["plate"]=member(970,1010,0)
        self.assertIsNone(attachment())
        parts["plate"]=member(1000,1040,10)
        self.assertIsNone(attachment())

    def test_plate_straddling_the_body_end_is_local_occupancy(self):
        # T2-4GKL-1 T2-4B-401: a plate standing beside the beam, half on it, half past its end.
        stations=list(range(0,1200,100))
        def setup(plate_box=(10,0,12,10), end_roles=None):
            frames,raw=[],[]
            for x in stations:
                roles={"beam":"整体型材段"} if x<=900 else {}
                if x==900 and end_roles: roles=end_roles
                cuts={k:mapping(box(0,0,10,10)) for k in roles}
                part_here=850<=x<=1150
                if part_here:
                    cuts["plate"]=mapping(box(*plate_box))
                frames.append(dict(stationMm=x,roles=roles,participating=list(cuts)))
                raw.append(dict(sections=cuts,issues={}))
            return frames,dict(origin=[0,0,0],direction=[1,0,0],basis=[[0,0],[1,0],[0,1]],frames=raw)
        part=dict(localGeometry=dict(materialVertices=[[x,u,z] for x in (850,1150) for u in (10,12) for z in (0,10)]))
        linked={frozenset(("plate","beam")):[1]}
        def check(frames,scan,links=linked):
            return local_occupancy(occupancy_facts("plate",part,{"beam","other"},frames,scan,links,True))
        self.assertEqual(check(*setup())["straddledBodyEnd"],"END")
        self.assertIsNone(check(*setup(plate_box=(5,0,12,10))))           # cuts into the beam band
        self.assertIsNone(check(*setup(),links={}))                        # not connected to the body
        self.assertIsNone(check(*setup(end_roles={"other":"整体型材段"})))  # the body section changes

    def test_shared_wall_preserves_closed_host_and_true_terminal_transition(self):
        plates = dict(left=(-100,-100,-90,100),shared=(90,-100,100,100),
                      top=(-90,90,90,100),bottom=(-90,-100,90,-90),
                      side=(300,-100,310,100),upper=(100,90,300,100),lower=(100,-100,300,-90))
        strips = {p:strip(p,box(*bounds)) for p,bounds in plates.items()}
        host = {"left","shared","top","bottom"}
        side = {"shared","side","upper","lower"}
        def match(ids):
            return match_section(plate_layout_facts([strips[p] for p in ids], {}, {}, [0,1]), "BOX")[0]
        for complete,local_only,expected in [(True,True,side-host),(False,True,set()),(True,False,set())]:
            initial = host if local_only else host|side
            end = host|side if complete else (host|side)-{"left"}
            scans = [(0,initial),(0,initial),(1,host|side),(1,end)]
            frames = [dict(scan=i,stationMm=k*100,participating=list(ids)) for k,(i,ids) in enumerate(scans)]
            samples = [([strips[p] for p in ids],None,[0,1]) for _,ids in scans]
            proposals = [[match(host)],[match(host)],[match(side)],[match(side)]]
            raw = [dict(sections={p:mapping(box(*plates[p])) for p in ids},issues={}) for _,ids in scans]
            facts = follow_shared_wall_cells(frames,samples,proposals,{},set(),raw)
            self.assertEqual(set(facts),expected)
            self.assertEqual(set(proposals[-1][0][1]),host if expected else side)

    def test_unlabelled_members_survive_square_ribs_and_width_change(self):
        main = box(-100,-5,100,5)
        low, high = box(15,-25,35,-5), box(15,5,35,25)
        phases = [dict(main=main,low=low,high=high)]*3 + [
            dict(main=main,new_low=box(15,-11,35,-5),new_high=box(15,5,35,11))]*3
        ids = set().union(*phases)
        group = dict(members={pid:dict(partId=pid) for pid in ids})
        frames = [dict(stationMm=i*100,sections={p:mapping(g) for p,g in row.items()},issues={})
                  for i,row in enumerate(phases)]
        scan = dict(direction=[0,0,1],frames=frames)
        normals = {p:[[0,1,0]] for p in ids}
        self.assertFalse(longitudinal_body(scan, group, normals, {}))
        members = longitudinal_body(scan, group, normals, {}, {("low","new_low"):10,("high","new_high"):10})
        self.assertEqual(members,[set(row) for row in phases])
        self.assertEqual(flat_spine_roles(phases[0],{})["high"],"主体纵向条板")
        self.assertFalse(flat_spine_roles({"a":main,"b":high},{}))

    def test_closed_shell_excludes_internal_divider_before_naming(self):
        plates = dict(left=box(-100,-100,-90,100),right=box(90,-100,100,100),
                      top=box(-90,90,90,100),bottom=box(-90,-100,90,-90),
                      divider=box(-5,-90,5,90))
        self.assertEqual(exposed_members(plates,{}),set(plates)-{"divider"})

    def test_curved_body_settles_parts_wholly_within_its_path(self):
        ledger={"p":dict(state="MAIN",observations=[],hits=[1])}
        for pid in "ce":
            ledger[pid]=dict(state="REVIEW",observations=[],hits=[])
        axis=[1,0,0]
        section=dict(primary=dict(curvedPathId="p",containedPartIds=["c"],direction=axis,frames=[]),local=[])
        candidate=dict(groups=[dict(direction=axis,members={})])
        settle_nonmembers(ledger,[],section,candidate,{},set())
        self.assertEqual(ledger["c"]["state"],"OUTSIDE_BODY")
        self.assertEqual(ledger["c"]["bodyWitnessIds"],["p"])
        self.assertEqual(ledger["e"]["state"],"REVIEW")   # reaches past the path ends
        ledger["c"]["state"]="REVIEW"; ledger["p"]["state"]="REVIEW"
        settle_nonmembers(ledger,[],section,candidate,{},set())
        self.assertEqual(ledger["c"]["state"],"REVIEW")   # no confirmed body, nothing settles

    def test_lapped_plate_may_run_past_the_body_end_only(self):
        from zijinhua_tekla.t3.l7_membership import overhangs_body_end
        def frames(roles):
            return [dict(scan=0,stationMm=i,roles=r) for i,r in enumerate(roles)]
        h, empty = {"h":"上翼缘"}, {}
        self.assertTrue(overhangs_body_end([2,3,4,5],frames([h,h,h,empty,empty,empty]),"h"))
        self.assertTrue(overhangs_body_end([0,1,2,3],frames([empty,empty,empty,h,h,h]),"h"))
        # The body resumes after the gap: not an end.
        self.assertFalse(overhangs_body_end([2,3,4],frames([h,h,h,empty,empty,{"x":"腹板"}]),"h"))
        # Never leaves the body, or is not held by this host before entering.
        self.assertFalse(overhangs_body_end([1,2],frames([h,h,h,h]),"h"))
        self.assertFalse(overhangs_body_end([2,3],frames([h,{"x":"腹板"},h,empty]),"h"))

    def test_stacked_faces_on_a_profile_host_are_checked_face_by_face(self):
        import numpy as np
        from test_staged_part_roles import slab
        from zijinhua_tekla.geometry_facts.contacts import face_cache
        from zijinhua_tekla.geometry_facts.part_relations import stacked_faces
        plate, host = face_cache(slab(0,50,0,20,10,12)), face_cache(slab(-10,60,-5,25,0,10))
        normal = np.array([0.,0.,1.])
        self.assertEqual(stacked_faces(plate,host,normal,None)["kind"],"STACKED_FACES")
        self.assertIsNone(stacked_faces(plate,host,normal,np.array([1.,0.,0.])))

    def test_membership_needs_body_coverage_at_every_observation(self):
        group={k:"箱型柱壁" for k in "abcd"}
        frames=[dict(scan=0,stationMm=i,roles=group if i==0 else {},
                     participating=list(s)) for i,s in enumerate(["abcd","abct","u"])]
        ledger={pid:dict(state="MAIN") for pid in group}
        for pid,station in [("t",1),("u",2),("v",1)]:
            ledger[pid]=dict(state="REVIEW",observations=[[0,station]],hits=[])
        frames[1]["participating"].append("v")
        axis=[1,0,0]
        section=dict(primary=dict(direction=axis,frames=[dict(issues={}) for _ in frames]),local=[])
        candidate=dict(groups=[dict(direction=axis,members={})])
        settle_nonmembers(ledger,frames,section,candidate,{},set())
        self.assertEqual(ledger["t"]["state"],"OUTSIDE_BODY")
        self.assertEqual(ledger["u"]["state"],"REVIEW")
        section["primary"]["frames"][1]["issues"]={"t":"INCOMPLETE"}
        ledger["v"]["state"]="REVIEW"
        settle_nonmembers(ledger,frames,section,candidate,{},set())
        self.assertEqual(ledger["v"]["state"],"REVIEW")

    def test_reference_drifts_into_local_h_while_web_and_lower_flange_continue(self):
        def triple(web, top, bottom):
            return (1, {web:"腹板", top:"上翼缘", bottom:"下翼缘"}, [])
        left=triple("web","left-top","bottom")
        right=triple("web","right-top","bottom")
        local=triple("local-web","local-top","left-top")
        frames=[dict(stationMm=s) for s in (0,10,20,80,150)]
        anchored=[[local],[local],[],[right],[right]]
        options=[[local,left],[local,left],[left],[right],[right]]
        result=trace_body_sections(frames,anchored,options)
        self.assertEqual([row[0] for row in result],[left,left,left,right,right])

    def test_inner_full_height_plate_and_side_attachment(self):
        parts = {"top":(-90,90,90,100), "bottom":(-90,-100,90,-90),
                 "left":(-100,-100,-90,100), "right":(90,-100,100,100),
                 "inner":(-5,-90,5,90), "attached":(100,-5,150,5)}
        strips=[strip(pid,box(*bounds)) for pid,bounds in parts.items()]
        results=match_section(plate_layout_facts(strips, {}, {}, [0,1], [10,0]), "BOX")
        self.assertEqual(set(results[0][1]),{"left","right","top","bottom"})

    def test_gap_keeps_distance_and_requires_evidence(self):
        strips=[strip(pid,box(*bounds)) for pid,bounds in
                [("left",(-100,-100,-90,100)),("bottom",(-90,-100,90,-90)),
                 ("right",(90.469,-100,100.469,100)),("top",(-90,90,90,100))]]
        self.assertFalse(match_section(plate_layout_facts(strips, {}, {}, [0,1], [0,0]), "BOX"))
        links={frozenset(("right",pid)):[n] for n,pid in enumerate(("bottom","top"),1)}
        matches=match_section(plate_layout_facts(strips, {}, links, [0,1], [0,0]), "BOX")
        self.assertEqual(len(matches),1)
        self.assertAlmostEqual(max(j["gapMm"] for j in matches[0][2]),.469)

    def test_h_triple_and_stacked_secondary(self):
        strips=[strip(pid,box(*bounds)) for pid,bounds in
                [("web",(-5,-50,5,50)),("lower",(-30,-60,30,-50)),
                 ("upper",(-30,50,30,60)),("cover",(-20,60,20,65))]]
        matches=match_section(plate_layout_facts(strips, {}, {}, [0,1], [0,0]), "H")
        self.assertEqual(matches[0][1],{"web":"腹板","lower":"下翼缘","upper":"上翼缘"})
