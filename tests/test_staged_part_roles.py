import json
from pathlib import Path
import unittest

import numpy as np
from shapely.geometry import Point, box, mapping

from zijinhua_tekla.t3.judge.plate_joint_roles import (
    lifting_lug, plate_data,
    transverse_h_rib, solid_points,
)
from zijinhua_tekla.t3.judge.section_plate_roles import (
    compound_ribs, section_findings, sustained,
)
from zijinhua_tekla.geometry_facts.sections import cavity_facts
from zijinhua_tekla.geometry_facts.internal_plate_sections import internal_plate_section_facts
from zijinhua_tekla.geometry_facts.bolt_interfaces import bolt_stack_measurements
from zijinhua_tekla.geometry_facts.installed_eye import installed_eye_contours
from zijinhua_tekla.geometry_facts.splice_layout import splice_layout
from zijinhua_tekla.t3.judge.splice_plates import bolt_stack, splice_candidates, splice_joints


from zijinhua_tekla.geometry_facts.joint_lands import adjacent_cut_root, coplanar_land_pairs, opposing_cut_root
from zijinhua_tekla.interpretation.joint_lands import backed_joint, diaphragm_joint_backing, lap_joint


def supply_plate_facts(part):
    from zijinhua_tekla.geometry_facts.face_measurements import face_area_facts

    part["faceAreaFacts"] = face_area_facts(part["finalFaces"])
    # Supply the designated outward normal and thickness for these fixture slabs.
    face = next(f for f in part["finalFaces"] if f["id"]==part["largestFace"])
    n = np.asarray(face["normal"])
    points = np.concatenate([f["loops"][0]["vertices"] for f in part["finalFaces"]])
    part["localGeometry"] = dict(regions=[dict(regionId="panel",finalFaceIds=[f["id"] for f in part["finalFaces"]],
                                              plateNormal=n.tolist(),broadFaceIds=[face["id"]],
                                              thicknessMm=float(np.ptp(points@n)))])
    from zijinhua_tekla.geometry_facts.instance_geometry_facts import opposing_edge_faces
    panel = part["localGeometry"]["regions"][0]
    from zijinhua_tekla.geometry_facts.material_boundary import material_support, panel_boundaries
    faces = {f["id"]: f for f in part["finalFaces"]}
    part["localGeometry"].update(material_support(points),
        facePlanes={fid:dict(normal=f["normal"], point=f["loops"][0]["vertices"][0]) for fid,f in faces.items()})
    panel["broadSurfaces"] = panel_boundaries(panel,faces)
    panel["opposedEdgeFaceIds"] = opposing_edge_faces(panel,part["finalFaces"])
    return part


def slab(x0,x1,y0,y1,z0,z1):
    corners = np.array([[x0,y0,z0],[x1,y0,z0],[x1,y1,z0],[x0,y1,z0],
                        [x0,y0,z1],[x1,y0,z1],[x1,y1,z1],[x0,y1,z1]])
    faces = []
    for fid,indices,n in (("bottom",[0,1,2,3],[0,0,-1]),("top",[4,5,6,7],[0,0,1]),
                          ("left",[0,3,7,4],[-1,0,0]),("right",[1,2,6,5],[1,0,0]),
                          ("front",[0,1,5,4],[0,-1,0]),("back",[2,3,7,6],[0,1,0])):
        faces.append(dict(id=fid,normal=n,loops=[dict(vertices=corners[indices].tolist())]))
    return supply_plate_facts(dict(finalFaces=faces,largestFace="top",family="直板"))


