import json
from pathlib import Path
import unittest

import numpy as np
from shapely.geometry import box, mapping

from zijinhua_tekla.classifiers.plate_joint_roles import (
    backing_seam, diaphragm_joint_backing, internal_splice, lifting_match, open_root_backing, plate_data, terminal_plate,
    transverse_h_rib, solid_points, welded_edge_backing,
)
from zijinhua_tekla.classifiers.section_plate_roles import (
    section_findings, sustained,
)
from zijinhua_tekla.classifiers.splice_plates import bolt_stack, splice_joints


def slab(x0,x1,y0,y1,z0,z1):
    corners = np.array([[x0,y0,z0],[x1,y0,z0],[x1,y1,z0],[x0,y1,z0],
                        [x0,y0,z1],[x1,y0,z1],[x1,y1,z1],[x0,y1,z1]])
    faces = []
    for fid,indices,n in (("bottom",[0,1,2,3],[0,0,-1]),("top",[4,5,6,7],[0,0,1]),
                          ("left",[0,3,7,4],[-1,0,0]),("right",[1,2,6,5],[1,0,0]),
                          ("front",[0,1,5,4],[0,-1,0]),("back",[2,3,7,6],[0,1,0])):
        faces.append(dict(id=fid,normal=n,loops=[dict(vertices=corners[indices].tolist())]))
    return dict(finalFaces=faces,largestFace="top",family="直板")


