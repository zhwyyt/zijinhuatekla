"""Produce final-boundary explanations for the frozen selected instances."""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path

import numpy as np

from run_native_model_representation_audit import value, bolt_group_fact
from zijinhua_tekla import tolerances as tol


def unpack(field):
    if isinstance(field, dict):
        if "status" in field and "value" in field:
            return unpack(value(field))
        return {key: unpack(item) for key, item in field.items()}
    if isinstance(field, list):
        return [unpack(item) for item in field]
    return field


def read(path):
    return json.loads(path.read_bytes())


def extract(batch, audit):
    manifest = read(batch / "manifest.json")
    if audit["manifestSha256"] != sha256((batch / "manifest.json").read_bytes()).hexdigest():
        raise ValueError("Audit and manifest differ")
    hashes = {f["path"]: f["sha256"] for f in manifest["files"]}
    owners = {}
    for assembly in unpack(read(batch / "assemblies.json")):
        for member in [assembly["mainPart"], *assembly["secondaries"]]:
            pid = str(member["id"])
            if pid in owners:
                raise ValueError(f"Duplicate member {pid}")
            owners[pid] = assembly["position"]
    rows = {}
    for native in audit["parts"]:
        pid = native["partId"]
        path = f"parts/{pid}.json"
        data = (batch / path).read_bytes()
        if sha256(data).hexdigest() != native["sourceSha256"] or hashes[path] != native["sourceSha256"]:
            raise ValueError(f"Source mismatch {pid}")
        record = json.loads(data)
        if record["scopeRole"] != "TARGET" or pid in rows or str(record["partId"]) != pid:
            raise ValueError(f"Invalid instance {pid}")
        e = value(record["evidence"])
        solid = unpack(e["finalSolid"])
        raw = unpack(e["rawSolid"])
        operations = unpack(e["operations"])
        for op in operations:
            geom = op.get("operativeGeometry")
            if geom:
                geom.pop("rawSolid", None)
        groups = [bolt_group_fact(g) for g in value(e["boltGroups"])]
        rows[pid] = dict(assembly=owners[pid], part=native["partPosition"], id=pid,
                         guid=native["guid"], sourceSha256=native["sourceSha256"],
                         material=native["material"], profile=native["profile"],
                         kind=native["runtimeType"], native=native["nativeRepresentation"],
                         frame=unpack(e["coordinateSystem"]), boltGroups=groups,
                         operations=operations, arcs=native["finalArcEvidence"],
                         faces=solid["faces"], rawFaces=raw["faces"])
    if set(rows) != set(owners) or len(rows) != manifest["counts"]["targetParts"]:
        raise ValueError("Assembly membership mismatch")
    return list(rows.values())


def unit(v):
    return v / np.linalg.norm(v)


def angle(v, w):
    return float(np.degrees(np.arccos(np.clip(unit(v) @ unit(w), -1, 1))))


def fmt(number):
    return f"{number:.1f}".rstrip("0").rstrip(".")


def edge_keys(loop):
    points = [tuple(np.round(p, 5)) for p in loop["vertices"]]
    return [tuple(sorted(pair)) for pair in zip(points, points[1:] + points[:1])]


def measure_opening(points):
    p = np.array(points)
    origin = p.mean(axis=0)
    side = np.roll(p, -1, axis=0) - p
    if len(p) == 4 and all(abs(angle(v, w)-90) <= tol.RIGHT_ANGLE_DEG for v, w in zip(side, np.roll(side, 1, axis=0))):
        lengths = np.linalg.norm(side, axis=1)
        return f"{fmt(min(lengths))} × {fmt(max(lengths))} 矩形", origin.tolist()
    _, _, basis = np.linalg.svd(p-origin, full_matrices=False)
    xy = (p-origin) @ basis[:2].T
    params = np.linalg.lstsq(np.column_stack([2*xy, np.ones(len(p))]), (xy*xy).sum(axis=1), rcond=None)[0]
    radii = np.linalg.norm(xy-params[:2], axis=1)
    if len(p) >= 8 and max(abs(radii-radii.mean())) <= .1:
        return f"约 Ø{fmt(2*radii.mean())} 圆形", (origin+params[:2]@basis[:2]).tolist()
    return f"{len(p)} 边轮廓", origin.tolist()


