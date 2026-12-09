"""Instance and assembly relations from same-batch finite material, in global mm."""
from collections import defaultdict
from hashlib import sha256
import json

import numpy as np
from shapely.geometry import LineString, MultiPoint, Polygon
from shapely.errors import ShapelyError

from .. import tolerances as tol
from .contacts import _region, edge_bearings, face_cache, finite_contacts
from .sections import basis
from .bolt_interfaces import bolt_relations, bolt_stack_measurements
from .installed_eye import installed_eye_contours
from .material_boundary import plate_data
from .profile_end_interfaces import end_interfaces


from .segment_contacts import directed_bearings, face_regions, patch_regions, segment_surfaces


SCHEMA = "partRelations.v9"


def horizontal_edge_lands(pair, hits, parts):
    """Locate a horizontal edge face of one plate bearing on the broad face of another."""
    panels = []
    for pid in pair:
        regions = parts[pid]["localGeometry"].get("regions", [])
        if len(regions) != 1 or not regions[0].get("broadFaceIds"):
            return []
        panels.append(regions[0])
    lands = []
    for hit in hits:
        if hit.get("contactState") != "COPLANAR" or not hit.get("areaMm2"):
            continue
        for side, pid in enumerate(pair):
            other = pair[1-side]
            face, broad = hit["faces"][side], hit["faces"][1-side]
            if broad not in panels[1-side]["broadFaceIds"] or not any(
                    face in edges for edges in (panels[side].get("opposedEdgeFaceIds") or [])):
                continue
            normal = parts[pid]["localGeometry"]["facePlanes"].get(face, {}).get("normal")
            mate = parts[other]["localGeometry"]["facePlanes"].get(broad, {}).get("normal")
            if normal is None or mate is None:
                continue
            if normal[2] >= tol.PARALLEL_COS and mate[2] <= -tol.PARALLEL_COS:
                level = "UP"
            elif normal[2] <= -tol.PARALLEL_COS and mate[2] >= tol.PARALLEL_COS:
                level = "DOWN"
            else:
                continue
            lands.append(dict(part=pid, edgeFace=face, other=other, broadFace=broad, level=level))
    return lands


def single_host_edge_overhangs(parts, targets, cache, edges):
    """Measure a strip spanning the outer edge of one supporting finite face."""
    strips = {}
    for pid in targets:
        regions = parts[pid].get("localGeometry", {}).get("regions", [])
        if len(regions) != 1 or parts[pid].get("family") not in ("直板", "轮廓板"):
            continue
        panel = regions[0]
        if panel.get("thicknessMm") and panel.get("broadFaceIds"):
            strips[pid] = panel

    supports = defaultdict(list)
    for (p,q),edge in edges.items():
        for strip,host,side in ((p,q,0),(q,p,1)):
            if strip not in strips:
                continue
            panel = strips[strip]
            for hit in edge["contacts"]:
                fid,hid = hit["faces"][side],hit["faces"][1-side]
                if fid in panel["broadFaceIds"] and hit["areaMm2"] > 0:
                    supports[strip].append((host,fid,hid,hit))

    results = []
    for strip, hits in sorted(supports.items()):
        if len({(host,fid,hid) for host,fid,hid,_ in hits}) != 1:
            continue
        host,fid,hid,_ = hits[0]
        owner = parts[strip].get("assemblyId")
        if owner is None or owner != parts[host].get("assemblyId"):
            continue
        panel = strips[strip]
        face = next(f for f in cache[strip] if f[0]==fid)
        opposite = next(f for f in cache[host] if f[0]==hid)
        origin,uv = face[2][0][0],basis(face[1])
        footprint = _region(face[2],origin,uv)
        interior = footprint.buffer(-tol.COPLANAR_MM)
        host_land = _region(opposite[2],origin,uv)
        outlines = [list(p.exterior.coords) for p in getattr(host_land, "geoms", [host_land])]
        witnesses = []
        for a,b in (edge for ring in outlines for edge in zip(ring,ring[1:])):
            delta = np.subtract(b,a)
            length = np.linalg.norm(delta)
            if length == 0:
                continue
            # Eroding the strip excludes a flush edge, tangency and marginal overruns.
            covered = LineString([a,b]).intersection(interior)
            for _,_,_,hit in hits:
                if hit["contactState"] != "COPLANAR":
                    continue
                patch = LineString((np.asarray(hit["boundary"])-origin) @ uv)
                run = covered.intersection(patch.buffer(tol.COPLANAR_MM))
                for segment in getattr(run, "geoms", [run]):
                    if segment.geom_type != "LineString" or segment.is_empty:
                        continue
                    ends = np.asarray(segment.coords)[[0,-1]]
                    witnesses.append(dict(strip=strip, host=host, rootFace=fid, hostFace=hid,
                        regionId=panel["regionId"], rootLengthMm=segment.length,
                        rootEndpoints=(origin+ends @ uv.T).tolist(), signedOffsetsMm=hit["signedOffsetsMm"]))
        results.extend(witnesses)
    return results


