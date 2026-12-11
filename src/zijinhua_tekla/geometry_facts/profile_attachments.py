from collections import defaultdict
from itertools import combinations

import numpy as np

from .. import tolerances as tol
from .material_boundary import plate_panel


def profile_branch_position_facts(part, axis_origin, body_axis, roots, end_roots=()):
    """Measure candidate branch geometry from L2 and L3 facts."""
    if part.get("family") not in ("直型材", "整体 H 型钢"):
        return dict(state="NOT_APPLICABLE")
    local = part.get("localGeometry", {})
    planes = local.get("facePlanes")
    extremes = part.get("straightBeamAxialExtremeVertices")
    native = part.get("native", {})
    if (planes is None or extremes is None or not native.get("pathStart")
            or not native.get("pathEnd")):
        return dict(state="UNAVAILABLE", reason="缺少型材端点、轴线或局部面法向事实")
    axis = np.subtract(native["pathEnd"], native["pathStart"]).astype(float)
    axis_length = np.linalg.norm(axis)
    if axis_length <= 0:
        return dict(state="UNRESOLVED", reason="型材轴线长度为零")
    axis /= axis_length
    ends = np.array([np.mean(points, axis=0) for points in extremes])
    body_axis = np.asarray(body_axis)
    radial = ends - axis_origin
    radii = np.linalg.norm(radial - np.outer(radial @ body_axis, body_axis), axis=1)
    root_witnesses = []
    for root in roots:
        side = int(part["id"] > root["host"])
        for hit in root["interfaces"]:
            face_id = hit["faces"][side]
            face = planes.get(face_id)
            if face is None:
                continue
            root_witnesses.append(dict(host=root["host"], faces=[face_id, hit["faces"][1-side]],
                overlapMm2=hit["areaMm2"], signedOffsetsMm=hit["signedOffsetsMm"], point=hit["point"],
                kind=hit["kind"], axisAlignment=abs(float(np.dot(face["normal"], axis))),
                axisPositionMm=float(np.dot(hit["point"], axis))))
    root_witnesses.sort(key=lambda hit: -hit["overlapMm2"])
    contact_points = [hit["point"] for root in roots for hit in root["contacts"]]
    contact_anchor = np.mean(contact_points, axis=0) if contact_points else None
    return dict(state="READY", axis=axis.tolist(), bodyAxis=body_axis.tolist(),
                bodyAxisAlignment=abs(float(np.dot(axis, body_axis))), ends=ends.tolist(),
                endVertices=extremes,
                axisPositionsMm=(ends @ axis).tolist(), radialDistancesMm=radii.tolist(),
                rootWitnesses=root_witnesses, contactAnchor=contact_anchor.tolist() if contact_anchor is not None else None,
                contactAnchorAxisPositionMm=float(np.dot(contact_anchor, axis)) if contact_anchor is not None else None,
                contactRootHosts=sorted({root["host"] for root in roots if root["contacts"]}),
                rootHosts=sorted({root["host"] for root in roots}),
                endRoots=[dict(root, axisPositionMm=float(np.dot(root["point"], axis))) for root in end_roots])