def openings(faces):
    incidence = defaultdict(set)
    for face in faces:
        for loop in face["loops"]:
            for edge in edge_keys(loop):
                incidence[edge].add(face["id"])
    rims = defaultdict(list)
    for face in faces:
        # The largest area loop is the exterior on these planar faces.
        def area(loop):
            p = np.array(loop["vertices"])
            p -= p[0].copy()
            return np.linalg.norm(np.cross(p, np.roll(p, -1, axis=0)).sum(axis=0))
        exterior = max(face["loops"], key=area)
        for loop in face["loops"]:
            if loop is exterior:
                continue
            walls = set()
            for edge in edge_keys(loop):
                adjacent = incidence[edge] - {face["id"]}
                if len(adjacent) != 1:
                    raise ValueError(f"Ambiguous opening edge {face['id']}")
                walls.update(adjacent)
            shape, center = measure_opening(loop["vertices"])
            rims[tuple(sorted(walls))].append(dict(face=face["id"], loop=loop["id"], shape=shape, center=center))
    return [dict(walls=list(walls), rims=ends, through=len(ends)==2 and ends[0]["face"]!=ends[1]["face"])
            for walls, ends in rims.items()]


def base_form(row):
    n, profile = row["native"], row["profile"]
    if row["kind"] == "Beam":
        family = "直板" if profile.startswith("PL") else "整体 H 型钢" if profile.startswith("BH") else "直型材"
        return family, f"{profile}，直线路径 {fmt(n['pathLengthMm'])} mm", []
    if row["kind"] == "ContourPlate":
        corners = Counter()
        names = {"CHAMFER_LINE":"直倒角", "CHAMFER_ARC":"弧形切角", "CHAMFER_ROUNDING":"圆角", "CHAMFER_ARC_POINT":"圆弧控制点"}
        for item in n["contourFeatures"]:
            kind = item["chamferType"]
            if kind in names and (item["x"] or item["y"] or kind=="CHAMFER_ARC_POINT"):
                corners[f"{names[kind]}({fmt(item['x'])},{fmt(item['y'])})" if kind!="CHAMFER_ARC_POINT" else names[kind]] += 1
        desc = f"厚 {fmt(n['nominalThicknessMm'])} mm，{n['contourPointCount']} 个轮廓控制点"
        if corners:
            desc += "，原生轮廓含" + "、".join(f"{k}×{v}" for k,v in corners.items())
        return "轮廓板", desc, []
    features = n["contourFeatures"]
    points = np.array(n["contourPoints"])
    vectors = np.diff(points, axis=0)
    turns = [angle(a,b) for a,b in zip(vectors, vectors[1:])]
    segments = []
    i = 0
    while i < len(points)-1:
        if i+2 < len(points) and features[i+1]["chamferType"] == "CHAMFER_ARC_POINT":
            a,b = points[i+1]-points[i], points[i+2]-points[i]
            radius = np.linalg.norm(a)*np.linalg.norm(b)*np.linalg.norm(a-b)/(2*np.linalg.norm(np.cross(a,b)))
            segments.append(dict(kind="三点圆弧", controls=[i,i+1,i+2], radiusMm=float(radius)))
            i += 2
        else:
            segments.append(dict(kind="控制直段", controls=[i,i+1], lengthMm=float(np.linalg.norm(vectors[i]))))
            i += 1
    arc_segments = [s for s in segments if s["kind"]=="三点圆弧"]
    radii = [f["x"] for f in features if f["chamferType"]=="CHAMFER_ROUNDING"]
    if radii:
        kind = "弯圆钢" if profile.startswith("D") else "圆角折线路径件"
        desc = f"{profile}，{len(points)} 个路径点，" + "、".join(f"R{fmt(r)}" for r in radii)
    elif arc_segments:
        kind = "弧形板带"
        desc = f"{profile}，" + "、".join("三点圆弧 R"+fmt(s["radiusMm"]) for s in arc_segments)
    else:
        kind = "折板" if any(t>=tol.FOLD_TURN_DEG for t in turns) else "直板"
        if row["kind"] == "PolyBeam" and not profile.startswith("PL"):
            kind = "弯折箱型材" if profile.startswith("BOX") else "折线型材"
        desc = f"{profile}，控制段长 " + "/".join(fmt(np.linalg.norm(v)) for v in vectors)
        desc += " mm，转向 " + "/".join(f"{t:.2f}°" for t in turns)
    return kind, desc, segments


