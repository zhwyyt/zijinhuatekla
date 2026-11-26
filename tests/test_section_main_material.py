import unittest

import numpy as np
from shapely.geometry import Polygon, box, mapping

from zijinhua_tekla.classifiers.body_membership import exposed_members, flat_spine_roles, longitudinal_body

from zijinhua_tekla.classifiers.section_main_material import follow_shared_wall_cells, match_section, strip, trace_body_sections
from tools.run_section_main_material import local_occupancy, local_side_attachment, settle_nonmembers


class MainSectionTests(unittest.TestCase):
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
        part=dict(finalFaces=[dict(loops=[dict(vertices=[[x,y,z] for x in (45,55)
                     for y in (0,15) for z in (0,15)])])])
        frames=[dict(stationMm=x,roles={"wall":"主体板"},participating=["wall"] if x!=50 else ["wall","p"])
                for x in (40,50,60)]
        scan=dict(origin=[0,0,0],direction=[1,0,0],basis=[[0,0],[1,0],[0,1]],
                  frames=[dict(issues={}) for _ in frames])
        check=lambda:local_occupancy("p",part,{"wall","new"},frames,scan,{},False)
        self.assertTrue(check())
        frames[-1]["roles"]={"new":"主体板"}
        self.assertIsNone(check())

    def test_side_plate_can_extend_beyond_host_but_an_aligned_successor_is_not_excluded(self):
        axis=[1.,0,0]
        scan=dict(direction=axis,basis=[[0,0],[1,0],[0,1]],origin=[0,0,0],
                  frames=[dict(sections={"host":mapping(box(0,0,10,10))},issues={}) for _ in range(2)])
        def member(lo,hi,y):
            return dict(finalFaces=[dict(loops=[dict(vertices=[[x,u,z] for x in (lo,hi)
                        for u in (y,y+10) for z in (0,10)])])],
                        native=dict(kind="STRAIGHT_BEAM_PATH_AND_PROFILE",pathStart=[lo,0,0],pathEnd=[hi,0,0]))
        parts={"host":member(0,1000,0),"plate":member(970,1010,10)}
        links={frozenset(parts):[1]}
        frames=[dict(stationMm=x,roles={"host":"整体型材段"}) for x in (975,985)]
        def attachment():
            return local_side_attachment("plate",{"host"},parts,links,scan,frames)
        self.assertTrue(attachment())
        parts["plate"]=member(970,1010,0)
        self.assertIsNone(attachment())
        parts["plate"]=member(1000,1040,10)
        self.assertIsNone(attachment())

    def test_shared_wall_preserves_closed_host_and_true_terminal_transition(self):
        plates = dict(left=(-100,-100,-90,100),shared=(90,-100,100,100),
                      top=(-90,90,90,100),bottom=(-90,-100,90,-90),
                      side=(300,-100,310,100),upper=(100,90,300,100),lower=(100,-100,300,-90))
        strips = {p:strip(p,box(*bounds)) for p,bounds in plates.items()}
        host = {"left","shared","top","bottom"}
        side = {"shared","side","upper","lower"}
        def match(ids):
            return match_section([strips[p] for p in ids],"BOX",{},None,[0,1])[0]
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
        members = longitudinal_body(dict(direction=[0,0,1],frames=frames), group,
                                    {p:[[0,1,0]] for p in ids}, {})
        self.assertEqual(members,[set(row) for row in phases])
        self.assertEqual(flat_spine_roles(phases[0],{})["high"],"主体纵向条板")
        self.assertFalse(flat_spine_roles({"a":main,"b":high},{}))

    def test_closed_shell_excludes_internal_divider_before_naming(self):
        plates = dict(left=box(-100,-100,-90,100),right=box(90,-100,100,100),
                      top=box(-90,90,90,100),bottom=box(-90,-100,90,-90),
                      divider=box(-5,-90,5,90))
        self.assertEqual(exposed_members(plates,{}),set(plates)-{"divider"})

    def test_membership_needs_body_coverage_at_every_observation(self):
        group={k:"箱体外壁" for k in "abcd"}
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
        results=match_section(strips,"BOX",{},[10,0],np.array([0,1]))
        self.assertEqual(set(results[0][1]),{"left","right","top","bottom"})

    def test_gap_keeps_distance_and_requires_evidence(self):
        strips=[strip(pid,box(*bounds)) for pid,bounds in
                [("left",(-100,-100,-90,100)),("bottom",(-90,-100,90,-90)),
                 ("right",(90.469,-100,100.469,100)),("top",(-90,90,90,100))]]
        self.assertFalse(match_section(strips,"BOX",{},[0,0],np.array([0,1])))
        links={frozenset(("right",pid)):[n] for n,pid in enumerate(("bottom","top"),1)}
        matches=match_section(strips,"BOX",links,[0,0],np.array([0,1]))
        self.assertEqual(len(matches),1)
        self.assertAlmostEqual(max(j["gapMm"] for j in matches[0][2]),.469)

    def test_h_triple_and_stacked_secondary(self):
        strips=[strip(pid,box(*bounds)) for pid,bounds in
                [("web",(-5,-50,5,50)),("lower",(-30,-60,30,-50)),
                 ("upper",(-30,50,30,60)),("cover",(-20,60,20,65))]]
        matches=match_section(strips,"H",{},[0,0],np.array([0,1]))
        self.assertEqual(matches[0][1],{"web":"腹板","lower":"下翼缘","upper":"上翼缘"})