def profile_plate_position(plate, core, dimensions, hits, side, tolerance_mm):
    """Measure plate position and H-profile contact faces from published facts."""
    plate_local = plate.get("localGeometry", {})
    core_local = core.get("localGeometry", {})
    plate_faces = plate_local.get("facePlanes")
    core_faces = core_local.get("facePlanes")
    vertices = plate_local.get("materialVertices")
    if plate_faces is None or core_faces is None or vertices is None:
        return dict(state="UNAVAILABLE", reason="缺少局部面与材料顶点事实，需重建单件几何")

    panel = plate_panel(plate)
    if panel is None:
        return dict(state="NO_PANEL_FACT")

    frame = core["frame"]
    axis_x = np.asarray(frame["axisX"], dtype=float)
    axis_x /= np.linalg.norm(axis_x)
    axis_y = np.asarray(frame["axisY"], dtype=float)
    axis_z = np.cross(axis_x, axis_y)
    axis_z /= np.linalg.norm(axis_z)
    axes = np.column_stack((axis_x, np.cross(axis_z, axis_x), axis_z))

    plate_normal = np.asarray(panel["plateNormal"])
    if abs(plate_normal @ axes[:, 0]) < tol.PARALLEL_COS:
        return dict(state="NOT_ALIGNED")

    height, width, web, flange = dimensions
    origin = np.asarray(frame["origin"])
    transverse = (np.asarray(vertices) - origin) @ axes[:, 2]
    overhang = float(max(abs(transverse)) - width / 2)
    web_faces, flange_faces = [], []
    for hit in hits:
        face_id = hit["faces"][side]
        face_normal = np.asarray(core_faces[face_id]["normal"]) @ axes
        _, y_offset, z_offset = (np.asarray(hit["point"]) - origin) @ axes
        if abs(face_normal[2]) >= tol.PARALLEL_COS and abs(abs(z_offset) - web / 2) <= tolerance_mm:
            web_faces.append(face_id)
        if abs(face_normal[1]) >= tol.PARALLEL_COS and abs(abs(y_offset) - (height / 2 - flange)) <= tolerance_mm:
            flange_faces.append(face_id)

    on_web_side = (transverse.min() >= web / 2 - tolerance_mm
                   or transverse.max() <= -web / 2 + tolerance_mm)
    return dict(state="READY", beyondFlangeMm=overhang, webFaces=web_faces,
                flangeFaces=flange_faces, onWebSide=bool(on_web_side))


def branch_contact_facts(branches, parts, contacts):
    """Measure each contact in the branch frame and compare two branches on a plate."""
    touches = defaultdict(list)
    rows, opposed, missing = [], [], {}
    for pair, hits in contacts.items():
        for side, core in enumerate(pair):
            other = pair[1-side]
            if core not in branches or other in branches or other not in parts or not hits:
                continue
            branch = branches[core]
            planes = parts[core].get("localGeometry", {}).get("facePlanes", {})
            ids = [hit["faces"][side] for hit in hits]
            if any(fid not in planes for fid in ids):
                missing.setdefault(core, {})[other] = "缺少分支接触面的 L2 法向，需重建单件几何"
                continue
            direction = branch["direction"]
            normals = [np.asarray(planes[fid]["normal"]) for fid in ids]
            start = np.asarray(branch["rootEndVertices"][0])
            fraction = np.mean([(hit["point"]-start) @ direction for hit in hits]) / branch["projectedLengthMm"]
            regions = parts[other].get("localGeometry", {}).get("regions", [])
            plate = parts[other].get("family") in ("直板", "轮廓板")
            transverse = bool(plate and len(regions)==1 and regions[0].get("broadFaceIds")
                              and regions[0].get("plateNormal") is not None
                              and abs(np.dot(regions[0]["plateNormal"], direction)) >= tol.PARALLEL_COS)
            lands = [n for n,h in zip(normals,hits) if h.get("contactState")=="COPLANAR"
                     and h["areaMm2"]>0 and abs(n @ direction)<=tol.PARALLEL_SIN]
            rows.append(dict(core=core, other=other, pair=list(pair), faceIds=ids,
                             axialFraction=float(fraction), transverse=transverse,
                             perpendicularLands=any(abs(a @ b)<=tol.PARALLEL_SIN for a,b in combinations(lands,2))))
            if plate:
                touches[other].append((core, normals))
    for plate, entries in touches.items():
        cores = set()
        for (left, ln), (right, rn) in combinations(entries, 2):
            direction = branches[left]["direction"]
            if np.dot(direction, branches[right]["direction"]) < np.cos(np.radians(tol.NEAR_DEG_5)):
                continue
            if any(n@m < -np.cos(np.radians(tol.NEAR_DEG_5)) and abs(n@direction)<tol.PERP_COS_6 for n in ln for m in rn):
                cores.update((left,right))
        if cores:
            opposed.append(dict(plate=plate,branches=sorted(cores)))
    return dict(contacts=rows, opposed=opposed, missing=missing)