class StagedPartRoleTests(unittest.TestCase):
    def test_compound_rib_consumes_measured_span_and_face_overlap(self):
        plates = {
            "root": dict(normal=np.array([1., 0., 0.]), thickness=10.,
                         points=np.array([[0., 0., 0.], [0., 0., 100.]]),
                         faces={"root-face": dict(normal=[1., 0., 0.])}),
            "member": dict(normal=np.array([0., 1., 0.]), thickness=10.,
                           points=np.array([[0., 0., 0.], [0., 0., 100.]]),
                           faces={"member-face": dict(normal=[0., 1., 0.])}),
        }
        attachment = dict(parts={"root": dict(spatialState="主体包络内"),
                                "member": dict(spatialState="主体包络内")},
                          betweenAttachments=[dict(parts=["root", "member"], contacts=[
                              dict(faces=["root-face", "member-face"], areaMm2=800.)])])
        findings = {"root": {"纵向加劲": [
            dict(scan=0, frame=1, hosts=["wall"]), dict(scan=0, frame=2, hosts=["wall"])]}}

        result = compound_ribs(findings, plates, attachment, np.array([0., 0., 1.]))

        self.assertEqual(result["member"]["supportedRib"], "root")
        self.assertEqual(result["member"]["overlapAreaMm2"], 800.)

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
        local["geometryFeatures"] = dict(thicknessCuts=dict(faces=[dict(faceId="bevel")]))
        local["finalFaces"].append(dict(id="bevel",normal=[0,.707,.707],loops=[
            dict(vertices=[[-85,0,2],[85,0,2],[85,-8,10],[-85,-8,10]])]))
        contacts = [("a","top","bottom",{"areaMm2":2550})]
        welds = {frozenset(("a","b")): [17]}
        def recognize(other, relations=welds):
            geo = {"a":local,"b":other}
            bounds = {i:(solid_points(p).min(0),solid_points(p).max(0)) for i,p in geo.items()}
            bounds["strip"] = backing["points"].min(0), backing["points"].max(0)
            hit = opposing_cut_root("strip", backing, contacts, geo, bounds)
            return backed_joint("strip", {"opposingCutRoot":hit}, relations)
        proof = recognize(slab(-110,110,5,90,0,20))
        self.assertEqual(proof["hosts"],["a","b"])
        contacts[0][3]["areaMm2"] = 0
        self.assertIsNone(recognize(slab(-110,110,5,90,0,20)))
        contacts[0][3]["areaMm2"] = 2550
        self.assertAlmostEqual(proof["rootGapMm"],5)
        self.assertAlmostEqual(proof["rootLengthMm"],170)
        self.assertEqual(proof["weldIds"],[17])
        self.assertEqual(recognize(slab(-110,110,5,90,0,20),{})["weldIds"],[])
        partial = recognize(slab(30,110,5,90,0,20))
        self.assertAlmostEqual(partial["rootLengthMm"],55,delta=.2)
        self.assertIsNone(recognize(slab(100,110,5,90,0,20)))
        self.assertIsNone(recognize(slab(-110,110,5,90,8,20)))
        local["finalFaces"].pop()
        self.assertIsNone(recognize(slab(-110,110,5,90,0,20)))

    def evaluate_rib(self, p, hosts, *, missing_web=False, welds=(), external=None):
        from zijinhua_tekla.geometry_facts.part_relations import build_relations
        from zijinhua_tekla.t3.attachments import evidence

        p["id"] = "r"
        parts = dict(hosts, r=p)
        for part in parts.values():
            supply_plate_facts(part)
        p["localGeometry"]["regions"][0].update(
            broadFaceIds=["left","right"],
            candidates=[dict(source="轮廓直边",axis=[0,0,1],spanMm=60)])
        from zijinhua_tekla.geometry_facts.panel_support import panel_supports
        from zijinhua_tekla.geometry_facts.material_boundary import panel_boundaries
        region = p["localGeometry"]["regions"][0]
        region["broadSurfaces"] = panel_boundaries(region, {f["id"]:f for f in p["finalFaces"]})
        graph = build_relations(parts, {"r"}, welds)
        roots = evidence(parts,set(hosts),graph["relations"],{},dict.fromkeys(parts,"beam"))[1]["r"]
        if missing_web:
            roots = [r for r in roots if r["host"] != "w"]
        supports = panel_supports(p, [1.,0,0], roots, hosts)
        if external is not None:
            from zijinhua_tekla.t3.judge.joint_roles import joint_candidates

            p["boltGroups"] = []
            return joint_candidates("r",plate_data(p),p,dict(roots=roots,externalRelations=[external], panelSupports=supports),
                {"w":"腹板","f":"下翼缘"},
                {"primary":{"direction":[1.,0,0]}},{},"H",hosts,{},None,{},{},[])
        return transverse_h_rib(supports, {"w":"腹板","f":"下翼缘"})

    def test_skew_stiffener_has_a_long_edge_on_a_finite_web(self):
        hosts = {"w": dict(slab(-200,200,-5,5,0,100), largestFace="back"),
                 "f":slab(-200,200,-100,100,-10,0)}
        p = dict(slab(0,10,0,90,0,60), largestFace="right")
        c = np.sqrt(.5)
        rotation = np.array([[c,-c,0],[c,c,0],[0,0,1]])
        for face in p["finalFaces"]:
            face["normal"] = rotation @ face["normal"]
            loop = face["loops"][0]
            loop["vertices"] = (np.asarray(loop["vertices"]) @ rotation.T + [0,5,0]).tolist()
        result = self.evaluate_rib(p,hosts)
        self.assertAlmostEqual(result["angleToAxisDeg"],45)
        self.assertAlmostEqual(result["supports"]["w"]["supportedLengthMm"],60)
        for face in hosts["w"]["finalFaces"]:
            if face["id"] in ("back","front"):
                y = face["loops"][0]["vertices"][0][1]
                face["loops"].append(dict(vertices=[[x,y,z] for x,z in
                                          ((-20,1),(20,1),(20,59),(-20,59))]))
        self.assertFalse(self.evaluate_rib(p,hosts))

    def test_transverse_rib_uses_two_local_supports_with_gap_or_overlap(self):
        hosts = {"w": dict(slab(-200,200,-5,5,0,100), largestFace="back"),
                 "f": slab(-200,200,-100,100,-10,0)}
        for start, stop in [(6,95),(4,102)]:
            p = dict(slab(0,10,start,stop,0,60), largestFace="right")
            result = self.evaluate_rib(p,hosts)
            self.assertEqual(result["supports"]["f"]["kind"], "板边与板面贴合")
            self.assertIn("regionIds",result["supports"]["w"])
            self.assertFalse(self.evaluate_rib(p,hosts,missing_web=True))
            wrong = dict(identity=dict(id=1),mainObject=dict(value=dict(id="r")),
                         secondaryObject=dict(value=dict(id="wrong")))
            self.assertEqual(self.evaluate_rib(p,hosts,welds=[wrong]),result)
        remote = dict(slab(0,10,65,95,0,60), largestFace="right")
        self.assertFalse(self.evaluate_rib(remote,hosts))

    def test_external_bolt_on_a_stiffener_retains_both_roles(self):
        p = dict(slab(0,10,6,95,0,60),largestFace="right")
        hosts = {"w":dict(slab(-200,200,-5,5,0,100),largestFace="back"),
                 "f":slab(-200,200,-100,100,-10,0)}
        other = dict(other="out",contacts=[],boltWitnesses=[])
        self.assertEqual(self.evaluate_rib(p,hosts,external=other)[0],"加劲板")
        other["boltWitnesses"] = [dict(id=19,points=[[0,30,30]])]
        role, proof = self.evaluate_rib(p,hosts,external=other)
        self.assertEqual(role,"连接板")
        self.assertEqual(proof["boltGroupsByCounterpart"],{"out":[19]})
        self.assertIn("w",proof["局部加劲"]["supports"])

    def test_plate_bolted_to_the_body_and_past_its_end_is_a_site_connection_plate(self):
        # T2-5GL-6 (2026-12-10 benchmark): beam-column plates shipped loose, 15-25 mm past the beam end.
        from zijinhua_tekla.geometry_facts.material_boundary import axial_overhang
        from zijinhua_tekla.t3.judge.joint_roles import site_connection_plate
        body = np.array([[0,0,0],[1000,0,0],[0,100,0],[1000,100,0]], float)
        plate = np.array([[975,0,0],[1025,0,0],[975,50,0],[1025,50,0]], float)
        over = axial_overhang(plate, body, [1,0,0])
        self.assertEqual((over["overhangMm"], over["endSide"]), (25., "END"))
        bolts = {"g": dict(state="MEASURED", members=["p","web"])}
        proof = site_connection_plate("p", {"web"}, bolts, over)
        self.assertEqual((proof["hosts"], proof["boltGroups"]), (["web"], ["g"]))
        self.assertIsNone(site_connection_plate("p", {"flange"}, bolts, over))       # not bolted to the body
        inside = axial_overhang(plate - [100,0,0], body, [1,0,0])
        self.assertLess(inside["overhangMm"], 0)
        self.assertIsNone(site_connection_plate("p", {"web"}, bolts, inside))       # stays within the body

    def test_two_bolt_zones_both_clamps_and_separate_ears(self):
        groups = {1:({"a","left","right"},np.array([0,0,1]),np.array([[0,3,0]])),
                  2:({"b","left","right"},np.array([0,0,-1]),np.array([[0,-3,0]]))}
        parts = {p:plate_data(slab(-2,2,lo,hi,z0,z1))["points"] for p,lo,hi,z0,z1 in
                 [("a",1,5,-1,1),("b",-5,-1,-1,1),("left",-5,5,-2,-1),("right",-5,5,1,2)]}
        axes = {"a":np.array([0,1,0])}
        def splices(groups, main_ids, open_stacks=None):
            candidates = splice_candidates(groups,parts.keys(),axes.keys(),main_ids,open_stacks)
            layouts = [splice_layout(c["covers"],c["ends"],parts,axes[c["axisPart"]]) for c in candidates]
            return splice_joints(candidates,layouts)
        joint, = splices(groups,set())
        self.assertEqual(joint["ears"],["a","b"])
        self.assertEqual(joint["covers"],["left","right"])
        # A clamped main-material web is still an ear; a main-material cover is not a splice cover.
        self.assertEqual(len(splices(groups,{"b"})), 1)
        self.assertFalse(splices(groups,{"left"}))
        self.assertFalse(splices({1:groups[1]},set()))
        # Shipped with one member (2026-12-09 benchmark, column splices): the far zone bolts only the
        # two covers because the other member is not in the batch.
        open_end = {2:(frozenset({"left","right"}),groups[2][1],groups[2][2])}
        joint, = splices({1:groups[1]},set(),open_end)
        self.assertEqual((joint["ears"],joint["covers"]),(["a"],["left","right"]))
        self.assertFalse(splices({1:groups[1]},set(),{2:(frozenset({"left","x"}),groups[2][1],groups[2][2])}))
        # A sub-millimetre modelled gap between an ear and the covers is still flush (coplanar 1 mm).
        parts["b"] = parts["b"] + [0,0,.12]
        self.assertEqual(len(splices(groups,set())), 1)
        parts["b"] = parts["b"] - [0,0,.12]
        parts["right"] += [50,0,0]
        self.assertFalse(splices(groups,set()))
        facts = bolt_stack_measurements([dict(identity=dict(id=3),properties={"Bolt":{"value":False}})])
        self.assertIsNone(bolt_stack(facts["3"]))

    def test_end_plate_requires_host_to_terminate(self):
        from zijinhua_tekla.geometry_facts.material_boundary import end_position
        from zijinhua_tekla.interpretation.terminal_plate import terminal_hosts
        p = slab(-11,11,-12,12,0,2)
        hosts = {str(i):np.array([[i,0,-100],[i,0,0]]) for i in range(3)}
        contacts = [(h,"bottom","tip",{}) for h in hosts]
        self.assertEqual(terminal_hosts(end_position(p, hosts, [0,0,1]), contacts, "H"),sorted(hosts))
        hosts["2"][1,2] = 30
        self.assertFalse(terminal_hosts(end_position(p, hosts, [0,0,1]), contacts, "H"))

    def test_backing_uses_cut_root_on_the_backed_side(self):
        backing = plate_data(slab(-100,100,-10,10,-2,0))
        hosts = {"a":slab(-110,110,-100,0,0,10),"b":slab(-110,110,0,100,0,10)}
        contacts = [(h,"top","bottom",{"areaMm2":2000}) for h in hosts]
        welded = {frozenset(hosts):[12]}
        def observed(welds):
            hit = adjacent_cut_root(backing, contacts, hosts)
            return backed_joint("strip", {"adjacentCutRoot":hit}, welds)
        self.assertFalse(observed(welded))
        self.assertIsNotNone(lap_joint({"coplanarLandPairs":coplanar_land_pairs(backing,contacts,hosts)}, {"a":[1],"b":[2]}))
        hosts["a"]["geometryFeatures"] = dict(thicknessCuts=dict(faces=[dict(faceId="bevel")]))
        hosts["a"]["finalFaces"].append(dict(id="bevel",normal=[0,.707,.707],loops=[
            dict(vertices=[[-110,0,0],[110,0,0],[110,-10,10],[-110,-10,10]])]))
        self.assertEqual(observed({})["weldIds"],[])
        self.assertEqual(observed(welded)["weldIds"],[12])

    def test_single_host_edge_has_no_localized_opposing_root(self):
        backing = plate_data(slab(-100,100,-10,10,-2,0))
        host = slab(-110,110,0,100,0,10)
        contacts = [("host","top","bottom",{})]
        bounds = {"host":(solid_points(host).min(0),solid_points(host).max(0))}
        bounds["strip"] = backing["points"].min(0), backing["points"].max(0)
        hit = opposing_cut_root("strip", backing, contacts, {"host":host}, bounds)
        for welds in ({},{frozenset(("strip","host")):[31]}):
            self.assertIsNone(backed_joint("strip", {"opposingCutRoot":hit}, welds))

    def test_keyhole_lug_needs_two_fixed_feet_and_clear_opening(self):
        template = json.loads((Path(__file__).resolve().parents[1]/"cases/t3-lifting-lug.json").read_bytes())
        ring = np.array(template["outerRingMm"])
        outline = np.column_stack((ring[:,0], np.full(len(ring),5.),ring[:,1]))
        plate = dict(normal=np.array([0.,1.,0.]), points=np.vstack([outline,outline-[0,10,0]]),
                     thickness=10.,outline=outline,faces={f:dict(normal=[0,0,-1]) for f in ("a","b")})
        contacts = [("wall",f,"top",dict(point=[x,0,0])) for f,x in (("a",20),("b",70))]
        blocker = (np.array([40,-2,30]),np.array([50,2,50]))
        def lug(contacts, neighbours):
            return lifting_lug(installed_eye_contours(plate,contacts,template,neighbours))
        self.assertIsNotNone(lug(contacts,[]))
        self.assertIsNone(lug(contacts[:1],[]))
        self.assertIsNone(lug(contacts,[blocker]))
        # Every measured contour checks the same neighbours, even when they arrive as a generator.
        facts = installed_eye_contours(plate,contacts+contacts[:1],template,(b for b in [blocker]))
        self.assertEqual([c["clearanceObstructed"] for c in facts["contours"]], [True,True])

    def test_partition_rib_and_diaphragm_in_same_box(self):
        walls = dict(left=box(-11,-10,-10,10),right=box(10,-10,11,10),
                     top=box(-11,10,11,11),bottom=box(-11,-11,11,-10))
        cavity = cavity_facts(walls)
        self.assertAlmostEqual(400, cavity.area)
        self.assertTrue(cavity.covers(Point(0, 0)))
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
            roles.append(dict(scan=0,stationMm=s,roles={p:"箱型柱壁" for p in walls}))
        scan = dict(direction=[0,0,1],basis=[[1,0],[0,1],[0,0]],origin=[0,0,0],frames=frames)
        ledger = dict(system="BOX",frames=roles)
        sections = dict(primary=scan,local=[])
        measured = json.loads(json.dumps(internal_plate_section_facts(ledger, sections, parts, {})))
        result = section_findings(measured, parts.keys(), set())
        self.assertTrue(sustained(result["divider"]["纵向分腔板"]))
        self.assertTrue(sustained(result["rib"]["纵向加劲"]))
        self.assertEqual(result["horizontal"]["横向内隔板"][0]["stationMm"],0)
        del measured["horizontal"]["transverseCoverage"]
        measured["horizontal"]["finalFaces"] = slab(-10,-.5,-10,10,-.5,.5)["finalFaces"]
        missing = section_findings(measured, parts.keys(), set())
        self.assertIn("需重建", missing["horizontal"]["sectionIssue"])
        self.assertNotIn("横向内隔板", missing["horizontal"])
        self.assertTrue(sustained(missing["divider"]["纵向分腔板"]))

        isolated = dict(system="BOX",frames=[dict(scan=0,stationMm=s,roles={p:"箱型柱壁" for p in walls})
                                               for s in (-50,0,50)])
        inset_frames = [dict(stationMm=s,sections={**{p:mapping(poly) for p,poly in walls.items()},
                                                   **({"horizontal":mapping(box(-9.5,-9.5,9.5,9.5))} if s==0 else {})})
                             for s in (-50,0,50)]
        inset_scan = dict(direction=[0,0,1],basis=[[1,0],[0,1],[0,0]],origin=[0,0,0],frames=inset_frames)
        inset_parts = {"horizontal":plate_data(slab(-9.5,9.5,-9.5,9.5,-.5,.5))}
        measured = internal_plate_section_facts(isolated, dict(primary=inset_scan,local=[]), inset_parts, {})
        findings = section_findings(measured, inset_parts.keys(), set())
        self.assertNotIn("横向内隔板",findings.get("horizontal",{}))
        findings = section_findings(measured, inset_parts.keys(), set(), weld_hosts={"horizontal":{"top"}})
        self.assertNotIn("横向内隔板",findings.get("horizontal",{}))

    def test_rolled_tube_body_measures_its_hollow_like_welded_walls(self):
        # A rolled square tube is one part per station; its hollow is the cell.
        from zijinhua_tekla.geometry_facts.internal_plate_sections import has_box_cells
        tube = box(-11,-11,11,11).difference(box(-10,-10,10,10))
        h_section = box(-11,10,11,11).union(box(-11,-11,11,-10)).union(box(-.5,-10,.5,10))
        parts = {"panel":plate_data(slab(-10,10,-10,10,-.5,.5))}
        for section, expected in ((tube, 1), (h_section, 0)):
            frames = [dict(stationMm=s,sections={"body":mapping(section),
                                                 **({"panel":mapping(box(-10,-10,10,10))} if s==0 else {})})
                      for s in (-50,0,50)]
            sections = dict(primary=dict(direction=[0,0,1],basis=[[1,0],[0,1],[0,0]],origin=[0,0,0],frames=frames),local=[])
            ledger = dict(system="PROFILE",frames=[dict(scan=0,stationMm=s,roles={"body":"整体型材段"}) for s in (-50,0,50)])
            with self.subTest(expected=expected):
                self.assertEqual(has_box_cells(ledger, sections), bool(expected))
                hits = internal_plate_section_facts(ledger, sections, parts, {"panel":{"body"}})["panel"]["transverseCoverage"]
                self.assertEqual(len(hits), expected)

    def test_electroslag_diaphragm_closed_by_stacked_bars(self):
        # T2-3GKZ-12: the diaphragm stops 25 mm short of two walls of a 260 mm box cell; the bars
        # on its face close both channels. The box is one segment of a composite body.
        walls = dict(left=box(-11,-10,-10,10),right=box(10,-10,11,10),
                     top=box(-11,10,11,11),bottom=box(-11,-11,11,-10))
        parts = {"panel":plate_data(slab(-7,7,-10,10,-.5,.5)),
                 "west":plate_data(slab(-10,-5,-10,10,.5,1.5)),"east":plate_data(slab(5,10,-10,10,.5,1.5))}
        frames = [dict(stationMm=s,sections={**{p:mapping(w) for p,w in walls.items()},
                                             **({"panel":mapping(box(-7,-10,7,10))} if s==0 else {})})
                  for s in (-50,0,50)]
        scan = dict(direction=[0,0,1],basis=[[1,0],[0,1],[0,0]],origin=[0,0,0],frames=frames)
        ledger = dict(system="分段拼板",bodySegments=[dict(sectionType="BOX")],
                      frames=[dict(scan=0,stationMm=s,roles={p:"箱型柱壁" for p in walls}) for s in (-50,0,50)])
        stacked = {"panel":{"west","east"},"west":{"panel"},"east":{"panel"}}
        alone = internal_plate_section_facts(ledger, dict(primary=scan,local=[]), parts, {})
        self.assertEqual(alone["panel"]["transverseCoverage"], [])
        closed = internal_plate_section_facts(ledger, dict(primary=scan,local=[]), parts, {}, stacked)
        self.assertEqual(closed["panel"]["transverseCoverage"][0]["stackedIds"], ["east","west"])
        self.assertAlmostEqual(closed["panel"]["transverseCoverage"][0]["cavityCoverage"], 1)
        # A bar does not borrow the larger diaphragm's area.
        for f in frames:
            f["sections"]["west"] = mapping(box(-10,-10,-5,10))
        closed = internal_plate_section_facts(ledger, dict(primary=scan,local=[]), parts, {}, stacked)
        self.assertEqual(closed["west"]["transverseCoverage"], [])

    def test_end_cap_diaphragm_rests_on_opposed_walls(self):
        # T2-3P-511: a cap set 12 mm into the box end, measured by its own section at the last station.
        walls = dict(left=box(-11,-10,-10,10),right=box(10,-10,11,10),
                     top=box(-11,10,11,11),bottom=box(-11,-11,11,-10))
        def measure(cut, hosts, z=(46,54)):
            parts = {"cap":plate_data(slab(-10,10,-10,10,*z))}
            frames = [dict(stationMm=s,sections={**{p:mapping(w) for p,w in walls.items()},
                                                 **({"cap":mapping(cut)} if s==50 else {})}) for s in (-50,0,50)]
            scan = dict(direction=[0,0,1],basis=[[1,0],[0,1],[0,0]],origin=[0,0,0],frames=frames)
            ledger = dict(system="BOX",frames=[dict(scan=0,stationMm=s,roles={p:"箱型柱壁" for p in walls})
                                               for s in (-50,0,50)])
            return internal_plate_section_facts(ledger,dict(primary=scan,local=[]),parts,{"cap":hosts})["cap"]
        hit = measure(box(-10,-10,10,10), {"left","right"})["transverseCoverage"][0]
        self.assertTrue(hit["bodyEnd"])
        self.assertEqual(hit["opposedRootIds"], ["left","right"])
        self.assertEqual(measure(box(-10,-10,10,10), {"left"})["transverseCoverage"], [])
        # An end plate over the wall ends is not set into the cell.
        self.assertEqual(measure(box(-11,-11,11,11), {"left","right"})["transverseCoverage"], [])
        self.assertEqual(measure(box(-10,-10,10,10), {"left","right"}, z=(52,60))["transverseCoverage"], [])

    def test_diaphragm_off_the_walls_rests_on_its_bars(self):
        # T3-5GKZ-10 T3-P-6367: weld gaps keep the panel off every wall; its bars touch two walls.
        walls = dict(left=box(-12,-10,-10,10),right=box(10,-10,12,10),
                     top=box(-12,10,12,12),bottom=box(-12,-12,12,-10))
        parts = {"panel":plate_data(slab(-7,7,-9,9,-.5,.5)),
                 "west":plate_data(slab(-9.5,-5,-9,9,.5,1.5)),"east":plate_data(slab(5,9.5,-9,9,.5,1.5))}
        frames = [dict(stationMm=s,sections={**{p:mapping(w) for p,w in walls.items()},
                                             **({"panel":mapping(box(-7,-9,7,9))} if s==0 else {})})
                  for s in (-50,0,50)]
        scan = dict(direction=[0,0,1],basis=[[1,0],[0,1],[0,0]],origin=[0,0,0],frames=frames)
        ledger = dict(system="BOX",frames=[dict(scan=0,stationMm=s,roles={p:"箱型柱壁" for p in walls})
                                           for s in (-50,0,50)])
        stacked = {"panel":{"west","east"}}
        def hits(hosts):
            return internal_plate_section_facts(ledger,dict(primary=scan,local=[]),parts,hosts,stacked)["panel"]["transverseCoverage"]
        self.assertEqual(hits({}), [])
        hit = hits({"west":{"left"},"east":{"right"}})[0]
        self.assertEqual((hit["rootIds"],hit["stackedRootIds"],hit["opposedRootIds"]), ([],["left","right"],["left","right"]))
        self.assertEqual(hits({"west":{"left"}}), [])

    def test_bar_reaching_the_wall_along_one_edge_bridges_the_opening(self):
        # Square-cut bars in an inclined box meet the wall along a coplanar line, not a face.
        from zijinhua_tekla.t3.attachments import evidence
        from zijinhua_tekla.geometry_facts.part_relations import build_relations
        from zijinhua_tekla.geometry_facts.joint_lands import perimeter_wall_lands
        from zijinhua_tekla.geometry_facts.material_boundary import panel_boundaries
        parts = dict(strip=slab(-20,20,38,65,0,2), panel=slab(-50,50,-50,50,-5,0), wall=slab(-75,75,65,70,-80,80))
        for pid, part in parts.items():
            part.update(id=pid, assemblyId="box")
            region = part["localGeometry"]["regions"][0]
            region["broadFaceIds"] = ["top","bottom"]
            region["broadSurfaces"] = panel_boundaries(region,{f["id"]:f for f in part["finalFaces"]})
        graph = build_relations(parts,set(parts),[])
        contacts,roots,_,_ = evidence(parts,{"wall"},graph["relations"],{},dict.fromkeys(parts,"box"))
        neighbours = [("panel",h["faces"][1],h["faces"][0],h) for h in contacts.get(("panel","strip"),[])]
        hit = next(h for h in roots["strip"][0]["contacts"] if h["areaMm2"] > 0)
        points = np.asarray(hit["boundary"])
        far = max(((a,b) for a in points for b in points), key=lambda ab: np.linalg.norm(ab[0][:2]-ab[1][:2]))
        hit.update(areaMm2=0.0, boundary=[list(far[0]),list(far[1])], lengthMm=float(np.linalg.norm(far[0]-far[1])))
        lands = perimeter_wall_lands(parts["strip"], neighbours, parts, roots)
        self.assertEqual([l["openingGapMm"] for l in lands], [[15,15]])
        hit["contactState"] = "CLEARANCE"
        self.assertEqual(perimeter_wall_lands(parts["strip"], neighbours, parts, roots), [])

    def test_backing_of_diaphragm_joint(self):
        from zijinhua_tekla.t3.attachments import evidence
        from zijinhua_tekla.geometry_facts.part_relations import build_relations
        from zijinhua_tekla.geometry_facts.joint_lands import perimeter_wall_lands

        def classify(plate, wall, welds):
            parts = dict(strip=plate, panel=slab(-50,50,-50,50,-5,0), wall=wall)
            for pid, part in parts.items():
                part.update(id=pid, assemblyId="box")
                region = part["localGeometry"]["regions"][0]
                region["broadFaceIds"] = ["top","bottom"]
                from zijinhua_tekla.geometry_facts.material_boundary import panel_boundaries
                region["broadSurfaces"] = panel_boundaries(region,{f["id"]:f for f in part["finalFaces"]})
            graph = build_relations(parts,set(parts),[])
            contacts,roots,_,_ = evidence(parts,{"wall"},graph["relations"],{},dict.fromkeys(parts,"box"))
            neighbours = [("panel",h["faces"][1],h["faces"][0],h) for h in contacts.get(("panel","strip"),[])]
            lands = perimeter_wall_lands(plate, neighbours, parts, roots)
            return diaphragm_joint_backing("strip",lands,{"panel":{"hosts":["wall"]}},welds)

        y_wall = slab(-75,75,52,55,-80,80)
        for welds in ({},{frozenset(("wall","strip")):[19]},{frozenset(("other","panel")):[19]}):
            for p,wall in ((slab(-50,50,39,51,0,2),y_wall),
                           (slab(-10,10,40,60,0,2),y_wall),
                           (slab(40,60,-10,10,0,2),slab(52,55,-75,75,-80,80))):
                proof = classify(p,wall,welds)
                self.assertEqual(proof["seamWall"], "wall")
                self.assertGreater(proof["perimeterLands"][0]["rootLengthMm"],0)
        distant_wall = slab(-75,75,65,70,-80,80)
        bridge = classify(slab(-20,20,38,65,0,2), distant_wall, {})
        self.assertEqual(bridge["perimeterLands"][0]["openingGapMm"], [15,15])
        self.assertIsNone(classify(slab(-20,20,38,56,0,2), distant_wall, {}))
        self.assertIsNone(classify(slab(-40,40,-40,40,0,2),y_wall,{}))
        self.assertIsNone(diaphragm_joint_backing("strip",[],{"panel":{"hosts":["wall"]}},{}))

    def test_longitudinal_tee_requires_wall_stem_and_cap_over_observed_intervals(self):
        walls = dict(left=box(-100,-100,-90,100),right=box(90,-100,100,100),
                     top=box(-90,90,90,100),bottom=box(-90,-100,90,-90))
        cuts = dict(stem=box(-89,-2,-50,2),cap=box(-49.7,-15,-45.7,15))
        parts = {}
        for pid, cut in cuts.items():
            x,y,X,Y = cut.bounds
            plate = slab(x,X,y,Y,-50,50)
            plate["largestFace"] = "front" if pid=="stem" else "left"
            parts[pid] = plate_data(supply_plate_facts(plate))
        frames,roles = [],[]
        for s in (-50,-30,0,10,45):
            frames.append(dict(stationMm=s,sections={k:mapping(v) for k,v in (walls|cuts).items()}))
            roles.append(dict(scan=0,stationMm=s,roles={k:"箱型柱壁" for k in walls} if s else {}))
        scan = dict(direction=[0,0,1],basis=[[1,0],[0,1],[0,0]],origin=[0,0,0],frames=frames)
        def findings():
            measured = internal_plate_section_facts(dict(system="BOX",frames=roles),dict(primary=scan,local=[]),parts,{})
            return section_findings(measured, parts.keys(), set())
        result = findings()
        for pid in parts:
            self.assertEqual(result[pid]["teeRib"]["coverageMm"],55)
            self.assertEqual(result[pid]["teeRib"]["wall"],"left")
        for f in frames:
            f["sections"]["cap"] = mapping(box(-40,-15,-36,15))
        self.assertNotIn("teeRib",findings()["cap"])