def opening_fit(faces, main):
    for opening in main.get("openings", []):
        if not opening["through"]:
            continue
        vertices = np.concatenate([ring for _,_,rings,_,_ in faces for ring in rings])
        rims=opening["rims"]
        face=next(f for f in main["finalFaces"] if f["id"]==rims[0]["face"])
        normal=np.array(face["normal"])
        origin=np.array(rims[0]["center"])
        uv=basis(normal)
        footprint=MultiPoint((vertices-origin)@uv).convex_hull
        depth=sorted([0.,(np.array(rims[1]["center"])-origin)@normal])
        material=(vertices-origin)@normal
        # Test depth overlap independently of face flushness, retaining any
        # protrusion as a measured fact about the insert.
        if not depth[0] < (material.min()+material.max())/2 < depth[1]:
            continue
        for rim in rims:
            f=next(f for f in main["finalFaces"] if f["id"]==rim["face"])
            l=next(l for l in f["loops"] if l["id"]==rim["loop"])
            if not Polygon((np.array(l["vertices"])-origin)@uv).covers(footprint):
                break
        else:
            return dict(kind="INSIDE_OPENING", rims=rims,
                        depthRangeMm=depth,partDepthRangeMm=[float(material.min()),float(material.max())],
                        protrusionMm=float(max(0,depth[0]-material.min(),material.max()-depth[1])))
    return None


def stacked_faces(left, right, normal, host_normal):
    if normal is None or host_normal is None or abs(normal @ host_normal) < tol.PARALLEL_COS:
        return None
    uv = basis(normal)
    for fid, n, rings, _, _ in left:
        if len(rings) != 1 or abs(normal @ n) < tol.PARALLEL_COS:
            continue
        a = rings[0]
        for gid, m, others, _, _ in right:
            if len(others) != 1 or n @ m > -tol.PARALLEL_COS:
                continue
            b = others[0]
            if max(abs((b-a[0]) @ normal)) > .1:
                continue
            area = Polygon((a-a[0]) @ uv).intersection(Polygon((b-a[0]) @ uv)).area
            if area > .01:
                return dict(kind="STACKED_FACES", faceIds=[fid, gid], overlapAreaMm2=area)
    return None