def plane_support(face, origin, normal):
    points = np.array(face["loops"][0]["vertices"])
    distance = np.max(np.abs((points-origin) @ normal))
    delta = min(angle(np.array(face["normal"]),normal),angle(-np.array(face["normal"]),normal))
    return float(distance), delta


def plane_cuts(row):
    result = []
    for op in row["operations"]:
        if "plane" not in op:
            continue
        plane = op["plane"]
        normal = unit(np.cross(plane["axisX"],plane["axisY"]))
        candidates = [(plane_support(f,np.array(plane["origin"]),normal),f["id"]) for f in row["faces"]]
        matches = [fid for (d,a),fid in candidates if d<=.1 and a<=tol.CUT_FACE_DEG]
        nearest, fid = min(candidates)
        result.append(dict(id=op["id"], kind=op["runtimeType"].split(".")[-1],
                           faces=matches, nearestFace=fid, distanceMm=nearest[0], angleDeg=nearest[1]))
    return result


def short_round(row, chain):
    # Prove the surviving clipped facets lie on the cutter's actual chord planes.
    fs = [f for f in row["faces"] if f["id"] in chain["faceIds"]]
    if not fs or len({f["originPartId"] for f in fs}) != 1:
        return None
    op = next((o for o in row["operations"] if o["id"]==fs[0]["originPartId"]), None)
    if not op or not op.get("operativeSolid"):
        return None
    contour = op["operativeGeometry"]["modelingContour"]
    for i, cp in enumerate(contour):
        ch = cp["chamfer"]
        if ch["Type"]["name"]!="CHAMFER_ROUNDING" or ch["X"]<=0:
            continue
        apex = np.array(cp["point"])
        a = unit(np.array(contour[i-1]["point"])-apex)
        b = unit(np.array(contour[(i+1)%len(contour)]["point"])-apex)
        radius = ch["X"]
        axis = unit(np.cross(a,b))
        center = apex+unit(a+b)*radius/np.sin(np.radians(angle(a,b)/2))
        support = {}
        for cf in op["operativeSolid"]["faces"]:
            verts = np.array(cf["loops"][0]["vertices"])
            if max(abs(np.linalg.norm(np.cross(verts-center,axis),axis=1)-radius))>.1:
                continue
            for f in fs:
                d, ang = plane_support(f,verts[0],unit(np.array(cf["normal"])))
                if d<=.1 and ang<=tol.CUT_FACE_DEG:
                    p=np.array(f["loops"][0]["vertices"])
                    sides=np.roll(verts,-1,axis=0)-verts
                    inward=np.cross(np.array(cf["normal"]),sides)
                    inward/=np.linalg.norm(inward,axis=1)[:,None]
                    inside=np.einsum("vec,ec->ve",p[:,None,:]-verts,inward)
                    if np.min(inside)>=-.1 or np.max(inside)<=.1:
                        support[f["id"]] = cf["id"]
        if len(support)>=2:
            incidence=Counter()
            exact={}
            for f in fs:
                if f["id"] not in support:
                    continue
                loop=f["loops"][0]
                pts=loop["vertices"]
                for j,edge in enumerate(edge_keys(loop)):
                    endpoints=[pts[j],pts[(j+1)%len(pts)]]
                    if abs(unit(np.subtract(*endpoints))@axis)>.99:
                        incidence[edge]+=1
                        exact[edge]=endpoints
            ends=[exact[e] for e,count in incidence.items() if count==1]
            if len(ends)!=2:
                continue
            return dict(radiusMm=radius, sourceId=op["id"], faceMap=support,
                        centerOnAxis=center.tolist(), axis=axis.tolist(), actualEndEdges=ends)
    return None


def vertices(faces):
    return np.array([p for f in faces for loop in f["loops"] for p in loop["vertices"]])