def bolt_positions_at_profile_end(branch, rows):
    root = branch.get("rootInterface")
    if not root:
        return {}
    if "extendedGap" not in root:
        return dict(issue="缺少型材整端间隙状态，需重建跨件关系")
    anchor = np.asarray(root["point"])
    bolts = {}
    for member in branch["members"]:
        for edge in rows[member]["externalRelations"]:
            for witness in edge.get("boltWitnesses", []):
                if witness["points"]:
                    distance = float(max((np.asarray(witness["points"])-anchor) @ branch["direction"]))
                    bolt = witness["id"]
                    bolts[bolt] = max(distance, bolts.get(bolt, distance))
    return dict(bolts=[dict(id=bolt,outerHalf=bool(distance>=branch["projectedLengthMm"]/2),
                            axialPositionMm=distance) for bolt,distance in sorted(bolts.items())],
                extendedGap=bool(root["extendedGap"]))


def component_root_facts(geometry, members, witnesses, points, body_axis):
    """Locate the external interface against finite root faces of this connected component."""
    if body_axis is None:
        return dict(issue="旧快照缺少主体轴，请提供同批 --sections")
    if not points:
        return dict(issue="外端连接有记录，承接位置待定位")
    roots = []
    for p in members:
        local = geometry[p].get("localGeometry", {})
        for hit in witnesses[p]:
            # A square-cut plate on an inclined wall meets it along one edge: a coplanar line.
            line = hit["overlapMm2"]<=0 and hit.get("lengthMm",0)>0 and hit.get("contactState")=="COPLANAR"
            if hit["overlapMm2"]<=0 and not line:
                continue
            face = local.get("facePlanes", {}).get(hit["faces"][0])
            if face is None:
                return dict(issue=f"{p} 缺少根部接触面法向，需重建单件几何")
            n = np.asarray(face["normal"])
            if line:
                # The plate end must face the wall; a side face grazing it at a corner is no root.
                host_face = geometry.get(hit["host"], {}).get("localGeometry", {}).get("facePlanes", {}).get(hit["faces"][1])
                if host_face is None or n @ np.asarray(host_face["normal"]) > -tol.OPPOSED_COS_20:
                    continue
            if abs(n@body_axis)>=tol.ALIGNED_COS_30:
                continue
            if not local.get("materialVertices"):
                return dict(issue=f"{p} 缺少根部实材顶点，需重建单件几何")
            anchor, outward = np.asarray(hit["point"]), -n
            reach = float(max((local["materialVertices"]-anchor)@outward))
            offset = np.median(points-anchor,axis=0)@outward
            if reach <= tol.SNAP_MM or offset < reach/2:
                continue
            if geometry[p]["family"] in ("直板","轮廓板"):
                panel = plate_panel(geometry[p])
                if panel is None:
                    return dict(issue=f"{p} 缺少板段宽面事实，需重建单件几何")
                if abs(n @ panel["plateNormal"]) > tol.ALIGNED_COS_20:
                    continue
            roots.append(dict(hit,member=p,direction=outward.tolist(),reachMm=reach))
    if not roots or any(np.dot(a["direction"],b["direction"])<-tol.PERP_COS_6 for a,b in combinations(roots,2)):
        return dict(roots=roots,lateral=False)
    offset = np.median(points,axis=0)-np.median([r["point"] for r in roots],axis=0)
    directions = np.asarray([r["direction"] for r in roots])
    axis = np.asarray(max(roots,key=lambda r:(r["overlapMm2"],r.get("lengthMm",0)))["direction"])
    if np.min(directions@axis)<tol.ALIGNED_COS_26:
        horizontal = offset-np.dot(offset,body_axis)*np.asarray(body_axis)
        if np.linalg.norm(horizontal)>0:
            axis=horizontal/np.linalg.norm(horizontal)
    lateral = bool(offset@axis > abs(offset@body_axis) and np.min(directions@axis)>0)
    return dict(roots=roots,lateral=lateral,direction=axis.tolist())


