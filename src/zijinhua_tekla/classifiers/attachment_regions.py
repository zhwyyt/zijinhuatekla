"""Finite face contact and relative section position for assembly attachments."""
from collections import defaultdict
from itertools import combinations

import numpy as np
from shapely.geometry import Polygon
from ..geometry_facts.sections import positions

from .. import tolerances as tol
from .native_section_trial import basis
from ..geometry_facts.contacts import face_cache, finite_contacts, edge_bearings
from ..spatial_features import _collect_appendage_clusters


def spatial_state(samples):
    if not samples:
        return "无完整主体同站"
    inside=any(s["areaMm2"]-s["outsideMm2"]>.01 for s in samples)
    outside=any(s["outsideMm2"]>.01 for s in samples)
    return "跨主体包络" if inside and outside else "主体外侧" if outside else "主体包络内"


def end_witnesses(core, hosts, axis):
    """Project a finite cut end onto an opposing finite host face; retain signed offsets."""
    options=[]
    for fid,n,rings,lo,hi in core:
        if abs(n@axis)<.9:
            continue
        uv=basis(n)
        origin=rings[0][0]
        def region(loops):
            out=Polygon()
            for ring in loops:
                out=out.symmetric_difference(Polygon((ring-origin)@uv))
            return out
        end=region(rings)
        for host,faces in hosts.items():
            for hid,m,other,low,high in faces:
                if n@m>-.98 or np.any(lo>high+10) or np.any(low>hi+10):
                    continue
                overlap=end.intersection(region(other))
                if overlap.area<=.01:
                    continue
                hull=overlap.convex_hull
                xyz=origin+np.array(hull.exterior.coords)@uv.T
                distances=((other[0][0]-xyz)@m)/(n@m)
                if max(abs(distances))>10:
                    continue
                xy=overlap.representative_point().coords[0]
                options.append(dict(host=host,faces=[fid,hid],overlapMm2=overlap.area,
                                    endFraction=overlap.area/end.area,point=(origin+uv@xy).tolist(),
                                    signedOffsetsMm=[float(min(distances)),float(max(distances))]))
    return sorted(options,key=lambda w:-w["overlapMm2"])


def attachment_clusters(members, edges):
    allowed=set(members)
    graph=defaultdict(set)
    for p,q in edges:
        if p in allowed and q in allowed:
            graph[p].add(q)
            graph[q].add(p)
    return _collect_appendage_clusters(allowed,graph)


def root_interfaces(pid, roots):
    for root in roots:
        side = int(pid > root["host"])
        for h in root["interfaces"]:
            yield dict(host=root["host"], faces=[h["faces"][side],h["faces"][1-side]],
                       overlapMm2=h["areaMm2"], signedOffsetsMm=h["signedOffsetsMm"],
                       point=h["point"], kind=h["kind"])


def profile_branch(part, axis_origin, body_axis, roots, state, end_roots=()):
    """Orient a lateral profile using the actual body interface and finished extents."""
    if state not in ("主体外侧", "跨主体包络") or part["family"] not in ("直型材", "整体 H 型钢"):
        return None
    extremes = part["straightBeamAxialExtremeVertices"]
    native = part["native"]
    axis = np.subtract(native["pathEnd"], native["pathStart"])
    axis /= np.linalg.norm(axis)
    if abs(axis @ body_axis) >= np.cos(np.radians(30)):
        return None
    ends = np.array([np.mean(points, axis=0) for points in extremes])
    normals = {f["id"]:f["normal"] for f in part["finalFaces"]}
    witnesses = sorted((h for h in root_interfaces(part["id"],roots)
                        if h["overlapMm2"]>0 and abs(np.dot(normals[h["faces"][0]],axis))>=.9),
                       key=lambda h:-h["overlapMm2"])
    joint_contacts = [h for r in roots for h in r["contacts"]]
    if len(end_roots)>1:
        return None
    joint = end_roots[0] if end_roots else None
    if joint:
        anchor = np.asarray(joint["point"])
    elif witnesses:
        anchor = np.asarray(witnesses[0]["point"])
    elif joint_contacts:
        anchor = np.mean([h["point"] for h in joint_contacts], axis=0)
    else:
        return None
    projections = (ends - anchor) @ axis
    near = int(np.argmin(abs(projections)))
    far = 1 - near
    # Both ends near the trunk can also describe a transverse tie through the body.
    radial = ends - axis_origin
    radii = np.linalg.norm(radial - np.outer(radial @ body_axis, body_axis), axis=1)
    if radii[far] <= radii[near] + .1:
        return None
    outward = axis * np.sign(projections[far] - projections[near])
    root_state = "根部成品几何接触" if joint_contacts else "根部端面投影邻近"
    if joint:
        root_state = "型材整端对向主体"
    return dict(core=part["id"],rootInterface=joint, direction=outward.tolist(), projectedLengthMm=abs(np.diff(projections)[0]),
                rootState=root_state, rootEndVertices=extremes[near], outerEndVertices=extremes[far],
                rootHosts=[joint["host"]] if joint else sorted({r["host"] for r in roots} | {w["host"] for w in witnesses}),
                endWitnesses=witnesses, members=[part["id"]], shared=[], contactNeighbors=[])


def group_branches(branches, parts, contacts, relations):
    """Keep individual branches and record plates actually touching both opposing sides."""
    touches = defaultdict(list)
    for pair, hits in contacts.items():
        for side, core in enumerate(pair):
            other = pair[1-side]
            if core not in branches or other in branches or other not in parts:
                continue
            branch = branches[core]
            normals = {f["id"]: np.asarray(f["normal"]) for f in parts[core]["finalFaces"]}
            start = np.asarray(branch["rootEndVertices"][0])
            fraction = np.mean([(h["point"]-start) @ branch["direction"] for h in hits]) / branch["projectedLengthMm"]
            face_normals = [normals[h["faces"][side]] for h in hits]
            touches[other].append((core, face_normals))
            panels = parts[other].get("localGeometry", {}).get("regions", [])
            transverse = (parts[other].get("family") in ("直板","轮廓板") and len(panels)==1
                          and panels[0].get("plateNormal") is not None and panels[0].get("broadFaceIds")
                          and abs(np.dot(panels[0]["plateNormal"], branch["direction"])) >= tol.PARALLEL_COS)
            lands = [n for n,h in zip(face_normals,hits)
                     if h.get("contactState") == "COPLANAR" and h["areaMm2"] > 0 and abs(n @ branch["direction"]) <= tol.PARALLEL_SIN]
            seated = transverse and any(abs(a @ b) <= tol.PARALLEL_SIN for a,b in combinations(lands,2))
            if seated or relations.get(pair) or (fraction >= .5 and len(hits) >= 2):
                branch["members"].append(other)
            else:
                branch["contactNeighbors"].append(other)
    shared = []
    for pid, entries in touches.items():
        if parts[pid]["family"] not in ("直板", "轮廓板"):
            continue
        cores = set()
        for index, (left, ln) in enumerate(entries):
            for right, rn in entries[index+1:]:
                a, b = branches[left], branches[right]
                if np.dot(a["direction"], b["direction"]) < np.cos(np.radians(5)):
                    continue
                if any(n@m < -np.cos(np.radians(5)) and abs(n@a["direction"]) < .1 for n in ln for m in rn):
                    cores.update((left, right))
        if cores:
            shared.append(dict(plate=pid, branches=sorted(cores)))
            for core in cores:
                branch = branches[core]
                branch["shared"].append(pid)
                for field in ("members", "contactNeighbors"):
                    if pid in branch[field]:
                        branch[field].remove(pid)
    return shared