def build_relations(parts, targets, welds, bolt_groups=(), context_ids=(), lifting_template=None):
    cache, bounds, regions, surfaces, planes = {}, {}, {}, {}, {}
    for pid, part in parts.items():
        fs = face_cache(part)
        if not fs:
            continue
        cache[pid] = fs
        bounds[pid] = (np.min([f[3] for f in fs],axis=0), np.max([f[4] for f in fs],axis=0))
        regions[pid] = face_regions(part)
        surfaces[pid] = segment_surfaces(fs, regions[pid])
        planes[pid] = {fid:(rings[0][0],n) for fid,n,rings,_,_ in fs}

    plate_normals = {}
    pair_facts = []
    for pid in targets & bounds.keys():
        normals = [r["plateNormal"] for r in parts[pid].get("localGeometry", {}).get("regions", [])
                   if r.get("plateNormal") is not None]
        if len(normals) == 1:
            plate_normals[pid] = np.asarray(normals[0])
    gap = tol.CONTACT_GAP_MM
    active, edges, assembly_pairs, issues = [], {}, defaultdict(list), []
    for b in sorted(bounds, key=lambda i:(bounds[i][0][0],i)):
        low, high = bounds[b]
        active = [a for a in active if bounds[a][1][0]+gap >= low[0]]
        for a in active:
            if a not in targets and b not in targets:
                continue
            if np.any(bounds[a][0]>high+gap) or np.any(bounds[a][1]<low-gap):
                continue
            p,q = sorted((a,b))
            if (p in targets and q in targets and parts[p].get("assemblyId") is not None
                    and parts[p]["assemblyId"] == parts[q].get("assemblyId")):
                for pid, host in ((p,q), (q,p)):
                    try:
                        fit = opening_fit(cache[pid], parts[host])
                        stacked = stacked_faces(cache[pid], cache[host], plate_normals.get(pid), plate_normals.get(host))
                        pair_facts.extend(dict(part=pid, host=host, **fact) for fact in (fit, stacked) if fact)
                    except (ValueError, ShapelyError) as error:
                        issues.append(dict(parts=[pid,host], reason=f"孔口或叠层测量失败：{error}"))
            try:
                hits = finite_contacts(cache[p],cache[q])
                if not hits:
                    hits = edge_bearings(cache[p],cache[q])
                bearings = (directed_bearings(surfaces[p],surfaces[q],0)
                            + directed_bearings(surfaces[q],surfaces[p],1))
            except ValueError as error:
                issues.append(dict(parts=[p,q],reason=str(error)))
                continue
            if not hits and not bearings:
                continue
            for hit in hits:
                points = np.asarray(hit["boundary"])
                hit["regionIds"] = []
                for pid,fid in zip((p,q),hit["faces"]):
                    origin,normal = planes[pid][fid]
                    projected = points - ((points-origin) @ normal)[:,None]*normal
                    hit["regionIds"].append(patch_regions(regions[pid].get(fid,[]),projected,hit["areaMm2"] > 0))
            owners = [parts[i].get("assemblyId") for i in (p,q)]
            scope = ("OWNER_UNKNOWN" if None in owners else
                     "WITHIN_ASSEMBLY" if owners[0]==owners[1] else "BETWEEN_ASSEMBLIES")
            edges[p,q] = dict(parts=[p,q],assemblyIds=owners,scope=scope,contacts=hits,edgeSupports=bearings)
            if scope == "BETWEEN_ASSEMBLIES":
                assembly_pairs[tuple(sorted(owners))].append([p,q])
        active.append(b)

    declarations = []
    for w in welds:
        ids = [(w.get(k,{}).get("value") or {}).get("id") for k in ("mainObject","secondaryObject")]
        pair = [str(i) if i is not None else None for i in ids]
        state = "MISSING_GEOMETRY"
        if all(i in bounds for i in pair):
            a,b = pair
            if a not in targets and b not in targets:
                state = "OUTSIDE_TARGET_SCOPE"
            elif tuple(sorted(pair)) in edges:
                state = "PAIR_HAS_GEOMETRY"
            elif np.any(bounds[a][0]>bounds[b][1]+gap) or np.any(bounds[b][0]>bounds[a][1]+gap):
                state = "SEPARATED_BOUNDS"
            else:
                state = "NO_FINITE_WITNESS"
        declarations.append(dict(id=w["identity"]["id"],parts=pair,state=state,
                                 positionStatus="UNVERIFIED",coordinateSpace=w.get("geometryCoordinateSpace"),
                                 source=f"connections.json#welds/{w['identity']['id']}"))
    ends = end_interfaces(parts,targets,cache,bounds,bolt_groups,issues)
    located_bolts = [b for b in bolt_relations(bolt_groups, {i:parts[i] for i in bounds})
                     if targets.intersection(b["parts"])]
    bolt_records = {str(group.get("identity", {}).get("id", group.get("id"))): group
                    for group in bolt_groups}
    for pid in context_ids:
        for group in parts[str(pid)].get("boltGroupRecords", []):
            bolt_records.setdefault(str(group["id"]), group)
    lifting_eye_facts = {}
    if lifting_template:
        neighbours = [bounds[pid] for pid in bounds]
        for pid in targets & parts.keys():
            plate = plate_data(parts[pid])
            if plate is None:
                lifting_eye_facts[pid] = dict(state="UNAVAILABLE", reason="板段轮廓或材料范围缺失")
                continue
            contacts = []
            for pair, edge in edges.items():
                if pid not in pair:
                    continue
                side = pair.index(pid)
                contacts.extend((pair[1-side], hit["faces"][side], hit["faces"][1-side], hit)
                                for hit in edge["contacts"] if hit["contactState"] == "COPLANAR")
            lifting_eye_facts[pid] = installed_eye_contours(
                plate, contacts, lifting_template, (bounds[p] for p in bounds if p != pid))
    return dict(schema=SCHEMA,platePairFacts=pair_facts,singleHostEdgeOverhangs=single_host_edge_overhangs(parts,targets,cache,edges),
                boltStackFacts=bolt_stack_measurements(bolt_records.values()),
                liftingEyeFacts=lifting_eye_facts,
                boltRelations=located_bolts,profileEndInterfaces=ends,profileEndSearchMm=tol.PROFILE_END_SEARCH_MM,gapLimitMm=gap,relations=[edges[k] for k in sorted(edges)],
                assemblyRelations=[dict(assemblyIds=list(k),partPairs=sorted(v)) for k,v in sorted(assembly_pairs.items())],
                weldDeclarations=declarations,unavailableParts=sorted(parts.keys()-bounds.keys()),issues=issues)