def separation(raw, cutter):
    body, tool = vertices(raw), vertices(cutter)
    for f in raw+cutter:
        normal = unit(np.array(f["normal"]))
        a, b = body @ normal, tool @ normal
        gap = max(a.min()-b.max(), b.min()-a.max())
        if gap > .1:
            return float(gap)
    return None


def boundary_description(face):
    p = np.array(face["loops"][0]["vertices"])
    sides = np.roll(p,-1,axis=0)-p
    lengths = np.linalg.norm(sides,axis=1)
    if len(p)==4:
        angles = [angle(a,b) for a,b in zip(sides,np.roll(sides,1,axis=0))]
        if max(abs(v-90) for v in angles)<=tol.RIGHT_ANGLE_DEG:
            return f"矩形 {fmt(min(lengths))}×{fmt(max(lengths))}"
    return f"{len(p)} 点外边界"


def face_area(face):
    p = np.array(face["loops"][0]["vertices"])
    p -= p[0].copy()
    return np.linalg.norm(np.cross(p,np.roll(p,-1,axis=0)).sum(axis=0))/2


def local_segments(row, segments):
    points = row["native"].get("contourPoints", [])
    for seg in segments:
        if seg["kind"]!="控制直段":
            continue
        i,j = seg["controls"]
        start,end = np.array(points[i]),np.array(points[j])
        axis = unit(end-start)
        mid = np.linalg.norm(end-start)/2
        support = []
        for face in row["faces"]:
            if str(face["originPartId"])!=row["id"]:
                continue
            v=np.array(face["loops"][0]["vertices"])
            interval=(v-start)@axis
            if interval.min()<=mid<=interval.max() and abs(unit(np.array(face["normal"]))@axis)<=tol.PARALLEL_SIN:
                support.append(face["id"])
        seg["parallelFacesAtControlMidstation"]=support


def face_roles(row, holes, planes, curved):
    raw = row["rawFaces"]
    normals = np.array([unit(np.array(f["normal"])) for f in raw])
    origins = np.array([f["loops"][0]["vertices"][0] for f in raw])
    fingerprints = {frozenset(edge_keys(f["loops"][0])): f["id"] for f in raw}
    hole_walls = {fid for h in holes for fid in h["walls"]}
    plane_faces = {fid: p for p in planes for fid in p["faces"]}
    nearby = {p["nearestFace"]: p for p in planes if not p["faces"]}
    roles = {}
    for face in row["faces"]:
        fid = face["id"]
        if fid in hole_walls:
            roles[fid] = dict(kind="孔壁")
        elif fid in curved:
            roles[fid] = dict(kind="切割圆角面片")
        elif str(face["originPartId"])!=row["id"]:
            roles[fid] = dict(kind="切割局部面", source=face["originPartId"])
        elif fid in plane_faces:
            roles[fid] = dict(kind="平面修整", source=plane_faces[fid]["id"])
        else:
            key = frozenset(edge_keys(face["loops"][0]))
            p = np.array(face["loops"][0]["vertices"])
            same_normal = (normals @ unit(np.array(face["normal"]))) >= tol.PARALLEL_COS
            distances = np.max(abs(np.einsum("vfc,fc->vf",p[:,None,:]-origins,normals)),axis=0)
            matches = [raw[i]["id"] for i in np.flatnonzero(same_normal & (distances<=.1))]
            if key in fingerprints or matches:
                roles[fid] = dict(kind="原形边界",rawFaces=[fingerprints[key]] if key in fingerprints else matches)
            elif fid in nearby:
                roles[fid] = dict(kind="实际修整面，来源平面近邻", nearby=nearby[fid]["id"])
            else:
                # Intersecting cuts can shift a surviving boundary relative to the raw plane.
                # The measured outline, neighbours and original part identity describe it directly.
                keys=set(edge_keys(face["loops"][0]))
                adjacent=[g for g in row["faces"] if g["id"]!=fid and any(keys.intersection(edge_keys(l)) for l in g["loops"])]
                cut_adjacent=[g["id"] for g in adjacent if str(g["originPartId"])!=row["id"]]
                side_lengths=np.linalg.norm(np.roll(p,-1,axis=0)-p,axis=1)
                if len(p)==4 and cut_adjacent:
                    roles[fid]=dict(kind="切割邻接的残留板边", adjacentCutFaces=cut_adjacent,
                                    sideLengthsMm=side_lengths.tolist(), originPartId=face["originPartId"])
                else:
                    roles[fid] = dict(kind="最终局部边界，来源未关联")
    return roles


