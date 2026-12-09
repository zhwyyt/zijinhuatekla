import unittest

from test_staged_part_roles import slab
from zijinhua_tekla.geometry_facts.part_relations import build_relations
from zijinhua_tekla.t3.judge.plate_joint_roles import plate_data
from zijinhua_tekla.geometry_facts.bolt_interfaces import bolt_stack_measurements


def weld(a,b):
    return dict(identity=dict(id=19),mainObject=dict(value=dict(id=a)),secondaryObject=dict(value=dict(id=b)))


class PartRelationsTests(unittest.TestCase):
    def test_build_relations_reads_only_explicit_context_bolt_records(self):
        def bolt(identity, members):
            return {
                "identity": {"id": identity},
                "properties": {"Bolt": {"value": True}, "CutLength": {"value": 100}},
                "partToBoltTo": {"status": "READ", "value": {"id": members[0]}},
                "partToBeBolted": {"status": "READ", "value": {"id": members[1]}},
                "otherParts": {"status": "READ", "value": [{"id": members[2]}]},
                "coordinateSystem": {"value": {"axisX": [1, 0, 0], "axisY": [0, 1, 0]}},
                "positions": {"value": [[0, 0, 0]]},
            }

        target_bolt = bolt(10, (1, 2, 3))
        context_bolt = bolt(20, (4, 5, 6))
        parts = {
            "target": dict(finalFaces=[]),
            "context": dict(finalFaces=[], boltGroupRecords=[{
                "id": 20,
                "properties": {"Bolt": {"value": True}},
                "targets": {key: value for key, value in context_bolt.items()
                            if key in ("partToBoltTo", "partToBeBolted", "otherParts")},
                "coordinateSystem": context_bolt["coordinateSystem"],
                "positions": context_bolt["positions"],
            }]),
        }
        graph = build_relations(parts, {"target"}, [], [target_bolt], context_ids={"context"})
        self.assertEqual(set(graph["boltStackFacts"]), {"10", "20"})
        without_context = build_relations(parts, {"target"}, [], [target_bolt])
        self.assertEqual(set(without_context["boltStackFacts"]), {"10"})

    def test_bolt_stack_facts_preserve_read_three_part_record(self):
        group = {
            "identity": {"id": 17},
            "properties": {"Bolt": {"value": True}},
            "partToBoltTo": {"status": "READ", "value": {"id": 1}},
            "partToBeBolted": {"status": "READ", "value": {"id": 2}},
            "otherParts": {"status": "READ", "value": [{"id": 3}]},
            "coordinateSystem": {"value": {"axisX": [1, 0, 0], "axisY": [0, 1, 0]}},
            "positions": {"value": [[1, 2, 3], [4, 5, 6]]},
        }
        measured = bolt_stack_measurements([group])["17"]
        self.assertEqual(measured["state"], "MEASURED")
        self.assertEqual(measured["members"], ["1", "2", "3"])
        self.assertEqual(measured["normal"], [0.0, 0.0, 1.0])
        self.assertEqual(measured["points"], group["positions"]["value"])
        group["otherParts"]["value"].append({"id": 4})
        extra = bolt_stack_measurements([group])["17"]
        self.assertEqual(extra["members"], ["1", "2", "3", "4"])

    def test_role_input_requires_relations_rebuilt_without_the_size_filter(self):
        from unittest.mock import Mock
        from zijinhua_tekla.geometry_facts.part_relations import load_relations

        legacy = Mock()
        legacy.read_bytes.return_value = b'{"schema":"partRelations.v6"}'
        with self.assertRaisesRegex(ValueError, "重新生成"):
            load_relations(legacy,None,None)

    def test_two_scopes_keep_weld_declarations_out_of_geometry(self):
        def part(lo, hi, owner):
            return dict(slab(lo,hi,0,8,0,6),assembly="同编号",assemblyId=owner)
        parts = dict(a=part(0,10,"one"), b=part(10,20,"one"), c=part(22,33,"two"),
                     far=part(500,510,"two"), missing=dict(finalFaces=[],assemblyId="three"))
        base = build_relations(parts,{"a","b"},[])
        self.assertEqual([e["scope"] for e in base["relations"]],["WITHIN_ASSEMBLY","BETWEEN_ASSEMBLIES"])
        gap = base["relations"][1]["contacts"][0]
        self.assertEqual((gap["areaMm2"],gap["signedOffsetsMm"]), (48,[2,2]))
        self.assertEqual(base["assemblyRelations"],[dict(assemblyIds=["one","two"],partPairs=[["b","c"]])])
        for pair, expected in [(("a","b"),"PAIR_HAS_GEOMETRY"),(("a","far"),"SEPARATED_BOUNDS"),
                               (("a","missing"),"MISSING_GEOMETRY")]:
            with_weld=build_relations(parts,{"a","b"},[weld(*pair)])
            for field in ("relations","assemblyRelations","issues","unavailableParts"):
                self.assertEqual(base[field],with_weld[field])
            self.assertEqual(with_weld["weldDeclarations"][0]["state"],expected)

    def test_hole_removes_contact_and_negative_offset_is_measured(self):
        left=dict(slab(0,5,-5,5,-5,5),assemblyId="1")
        right=dict(slab(5,9,-1,1,-1,1),assemblyId="2")
        face=next(f for f in left["finalFaces"] if f["id"]=="right")
        face["loops"].append(dict(vertices=[[5,-2,-2],[5,2,-2],[5,2,2],[5,-2,2]]))
        # The only candidate faces are the finite land and the mating face.
        right["finalFaces"]=[f for f in right["finalFaces"] if f["id"]=="left"]
        left["finalFaces"]=[face]
        self.assertFalse(build_relations(dict(a=left,b=right),{"a"},[])["relations"])
        face["loops"].pop()
        for point in right["finalFaces"][0]["loops"][0]["vertices"]:
            point[0]=4.5
        hit=build_relations(dict(a=left,b=right),{"a"},[])["relations"][0]["contacts"][0]
        self.assertEqual((hit["kind"],hit["signedOffsetsMm"]),("NEGATIVE_OFFSET",[-.5,-.5]))

    def test_inclined_edge_bears_on_finite_land_and_context_pairs_are_out_of_scope(self):
        def face(fid, normal, points):
            return dict(id=fid,normal=normal,loops=[dict(vertices=points)])
        base = face("land",[0,0,1],[[0,0,0],[4,0,0],[4,4,0],[0,4,0]])
        side = face("side",[0,-1,0],[[-2,2,0],[6,2,0],[6,2,2],[-2,2,2]])
        def part(owner, f):
            return dict(assemblyId=owner,finalFaces=[f])
        graph = build_relations(dict(a=part("1",base),b=part("2",side),c=part("3",base)),{"a"},[])
        edge, = graph["relations"]
        hit, = edge["contacts"]
        self.assertEqual((edge["parts"],hit["kind"],hit["lengthMm"]),(["a","b"],"EDGE_CONTACT",4))
        self.assertEqual(hit["faces"],["land","side"])

    def test_connection_through_opposing_plate_edges_with_small_signed_offsets(self):
        from copy import deepcopy
        from zijinhua_tekla.t3.attachments import evidence
        from zijinhua_tekla.t3.judge.plate_joint_roles import opposite_edge_connection
        from zijinhua_tekla import tolerances as tol

        p = dict(slab(-30,30,0,60,0,6),id="p")
        def patch(faces, offsets, kind):
            return dict(faces=faces,kind=kind,contactState="COPLANAR",areaMm2=360.,regionIds=[["panel"],["panel"]],
                        point=[0,0,0],signedOffsetsMm=offsets,maxPlaneOffsetMm=max(map(abs,offsets)))
        inner = dict(parts=["h","p"],scope="WITHIN_ASSEMBLY",
                     contacts=[patch(["outer","left"],[0.,.000002],"FACE_GAP")])
        outer = dict(parts=["p","z"],scope="BETWEEN_ASSEMBLIES",
                     contacts=[patch(["right","land"],[-.000002,0.],"NEGATIVE_OFFSET")])
        def evaluate(other, local=inner):
            _,roots,ext,_ = evidence({"p":p,"h":{}},{"h"},[local,other],{},{"h":"1","p":"1","z":"2"})
            return opposite_edge_connection("p",p["localGeometry"]["regions"][0],dict(roots=roots["p"],externalRelations=ext["p"]))
        for kind,offsets in (("NEGATIVE_OFFSET",[-.000002,0.]),("FACE_GAP",[0.,.000002]),
                             ("CROSSING_PLANES",[-.000002,.000003])):
            outer["contacts"]=[patch(["right","land"],offsets,kind)]
            proof=evaluate(outer)
            self.assertEqual((proof["hosts"],proof["counterparts"]),(["h"],["z"]))
            self.assertEqual(proof["edgeInterfaces"][0]["external"]["signedOffsetsMm"],offsets)
        for fields in (dict(areaMm2=0.),dict(faces=["left","land"]),dict(faces=["top","land"]),
                       dict(contactState="CLEARANCE",maxPlaneOffsetMm=tol.COPLANAR_MM+.1), dict(regionIds=[[],["panel"]])):
            bad=deepcopy(outer)
            bad["contacts"][0].update(fields)
            self.assertIsNone(evaluate(bad))
        self.assertIsNone(evaluate(outer, dict(inner,contacts=[])))

    def test_signed_offsets_from_real_faces_through_axis_attachments_and_role(self):
        from zijinhua_tekla.t3.attachments import evidence
        from zijinhua_tekla.t3.l6_axes import axis_links
        from zijinhua_tekla.t3.judge.plate_joint_roles import opposite_edge_connection

        p = dict(slab(-30,30,0,60,0,6),id="p",assemblyId="one")
        owners = {"h":"one","p":"one","z":"two"}
        for delta, slope in [(0,0), (.0000014,0), (-.0000014,0), (0,1e-7),
                             (.5,0), (-.5,0), (1,0), (-1,0)]:
            with self.subTest(delta=delta,slope=slope):
                parts = {"p":p}
                for name,face_id,side in [("h","right",-1),("z","left",1)]:
                    x = side*(30+delta)
                    mate = dict(slab(x-8 if side==-1 else x,x if side==-1 else x+8,5,55,1,5),
                                assemblyId=owners[name])
                    face = next(f for f in mate["finalFaces"] if f["id"]==face_id)
                    for v in face["loops"][0]["vertices"]:
                        v[0] += slope*(v[1]-30)
                    scale = (1+slope**2)**.5
                    face["normal"] = [-side/scale,side*slope/scale,0]
                    mate["finalFaces"] = [face]
                    parts[name] = mate
                edges = build_relations(parts,{"p"},[])["relations"]
                contacts, roots, external, links = evidence({"p":p,"h":parts["h"]},{"h"},edges,{},owners)
                self.assertEqual(set(contacts),{("h","p"),("p","z")})
                for hits in contacts.values():
                    hit, = hits
                    self.assertEqual(hit["contactState"],"COPLANAR")
                    self.assertAlmostEqual(hit["areaMm2"],200)
                    self.assertEqual("deviationNote" in hit,abs(delta)>.1)
                    if slope:
                        self.assertLess(min(hit["signedOffsetsMm"]),0)
                        self.assertGreater(max(hit["signedOffsetsMm"]),0)
                    else:
                        self.assertAlmostEqual(hit["signedOffsetsMm"][0],delta)
                self.assertEqual(links["p","z"][0]["kind"],"有限面贴合")
                self.assertEqual(axis_links(edges)[0]["facePairs"],[["right","left"]])
                proof = opposite_edge_connection("p",p["localGeometry"]["regions"][0],
                            dict(roots=roots["p"],externalRelations=external["p"]))
                self.assertEqual((proof["hosts"],proof["counterparts"]),(["h"],["z"]))

    def test_line_and_area_gap_limits_are_local_to_each_witness(self):
        from zijinhua_tekla.t3.attachments import evidence
        from zijinhua_tekla.t3.l6_axes import axis_links

        def face(x,y,fid):
            part = slab(x,x+10,y,y+6,0,5)
            part["finalFaces"] = [next(f for f in part["finalFaces"] if f["id"]==fid)]
            return dict(part,assemblyId="one")
        for y in (0,6):
            for d,state in [(0,"COPLANAR"),(.1,"COPLANAR"),(-.1,"COPLANAR"),
                            (.5,"COPLANAR"),(-.5,"COPLANAR"),(1.01,"CLEARANCE"),
                            (3,"CLEARANCE"),(-1.01,"INTERFERENCE"),(3.01,None)]:
                with self.subTest(y=y,d=d):
                    parts = dict(a=face(-10,0,"right"),b=face(d,y,"left"))
                    edges = build_relations(parts,{"a","b"},[])["relations"]
                    if state is None:
                        self.assertFalse(edges)
                        continue
                    hit, = edges[0]["contacts"]
                    self.assertEqual(hit["contactState"],state)
                    self.assertEqual("deviationNote" in hit,abs(d)>.1)
                    self.assertEqual(hit["areaMm2"],0 if y else 30)
                    if y: self.assertAlmostEqual(hit["lengthMm"],5)
                    contacts,roots,_,_ = evidence(parts,{"a"},edges,{},dict.fromkeys(parts,"one"))
                    self.assertEqual(bool(contacts),state=="COPLANAR")
                    self.assertEqual(bool(roots["b"]),state!="INTERFERENCE")
                    self.assertEqual(bool(axis_links(edges)),state!="INTERFERENCE")
                    if roots["b"]:
                        self.assertEqual(bool(roots["b"][0]["connectionFaces"]),not y and state=="COPLANAR")

    def test_broad_host_and_external_side_contact_do_not_prove_strip_connects_assemblies(self):
        from zijinhua_tekla.t3.attachments import evidence
        from zijinhua_tekla.t3.judge.joint_roles import joint_candidates

        p = dict(slab(0,100,0,12,0,4),id="p",assemblyId="one",boltGroups=[])
        p["localGeometry"]["regions"][0]["broadFaceIds"] = ["top","bottom"]
        host = dict(slab(-5,105,-5,17,-10,-.2),assemblyId="one")
        mate = dict(slab(5,95,12.3,60,1,3),assemblyId="two")
        parts = dict(p=p,h=host,z=mate)
        graph = build_relations(parts,{"p"},[])
        _,roots,ext,_ = evidence({"p":p,"h":host},{"h"},graph["relations"],{},dict(h="one",p="one",z="two"))
        row = dict(roots=roots["p"],externalRelations=ext["p"])
        self.assertTrue(row["roots"][0]["contacts"] and row["externalRelations"][0]["contacts"])
        def role():
            return joint_candidates("p",plate_data(p),p,row,{"h":"主体板"},
                {"primary":{"direction":[1,0,0]}},{},"BOX",parts,{},None,{},{},[],standalone=True)[0]
        self.assertEqual(role(),"待核")
        row["externalRelations"][0]["boltWitnesses"] = [dict(id=18,points=[[5,12,2]])]
        self.assertEqual(role(),"连接板")

    def test_end_gap_excludes_side_corner_competitor_and_interposed_plate(self):
        def box(lo,hi,start=0,end=8):
            return dict(slab(lo,hi,start,end,0,6),assemblyId="same")
        profile=box(-20,0)
        profile.update(family="直型材",localGeometry={"regions":[dict(regionId="r",finalFaceIds=["right"],wholeEndFaceIds=["right"])]})
        def candidates(**others):
            return build_relations(dict(core=profile,**others),{"core"},[])["profileEndInterfaces"]
        wall=box(6.6,16)
        hit,=candidates(wall=wall)
        self.assertEqual((hit["status"],hit["signedOffsetsMm"],hit["coverage"]),("FACING",[6.6,6.6],1))
        self.assertEqual(candidates(wall=box(6.6,16,7,15))[0]["status"],"PARTIAL")
        self.assertFalse(candidates(side=box(-20,0,9,18)))
        hits=candidates(wall=wall,plate=box(2,4))
        self.assertEqual(next(h for h in hits if h["host"]=="wall")["blockers"],["plate"])
        self.assertEqual(next(h for h in hits if h["host"]=="plate")["status"],"FACING")
        self.assertEqual({h["status"] for h in candidates(wall=wall,same=wall)},{"COMPETING"})
        del profile["localGeometry"]["regions"][0]["wholeEndFaceIds"]
        self.assertFalse(candidates(wall=wall))

    def test_root_bolt_must_reach_the_end_and_identify_both_parts(self):
        from zijinhua_tekla.t3.judge.attachment_regions import face_cache
        from zijinhua_tekla.geometry_facts.profile_end_interfaces import end_bolt_state
        part=slab(-20,0,0,8,0,6)
        end=next(f for f in face_cache(part) if f[0]=="right")
        group=dict(identity=dict(id=1),partToBoltTo={"value":{"id":"a"}},partToBeBolted={"value":{"id":"b"}},
                   otherParts={"value":[]},coordinateSystem={"value":dict(axisX=[0,1,0],axisY=[0,0,1])},
                   properties={"CutLength":{"value":20}},positions={"value":[[0,4,3]]})
        def state(host):
            return end_bolt_state("a",host,end,dict(maxPlaneOffsetMm=6.6),{"a":[group]})["state"]
        self.assertEqual(state("b"),"BOLTED")
        self.assertEqual(state("remote"),"NO_PAIR_BOLT")
        group["positions"]["value"]=[[0,40,30]]
        self.assertEqual(state("b"),"DECLARED_UNLOCATED")

    def test_bearing_on_folded_profile_is_split_at_l2_planes_in_both_orders(self):
        from copy import deepcopy

        # One continuous longitudinal face on two legs. Its common face ID cannot
        # tell which leg carries an edge straddling the boundary at x=0.
        member = slab(-50,50,-8,0,0,60)
        member["family"] = "折线型材"
        member["localGeometry"]["regions"] = [
            dict(regionId=f"leg/{i}",finalFaceIds=["back"],
                 sectionPlanes=[dict(point=[0,0,0],inward=[sign,0,0])],
                 section=dict(status="SECTION_READY",normal=[1,0,0],faceIds=["back"]))
            for i,sign in [(1,-1),(2,1)]]
        plate = slab(-20,30,1,10,30,32)
        for pid,mid in [("a","z"),("z","a")]:
            parts = {pid:plate,mid:member}
            def bearings():
                edges = build_relations(parts,{pid},[])["relations"]
                side = int(pid>mid)
                return sorted((h["regionIds"][1-side],round(h["lengthMm"],4)) for e in edges
                              for h in e["edgeSupports"] if h["edgeSide"]==side and h["lengthMm"]>3)
            self.assertEqual(bearings(),[("leg/1",20),("leg/2",30)])
            parts[mid] = deepcopy(member)
            del parts[mid]["localGeometry"]["regions"][1]["sectionPlanes"]
            self.assertEqual(bearings(),[("leg/1",20)])
            parts[mid] = dict(member, localGeometry={})
            self.assertFalse(bearings())

    def test_preinstalled_backing_needs_one_finite_host_edge_and_upstream_strip_facts(self):
        from zijinhua_tekla.t3.judge.joint_roles import joint_candidates
        from zijinhua_tekla.reports.part_role_review import _explain

        def evaluate(y0, y1, *, second=False, missing=False, erase_witness=False, holes=False,
                     welds=(), owner="one", prepared=True, x=(-100,100), facts_only=False):
            host = dict(slab(-150,150,0,100,0,10),assemblyId=owner)
            strip = dict(slab(x[0],x[1],y0,y1,-2,0),assemblyId="one",boltGroups=[])
            panel = strip["localGeometry"]["regions"][0]
            panel.update(broadFaceIds=["top","bottom"],candidates=[
                dict(axis=[1,0,0],spanMm=x[1]-x[0]),dict(axis=[0,1,0],spanMm=y1-y0)])
            if missing:
                panel["broadFaceIds"] = []
            parts = {"host":host,"strip":strip}
            if prepared:
                host["geometryFeatures"] = dict(thicknessCuts=dict(faces=[dict(faceId="bevel")]))
                host["finalFaces"].append(dict(id="bevel",normal=[0,-.707,.707],loops=[
                    dict(vertices=[[-150,0,0],[150,0,0],[150,10,10],[-150,10,10]])]))
            if second:
                parts["other"] = dict(slab(-150,150,-100,0,0,10),assemblyId="one")
            if holes:
                face=next(f for f in host["finalFaces"] if f["id"]=="bottom")
                face["loops"].append(dict(vertices=[[-120,50,0],[120,50,0],[120,85,0],[-120,85,0]]))
            graph = build_relations(parts,{"strip"},welds)
            hits = graph["singleHostEdgeOverhangs"]
            row = dict(roots=[],externalRelations=[])
            if hits and not erase_witness:
                from zijinhua_tekla.geometry_facts.joint_lands import single_host_cut_roots
                row["hostOuterEdgeRuns"] = hits
                row["singleHostCutRoots"] = single_host_cut_roots(hits, parts)
            records = {frozenset(("strip","host")):[19]} if welds and welds[0]["secondaryObject"]["value"]["id"]=="host" else {}
            if facts_only:
                return row.get("singleHostCutRoots", [])
            return joint_candidates("strip",plate_data(strip),strip,row,body={"host":"主体板"},
                sections=dict(primary=dict(direction=[1,0,0])),findings={},
                system="BOX",geometry=parts,welds=records,template=None,bounds={},local_links={},adjacent=[])

        def single_host_cut_roots_of(y0, y1, **kw):
            return evaluate(y0, y1, facts_only=True, **kw)

        for welds in ([], [weld("strip","host")], [weld("strip","wrong")]):
            role,proof = evaluate(-10,10,welds=welds)
            self.assertEqual(role,"焊接垫板",proof)
            self.assertEqual((proof["hosts"],proof["hostFace"],proof["rootFace"]),(["host"],"bottom","top"))
            self.assertEqual(len(proof["rootEndpoints"]),2)
            self.assertGreater(proof["rootLengthMm"],190)
            self.assertNotIn("rootGapMm",proof)
            self.assertIn("单侧预装",str(_explain(dict(role=role,evidence=proof))))
        # T2-3P-243 (2026-12-09 benchmark): a flat bar laid along the host whose narrow end meets
        # the bevel root is a stiffener, not backing for that root.
        role,proof = evaluate(-10,90,x=(-10,10),welds=[weld("strip","host")])
        self.assertNotEqual(role,"焊接垫板",proof)
        root, = single_host_cut_roots_of(-10,90,x=(-10,10))
        self.assertLess(root["stripAlongRootMm"],root["stripAcrossRootMm"])
        for low,high in [(-10,10),(-40,40),(-100,100)]:
            role,proof = evaluate(low,high,prepared=False,welds=[weld("strip","host")])
            self.assertEqual((role,proof["candidate"]),("待核","焊接垫板或贴板"))
            self.assertTrue(proof["hostOuterEdgeRuns"])
        for low,high in [(-40,40),(-100,100)]:
            self.assertEqual(evaluate(low,high)[0],"焊接垫板")
        for low,high,options in ((30,50,{}),(0,20,{}),(40,60,{"holes":True}),
                (-10,10,{"second":True}),(-10,10,{"missing":True}),
                (-10,10,{"erase_witness":True}),(-10,10,{"owner":"other"})):
            with self.subTest(low=low,high=high,options=options):
                self.assertNotEqual(evaluate(low,high,**options,welds=[weld("strip","host")])[0],"焊接垫板")

    def test_role_cannot_replace_missing_panel_from_raw_solid(self):
        part=slab(0,100,0,80,0,10)
        del part["localGeometry"]
        self.assertIsNone(plate_data(part))