def relation_issues(graph, ids):
    """Keep diagnostics for either endpoint, including failed single-part measurements."""
    issues = [issue for issue in graph.get("issues", [])
              if issue.get("part") in ids or ids.intersection(issue.get("parts", []))]
    return issues + [dict(part=pid, reason="实例缺少可用于跨件关系的有限面")
                     for pid in graph.get("unavailableParts", []) if pid in ids]


def export_relations(batch, geometry_file, out, lifting_template_file=None):
    manifest_raw = (batch/"manifest.json").read_bytes()
    manifest = json.loads(manifest_raw)
    geometry_raw = geometry_file.read_bytes()
    geometry = json.loads(geometry_raw)
    if geometry["batchId"] != manifest["batchId"] or geometry.get("coordinateSpace") != "GLOBAL" or geometry.get("units") != "mm":
        raise ValueError("几何批次、坐标空间或单位不符")
    hashes = {f["path"]:f["sha256"] for f in manifest["files"]}
    connection_raw = (batch/"connections.json").read_bytes()
    if sha256(connection_raw).hexdigest()!=hashes["connections.json"]:
        raise ValueError("连接声明摘要不符")
    target = {str(p["id"]) for p in manifest["parts"] if p["scopeRole"]=="TARGET"}
    rows = geometry["parts"]+geometry.get("unavailableParts",[])
    if {p["id"] for p in rows}!=target or "contextParts" not in geometry:
        raise ValueError("目标或上下文几何清单缺失，请重跑单件几何")
    rows = rows+geometry["contextParts"]
    parts = {p["id"]:p for p in rows}
    if (len(parts)!=len(rows) or set(parts)!={str(p["id"]) for p in manifest["parts"]}
            or any(p["sourceSha256"]!=hashes.get(f"parts/{i}.json") for i,p in parts.items())):
        raise ValueError("两侧实例或几何来源不符")
    connections = json.loads(connection_raw)
    template = json.loads(lifting_template_file.read_bytes()) if lifting_template_file else None
    result = build_relations(parts,target,connections["welds"],connections["boltGroups"],
                             (p["id"] for p in geometry["contextParts"]), template)
    result.update(batchId=geometry["batchId"],geometrySha256=sha256(geometry_raw).hexdigest(),
                  manifestSha256=sha256(manifest_raw).hexdigest(),targetCount=len(target),
                  contextCount=len(parts)-len(target),
                  liftingTemplateSha256=(sha256(lifting_template_file.read_bytes()).hexdigest()
                                         if lifting_template_file else None))
    out.parent.mkdir(parents=True,exist_ok=True)
    out.write_text(json.dumps(result,ensure_ascii=False,allow_nan=False),encoding="utf8")
    return result


def load_relations(path, geometry_file, batch):
    data = json.loads(path.read_bytes())
    if data.get("schema") != SCHEMA:
        raise ValueError("跨件关系缺少当前工程容差判定，请从同批几何重新生成")
    if (data["geometrySha256"]!=sha256(geometry_file.read_bytes()).hexdigest()
            or data["manifestSha256"]!=sha256((batch/"manifest.json").read_bytes()).hexdigest()):
        raise ValueError("跨件关系与几何批次不一致")
    return data