def contour_corners(row):
    if row["kind"]!="ContourPlate":
        return []
    n=row["native"]
    normal=np.array(n["planeNormal"])
    points=np.array(n["contourPoints"])
    result=[]
    for i,item in enumerate(n["contourFeatures"]):
        kind=item["chamferType"]
        if kind=="CHAMFER_NONE" or (kind!="CHAMFER_ARC_POINT" and item["x"]==item["y"]==0):
            continue
        vertex=points[i]
        va=points[i-1]-vertex
        vb=points[(i+1)%len(points)]-vertex
        a,b=unit(va),unit(vb)
        radius=item["x"]
        if kind=="CHAMFER_ARC_POINT":
            basis=np.stack([unit(va),unit(np.cross(normal,va))])
            center=vertex+np.linalg.solve(2*np.stack([va,vb])@basis.T,[va@va,vb@vb])@basis
            radius=np.linalg.norm(center-vertex)
            full_circle=all(c["chamferType"]==kind for c in n["contourFeatures"]) and max(abs(np.linalg.norm(points-center,axis=1)-radius))<=.1
            if full_circle and i>0:
                continue
            start=unit(points[i-1]-center)
            tangent=np.cross(normal,start)
            def phase(vector):
                return np.arctan2(vector@tangent,vector@start)%(2*np.pi)
            stop=phase(points[(i+1)%len(points)]-center)
            forwards=phase(vertex-center)<=stop
        elif kind=="CHAMFER_ROUNDING":
            center=vertex+unit(a+b)*radius/np.sin(np.radians(angle(a,b)/2))
        else:
            center=vertex
        matched=[]
        for f in row["faces"]:
            if str(f["originPartId"])!=row["id"] or abs(np.array(f["normal"])@normal)>.001:
                continue
            p=np.array(f["loops"][0]["vertices"])
            q=p-center
            projected=q-np.outer(q@normal,normal)
            if kind=="CHAMFER_LINE":
                start,end=a*item["x"],b*item["y"]
                v=unit(end-start)
                t=(projected-start)@v
                error=np.linalg.norm(projected-start-np.outer(t,v),axis=1)
                fits=max(error)<=.1 and min(t)>=-.1 and max(t)<=np.linalg.norm(end-start)+.1
            else:
                fits=max(abs(np.linalg.norm(projected,axis=1)-radius))<=.1
                if fits and kind=="CHAMFER_ARC_POINT" and not full_circle:
                    fits=(phase(projected.mean(axis=0))<=stop)==forwards
            if fits:
                matched.append(f["id"])
        result.append(dict(index=i, kind=kind, control=vertex.tolist(),
                           controls=list(range(len(points))) if kind=="CHAMFER_ARC_POINT" and full_circle else [i],
                           radiusMm=float(radius) if kind!="CHAMFER_LINE" else None,
                           dimensionsMm=[item["x"],item["y"]], faces=matched))
    return result