class StagedPartRoleTests(unittest.TestCase):
    def test_one_sided_backing_tracks_open_root_and_opposing_member(self):
        backing = plate_data(slab(-100,100,-15,15,-6,0))
        local = slab(-85,85,-100,0,0,10)
        # Square land to z=2, then the groove opens away from the strip.
        for face in local["finalFaces"]:
            for p in face["loops"][0]["vertices"]:
                if p[1:] == [0,10]:
                    if face["id"] == "top":
                        p[1] = -8
                    elif face["id"] == "back":
                        p[2] = 2
        local["finalFaces"].append(dict(id="bevel",normal=[0,.707,.707],loops=[
            dict(vertices=[[-85,0,2],[85,0,2],[85,-8,10],[-85,-8,10]])]))
        contacts = [("a","top","bottom",{})]
        welds = {frozenset(("a","b")): [17]}
        def recognize(other, relations=welds):
            geo = {"a":local,"b":other}
            bounds = {i:(solid_points(p).min(0),solid_points(p).max(0)) for i,p in geo.items()}
            return open_root_backing("strip", backing,contacts,geo,bounds,relations)
        proof = recognize(slab(-110,110,5,90,0,20))
        self.assertEqual(proof["hosts"],["a","b"])
        self.assertAlmostEqual(proof["rootGapMm"],5)
        self.assertAlmostEqual(proof["rootLengthMm"],170)
        self.assertEqual(proof["weldIds"],[17])
        self.assertIsNone(recognize(slab(-110,110,5,90,0,20),{}))
        self.assertIsNone(recognize(slab(30,110,5,90,0,20)))
        self.assertIsNone(recognize(slab(-110,110,5,90,8,20)))
        local["finalFaces"].pop()
        self.assertIsNone(recognize(slab(-110,110,5,90,0,20)))

    def test_skew_stiffener_has_a_welded_long_edge_on_a_finite_web(self):
        hosts = {"w":dict(slab(-200,200,-5,5,0,100), largestFace="back"),
                 "f":slab(-200,200,-100,100,-10,0)}
        body = {"w":"腹板","f":"下翼缘"}
        roots = [dict(host="w",relations=[dict(kind="模型焊缝",id=17)]),
                 dict(host="f",relations=[])]
        flange = [("f","bottom","top",{})]
        p = dict(slab(0,10,0,90,0,60), largestFace="right")
        c = np.sqrt(.5)
        rotation = np.array([[c,-c,0],[c,c,0],[0,0,1]])
        for face in p["finalFaces"]:
            face["normal"] = rotation @ face["normal"]
            loop = face["loops"][0]
            loop["vertices"] = (np.asarray(loop["vertices"]) @ rotation.T + [0,5,0]).tolist()
        def evaluate():
            return transverse_h_rib(p,plate_data(p),np.array([1,0,0]),roots,flange,body,hosts)
        result = evaluate()
        self.assertAlmostEqual(result["angleToAxisDeg"],45)
        self.assertAlmostEqual(result["supports"]["w"]["supportedLengthMm"],60)
        # The weld still references the web, but the edge is now above an opening.
        for face in hosts["w"]["finalFaces"]:
            if face["id"] in ("back","front"):
                y = face["loops"][0]["vertices"][0][1]
                face["loops"].append(dict(vertices=[[x,y,z] for x,z in
                                          ((-20,1),(20,1),(20,59),(-20,59))]))
        self.assertFalse(evaluate())

    def test_transverse_rib_uses_two_local_supports_with_gap_or_overlap(self):
        axis = np.array([1.,0,0])
        hosts = {"w": dict(slab(-200,200,-5,5,0,100), largestFace="back"),
                 "f": slab(-200,200,-100,100,-10,0)}
        body = {"w":"腹板", "f":"下翼缘"}
        welded = [dict(kind="模型焊缝", id=1)]
        roots = [dict(host="w",relations=welded), dict(host="f",relations=[])]
        flange = [("f","bottom","top",{})]
        for start, stop in [(6,95),(4,102)]:
            p = dict(slab(0,10,start,stop,0,60), largestFace="right")
            result = transverse_h_rib(p,plate_data(p),axis,roots,flange,body,hosts)
            self.assertEqual(result["supports"]["w"]["weldIds"], [1])
            self.assertEqual(result["supports"]["f"]["kind"], "板边与板面贴合")
            self.assertFalse(transverse_h_rib(p,plate_data(p),axis,roots[1:],flange,body,hosts))
        remote = dict(slab(0,10,65,95,0,60), largestFace="right")
        self.assertFalse(transverse_h_rib(remote,plate_data(remote),axis,roots,flange,body,hosts))

    def test_two_bolt_zones_both_clamps_and_separate_ears(self):
        groups = {1:({"a","left","right"},np.array([0,0,1]),np.array([[0,3,0]])),
                  2:({"b","left","right"},np.array([0,0,-1]),np.array([[0,-3,0]]))}
        parts = {p:plate_data(slab(-2,2,lo,hi,z0,z1))["points"] for p,lo,hi,z0,z1 in
                 [("a",1,5,-1,1),("b",-5,-1,-1,1),("left",-5,5,-2,-1),("right",-5,5,1,2)]}
        axes = {"a":np.array([0,1,0])}
        joint, = splice_joints(groups,parts,axes,set())
        self.assertEqual(joint["ears"],["a","b"])
        self.assertEqual(joint["covers"],["left","right"])
        self.assertFalse(splice_joints(groups,parts,axes,{"b"}))
        self.assertFalse(splice_joints({1:groups[1]},parts,axes,set()))
        parts["right"] += [50,0,0]
        self.assertFalse(splice_joints(groups,parts,axes,set()))
        self.assertIsNone(bolt_stack({"properties":{"Bolt":{"value":False}}}))

    def test_end_plate_requires_host_to_terminate(self):
        p = plate_data(slab(-11,11,-12,12,0,2))
        hosts = {str(i):np.array([[i,0,-100],[i,0,0]]) for i in range(3)}
        contacts = [(h,"bottom","tip",{}) for h in hosts]
        self.assertEqual(terminal_plate(p,hosts,contacts,"H",[0,0,1]),sorted(hosts))
        hosts["2"][1,2] = 30
        self.assertFalse(terminal_plate(p,hosts,contacts,"H",[0,0,1]))

    def test_backing_requires_host_weld_and_root_on_the_backed_side(self):
        backing = plate_data(slab(-100,100,-10,10,-2,0))
        hosts = {"a":slab(-110,110,-100,0,0,10),"b":slab(-110,110,0,100,0,10)}
        contacts = [(h,"top","bottom",{}) for h in hosts]
        welded = {frozenset(hosts):[12]}
        self.assertFalse(backing_seam(backing,contacts,hosts,welded))
        self.assertIsNotNone(internal_splice(backing,contacts,hosts,{"a":[1],"b":[2]}))
        hosts["a"]["finalFaces"].append(dict(id="bevel",normal=[0,.707,.707],loops=[
            dict(vertices=[[-110,0,0],[110,0,0],[110,-10,10],[-110,-10,10]])]))
        self.assertFalse(backing_seam(backing,contacts,hosts,{}))
        self.assertEqual(backing_seam(backing,contacts,hosts,welded)["weldIds"],[12])

    def test_one_sided_welded_backing_does_not_require_a_bevel_or_second_host(self):
        backing = plate_data(slab(-100,100,-10,10,-2,0))
        host = slab(-110,110,0,100,0,10)
        contacts = [("host","top","bottom",{})]
        welds = {frozenset(("strip","host")): [31]}
        proof = welded_edge_backing("strip",backing,contacts,{"host":host},welds)
        self.assertEqual(proof["hosts"],["host"])
        self.assertEqual(proof["weldIds"],[31])
        self.assertGreaterEqual(proof["rootLengthMm"],200)
        self.assertIsNone(welded_edge_backing("strip",backing,contacts,{"host":host},{}))

    def test_welded_strip_on_host_interior_is_not_root_backing(self):
        backing = plate_data(slab(-100,100,20,40,-2,0))
        host = slab(-110,110,0,100,0,10)
        contacts = [("host","top","bottom",{})]
        welds = {frozenset(("strip","host")): [31]}
        self.assertIsNone(welded_edge_backing("strip",backing,contacts,{"host":host},welds))

    def test_keyhole_lug_needs_two_fixed_feet_and_clear_opening(self):
        template = json.loads((Path(__file__).resolve().parents[1]/"cases/t3-lifting-lug.json").read_bytes())
        ring = np.array(template["outerRingMm"])
        outline = np.column_stack((ring[:,0], np.full(len(ring),5.),ring[:,1]))
        plate = dict(normal=np.array([0.,1.,0.]), points=np.vstack([outline,outline-[0,10,0]]),
                     thickness=10.,outline=outline,faces={f:dict(normal=[0,0,-1]) for f in ("a","b")})
        row = dict(roots=[dict(host="wall",relations=[dict(kind="模型焊缝")])])
        contacts = [("wall",f,"top",dict(point=[x,0,0])) for f,x in (("a",20),("b",70))]
        self.assertIsNotNone(lifting_match(plate,row,contacts,template,[]))
        self.assertIsNone(lifting_match(plate,row,contacts[:1],template,[]))
        self.assertIsNone(lifting_match(plate,row,contacts,template,[(np.array([40,-2,30]),np.array([50,2,50]))]))
        self.assertIsNone(lifting_match(plate,dict(roots=[]),contacts,template,[]))

    def test_partition_rib_and_diaphragm_in_same_box(self):
        walls = dict(left=box(-11,-10,-10,10),right=box(10,-10,11,10),
                     top=box(-11,10,11,11),bottom=box(-11,-11,11,-10))
        parts = {"divider":plate_data(slab(-.5,.5,-10,10,-60,60)),
                 "rib":plate_data(slab(7,10,-.5,.5,-60,60)),
                 "horizontal":plate_data(slab(-10,-.5,-10,10,-.5,.5))}
        parts["divider"]["normal"]=np.array([1,0,0])
        parts["rib"]["normal"]=np.array([0,1,0])
        frames,roles = [],[]
        for s in [-50,0,50]:
            cuts = {**walls,"divider":box(-.5,-10,.5,10),"rib":box(7,-.5,10,.5)}
            if s==0:
                cuts["horizontal"] = box(-10,-10,-.5,10)
            frames.append(dict(stationMm=s,sections={p:mapping(poly) for p,poly in cuts.items()}))
            roles.append(dict(scan=0,stationMm=s,roles={p:"箱体外壁" for p in walls}))
        scan = dict(direction=[0,0,1],basis=[[1,0],[0,1],[0,0]],origin=[0,0,0],frames=frames)
        ledger = dict(system="BOX",frames=roles)
        sections = dict(primary=scan,local=[])
        result = section_findings(ledger,sections,parts)
        self.assertTrue(sustained(result["divider"]["纵向分腔板"]))
        self.assertTrue(sustained(result["rib"]["纵向加劲"]))
        self.assertEqual(result["horizontal"]["横向内隔板"][0]["stationMm"],0)

        isolated = dict(system="BOX",frames=[dict(scan=0,stationMm=s,roles={p:"箱体外壁" for p in walls})
                                               for s in (-50,0,50)])
        inset_frames = [dict(stationMm=s,sections={**{p:mapping(poly) for p,poly in walls.items()},
                                                   **({"horizontal":mapping(box(-9.5,-9.5,9.5,9.5))} if s==0 else {})})
                             for s in (-50,0,50)]
        inset_scan = dict(direction=[0,0,1],basis=[[1,0],[0,1],[0,0]],origin=[0,0,0],frames=inset_frames)
        inset_parts = {"horizontal":plate_data(slab(-9.5,9.5,-9.5,9.5,-.5,.5))}
        findings = section_findings(isolated,dict(primary=inset_scan,local=[]),inset_parts)
        self.assertNotIn("横向内隔板",findings.get("horizontal",{}))
        findings = section_findings(isolated,dict(primary=inset_scan,local=[]),inset_parts,
                                    weld_hosts={"horizontal":{"top"}})
        self.assertEqual(["top"],findings["horizontal"]["横向内隔板"][0]["weldedWallIds"])

    def test_backing_of_diaphragm_joint(self):
        plate = plate_data(slab(-50,50,39,51,0,2))
        plates = {"panel":plate_data(slab(-50,50,-50,50,-5,0))}
        hosts = {"wall":slab(-75,75,52,55,-80,80)}
        evidence = [("panel","bottom","top",{})]
        panels = {"panel":{"hosts":["wall"]}}
        def classify(welds):
            return diaphragm_joint_backing("strip",plate,evidence,panels,plates,hosts,welds)
        self.assertEqual("wall",classify({frozenset(("wall","strip")):[19]})["seamWall"])
        self.assertIsNone(classify({}))
        plate = plate_data(slab(-50,50,-6,6,0,2))
        self.assertIsNone(classify({frozenset(("wall","strip")):[19]}))

    def test_longitudinal_tee_requires_wall_stem_and_cap_over_observed_intervals(self):
        walls = dict(left=box(-100,-100,-90,100),right=box(90,-100,100,100),
                     top=box(-90,90,90,100),bottom=box(-90,-100,90,-90))
        cuts = dict(stem=box(-89,-2,-50,2),cap=box(-49.7,-15,-45.7,15))
        parts = {}
        for pid, cut in cuts.items():
            x,y,X,Y = cut.bounds
            plate = slab(x,X,y,Y,-50,50)
            plate["largestFace"] = "front" if pid=="stem" else "left"
            parts[pid] = plate_data(plate)
        frames,roles = [],[]
        for s in (-50,-30,0,10,45):
            frames.append(dict(stationMm=s,sections={k:mapping(v) for k,v in (walls|cuts).items()}))
            roles.append(dict(scan=0,stationMm=s,roles={k:"箱体外壁" for k in walls} if s else {}))
        scan = dict(direction=[0,0,1],basis=[[1,0],[0,1],[0,0]],origin=[0,0,0],frames=frames)
        def findings():
            return section_findings(dict(system="BOX",frames=roles),dict(primary=scan,local=[]),parts)
        result = findings()
        for pid in parts:
            self.assertEqual(result[pid]["teeRib"]["coverageMm"],55)
            self.assertEqual(result[pid]["teeRib"]["wall"],"left")
        for f in frames:
            f["sections"]["cap"] = mapping(box(-40,-15,-36,15))
        self.assertNotIn("teeRib",findings()["cap"])