def web_contact_facts(web, flange, contacts, web_id, flange_id):
    pair = tuple(sorted((web_id, flange_id)))
    web_side = pair.index(web_id)
    geometry_pair = (web, flange) if web_side == 0 else (flange, web)
    measured = []
    for hit in contacts.get(pair, []):
        areas, alignment = [], []
        for part, face_id in zip(geometry_pair,hit["faces"]):
            face = part["localGeometry"].get("facePlanes",{}).get(face_id)
            if not face:
                measured.append(dict(faces=hit["faces"], issue="缺少接触面法向，需重建单件几何"))
                break
            alignment.append(abs(float(np.dot(face["normal"],plate_panel(part)["plateNormal"]))))
            area = part.get("faceAreaFacts",{}).get("faces",{}).get(face_id,{})
            areas.append(area.get("areaMm2") if area.get("state")=="READY" else None)
        else:
            if alignment[web_side]>tol.PERP_COS_6 or alignment[1-web_side]<tol.ALIGNED_COS_8:
                continue
            if None in areas:
                measured.append(dict(faces=hit["faces"],issue="缺少单件有限面净面积事实，需重建单件几何"))
            else:
                measured.append(dict(faces=hit["faces"],coverage=hit["areaMm2"]/min(areas)
                                     if min(areas)>0 else 0))
    return measured


def component_section_facts(geometry, members, contacts, axis):
    """Measure supported three-plate layouts and the total material extent along the branch."""
    points, normals = {}, {}
    for p in members:
        local = geometry[p].get("localGeometry", {})
        if not local.get("materialVertices"):
            return dict(issue=f"{p} 缺少实材顶点，需重建单件几何")
        points[p] = np.asarray(local["materialVertices"])
        if geometry[p]["family"] in ("直板","轮廓板") and plate_panel(geometry[p]):
            normals[p] = np.asarray(plate_panel(geometry[p])["plateNormal"])
    projections = [pts@axis for pts in points.values()]
    span = float(max(v.max() for v in projections)-min(v.min() for v in projections))
    layouts = []
    for a,b in combinations(sorted(normals),2):
        n = normals[a]
        if abs(n@normals[b])<tol.ALIGNED_COS_5:
            continue
        for web in sorted(normals.keys()-{a,b}):
            wn = normals[web]
            longitudinal = np.cross(wn,n)
            if abs(wn@n)>tol.PERP_COS_5 or abs(longitudinal@axis)<tol.ALIGNED_COS_46:
                continue
            levels = points[web]@n
            mid = (levels.min()+levels.max())/2
            sides = [np.mean(points[p]@n)-mid for p in (a,b)]
            if sides[0]*sides[1]>=0:
                continue
            intervals = [points[p]@longitudinal for p in (a,b,web)]
            overlap = min(v.max() for v in intervals)-max(v.min() for v in intervals)
            lengths = [np.ptp(v) for v in intervals]
            if overlap<tol.WEB_OVERLAP_RATIO*max(lengths[2],min(lengths[:2])):
                continue
            layouts.append(dict(web=web,flanges=[a,b],overlapMm=float(overlap),
                                contacts=[web_contact_facts(geometry[web],geometry[p],contacts,web,p)
                                          for p in (a,b)]))
    return dict(spanMm=span, layouts=layouts)


def coplanar_plates(geometry, web, candidates):
    """Candidates whose plate lies in the plane of `web` (same normal, offset within COPLANAR_MM)."""
    reference = plate_panel(geometry[web])
    if reference is None:
        return []
    normal = np.asarray(reference["plateNormal"], float)
    level = float(np.median(np.asarray(geometry[web]["localGeometry"]["materialVertices"]) @ normal))
    found = []
    for pid in candidates:
        panel = plate_panel(geometry[pid]) if geometry[pid]["family"] in ("直板", "轮廓板") else None
        if panel is None or abs(np.asarray(panel["plateNormal"]) @ normal) < tol.PARALLEL_COS:
            continue
        offset = float(np.median(np.asarray(geometry[pid]["localGeometry"]["materialVertices"]) @ normal)) - level
        if abs(offset) <= tol.COPLANAR_MM:
            found.append(pid)
    return found