def explain(row):
    family,base,segments = base_form(row)
    local_segments(row,segments)
    faces = row["faces"]
    holes = openings(faces)
    planes = plane_cuts(row)
    through_walls = {w for h in holes if h["through"] for w in h["walls"]}
    features = []
    notes = []
    corners=contour_corners(row)
    for corner in corners:
        if not corner["faces"]:
            notes.append(f"轮廓控制点 {corner['index']} 的最终边界待定位")
    if corners:
        by_kind=Counter("直倒角" if c["kind"]=="CHAMFER_LINE" else f"R{fmt(c['radiusMm'])} 弧边" for c in corners if c["faces"])
        if by_kind:
            features.append("成品轮廓 "+"、".join(f"{name}×{count}" for name,count in by_kind.items()))
    for h in holes:
        rims=h["rims"]
        wall_sources={f["originPartId"] for f in faces if f["id"] in h["walls"]}
        h["wallSourceIds"]=sorted(wall_sources)
        if not h["through"]:
            notes.append("开口连通关系待核实 "+rims[0]["face"])
        if "圆形" in rims[0]["shape"]:
            controls=[cp for op in row["operations"] if op["id"] in wall_sources
                      for cp in (op.get("operativeGeometry") or {}).get("modelingContour") or []]
            if not any(cp["chamfer"]["Type"]["name"] in ("CHAMFER_ARC_POINT","CHAMFER_ROUNDING","CHAMFER_ARC") for cp in controls):
                notes.append("圆形孔口尚需核对圆弧来源 "+rims[0]["face"])
        features.append(rims[0]["shape"]+("通孔" if h["through"] else "开口")+"（"+"/".join(x["face"] for x in rims)+"）")
    for arc in row["arcs"]["features"]:
        if not set(arc["faceIds"])<=through_walls:
            features.append(f"外边界圆弧 R{fmt(arc['radiusMm'])}（{arc['faceIds'][0]} 至 {arc['faceIds'][-1]}）")
    short = []
    for chain in row["arcs"]["unresolved"]:
        if set(chain["faceIds"])<=through_walls:
            continue
        source = short_round(row,chain)
        if source:
            short.append(source)
            features.append(f"切割圆角局部保留，来源 R{fmt(source['radiusMm'])}（{'、'.join(source['faceMap'])}）")
        else:
            notes.append("局部曲面尚待解释 "+"/".join(chain["faceIds"]))
    for op in planes:
        if op["faces"]:
            features.append(("适配修整" if op["kind"]=="Fitting" else "平面切割")+"（"+"/".join(op["faces"])+ "）")
        else:
            features.append(f"实体边界 {op['nearestFace']}，邻近{'适配' if op['kind']=='Fitting' else '切割'}平面")
    cut_facts=[]
    curved=set(through_walls)
    for arc in row["arcs"]["features"]:
        curved.update(arc["faceIds"])
    for s in short:
        curved.update(s["faceMap"])
    for op in row["operations"]:
        if "operativeSolid" not in op:
            continue
        region=[f for f in faces if f["originPartId"]==op["id"]]
        other=[f for f in region if f["id"] not in curved]
        cut=dict(id=op["id"],profile=op["operativeGeometry"]["profile"],
                 faces=[f["id"] for f in region], remainingFaces=[f["id"] for f in other])
        if other:
            features.append("切割平面 "+"、".join(f["id"] for f in other))
        if not region:
            gap=separation(row["rawFaces"],op["operativeSolid"]["faces"])
            cut["separatingGapMm"]=gap
            if gap is not None:
                features.append(f"切割体与原始材料分离，投影净距 {fmt(gap)} mm")
            else:
                notes.append(f"操作 {op['id']} 的材料影响待核实")
        cut_facts.append(cut)
    roles=face_roles(row,holes,planes,curved)
    for fid,role in roles.items():
        if role["kind"]=="最终局部边界，来源未关联":
            notes.append(f"{fid} 实际局部面需解释")
        if role["kind"]=="切割邻接的残留板边":
            sides=role["sideLengthsMm"]
            features.append(f"{fid} 残留板边，长边 {fmt(max(sides))}、短边 {fmt(min(sides))} mm")
    groups=row["boltGroups"]
    for g in groups:
        targets=g["targets"]
        if int(row["id"]) not in [targets["partToBoltTo"],targets["partToBeBolted"],*targets["otherParts"]]:
            raise ValueError(f"Wrong bolt target {row['id']}")
    if groups:
        features.append(f"螺栓孔证据 {len(groups)} 组，合计 {sum(len(g['positions']) for g in groups)} 个组内孔位记录")
    biggest=max(faces,key=face_area)
    frame=row["frame"]
    x=unit(np.array(frame["axisX"]))
    z=unit(np.cross(x,frame["axisY"]))
    basis=np.array([x,np.cross(z,x),z])
    local=(vertices(faces)-frame["origin"])@basis.T
    ext=np.ptp(local,axis=0)
    # Axial extrema refer to material points on the final solid, including oblique ends.
    limits=[]
    if row["kind"]=="Beam":
        world=vertices(faces)
        for bound in (local[:,0].min(),local[:,0].max()):
            limits.append(np.unique(world[abs(local[:,0]-bound)<1e-7],axis=0).tolist())
    for op in planes:
        for fid in op["faces"] or [op["nearestFace"]]:
            face=next(f for f in faces if f["id"]==fid)
            normal=unit(np.array(face["normal"]))
            inclination=np.degrees(np.arccos(np.clip(abs(normal@x),0,1)))
            if row["kind"]=="Beam":
                features.append(f"{fid} 与垂直梁轴的截面夹角 {inclination:.2f}°")
    for cut in cut_facts:
        cut["planes"]=[]
        for fid in cut["remainingFaces"]:
            f=next(face for face in faces if face["id"]==fid)
            n=basis@unit(np.array(f["normal"]))
            cut["planes"].append(dict(face=fid,localNormal=n.tolist(),
                                      centerLocalMm=((np.mean(f["loops"][0]["vertices"],axis=0)-frame["origin"])@basis.T).tolist(),
                                      anglesToLocalPlanesDeg=np.degrees(np.arccos(np.clip(abs(n),0,1))).tolist()))
    details=dict(assembly=row["assembly"], part=row["part"], id=row["id"],guid=row["guid"],material=row["material"],
                 family=family, base=base, features=features, notes=notes,
                 largestFace=biggest["id"], outline=boundary_description(biggest), spanMm=ext.tolist(),
                 frame=frame, boundsLocalMm=[local.min(0).tolist(),local.max(0).tolist()], straightBeamAxialExtremeVertices=limits,
                 sourceSha256=row["sourceSha256"], native=row["native"], segments=segments, boltGroups=groups,
                 openings=holes, contourCorners=corners, exteriorAndHoleArcFits=row["arcs"]["features"], clippedRounds=short,
                 planarOperations=planes, booleanOperations=cut_facts, faceRoles=roles, finalFaces=faces)
    return details


def generate(batch, native_path, destination):
    audit=read(native_path)
    rows=[explain(row) for row in extract(batch,audit)]
    destination.mkdir(parents=True, exist_ok=True)
    details=destination/"实例几何证据.json"
    details.write_text(json.dumps(dict(batchId=audit["batchId"],units="mm",coordinateSpace="GLOBAL",
                                      parts=rows),ensure_ascii=False,separators=(",",":"),allow_nan=False),encoding="utf8")
    lines=["# T3 三个构件逐实例几何说明","",
           "按零件编号或实例 ID 搜索。尺寸单位为 mm。主体栏中的路径和轮廓参数来自原生建模，成品范围取自最终实体。",
           "最大面一栏给出该面外边界，弧面离散时点数包含弧上采样点。包围尺寸依零件局部 X、Y、Z 排列。面号在同一实例内有效。",
           "螺栓孔按组的目标实例和孔位记录列出。一个组内孔位记录代表一条来源证据，跨组重合及与实体通孔重合时不能相加计算加工孔数。",
           "详细证据含每个最终面的法向、每个边环的原始顶点、通孔两侧中心、圆弧起止边和原生轮廓控制点。",""]
    for assembly in sorted({r["assembly"] for r in rows}):
        members=sorted([r for r in rows if r["assembly"]==assembly],key=lambda r:(r["part"],r["id"]))
        lines.extend([f"## {assembly} · {len(members)} 件","","| 零件编号 | 实例 ID | 主体形状 | 实体包围尺寸及最大面 | 局部特征 |","|---|---|---|---|---|"])
        for r in members:
            extent=" × ".join(fmt(v) for v in r["spanMm"])
            feature="；".join(r["features"]+r["notes"]) or "主体外形见轮廓栏"
            lines.append(f"| {r['part']} | {r['id']} | {r['family']}，{r['base']} | {extent}，{r['largestFace']} {r['outline']} | {feature} |")
        lines.append("")
    (destination/"逐件几何说明.md").write_text("\n".join(lines),encoding="utf8")
    return rows


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch",type=Path)
    parser.add_argument("audit",type=Path)
    parser.add_argument("destination",type=Path)
    args=parser.parse_args()
    result=generate(args.batch,args.audit,args.destination)
    print(dict(Counter(r["assembly"] for r in result)))
    print("Unresolved local features:", [(r["id"],r["notes"]) for r in result if r["notes"]])



