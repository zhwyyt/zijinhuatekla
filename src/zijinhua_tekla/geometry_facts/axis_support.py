"""Trace assembly-axis hypotheses to finite geometry and spatial connection evidence."""
from collections import defaultdict
from itertools import product

import numpy as np

from .directions import _interval_union
from .instance_geometry_facts import COS, unit
from .. import tolerances as tol


def shared(a, b):
    low, high = max(a[0], b[0]), min(a[1], b[1])
    return [low, high] if high > low else None


def coverage(intervals):
    return sum(b-a for a,b in _interval_union(intervals))


def contour_edges(part, direction):
    """The direction of a local edge only supports its own finite extent."""
    normal = unit(part["native"]["planeNormal"])
    edges = []
    for face in part["finalFaces"]:
        if abs(unit(face["normal"]) @ normal) < COS:
            continue
        loops = [np.array(loop["vertices"]) for loop in face["loops"]]
        def area(p):
            q = p-p[0]
            return np.linalg.norm(np.cross(q, np.roll(q,-1,axis=0)).sum(axis=0))
        p = max(loops,key=area)
        for index, (a,b) in enumerate(zip(p,np.roll(p,-1,axis=0))):
            if np.linalg.norm(b-a)>tol.SNAP_MM and abs(unit(b-a)@direction)>=COS:
                edges.append(dict(face=face["id"], edgeIndex=index, ends=[a.tolist(),b.tolist()]))
    return edges


def opposing_boundaries(part, edge, reference_axis):
    """Check for a single opposite straight boundary across the same finite run."""
    face=next(f for f in part["finalFaces"] if f["id"]==edge["face"])
    ring=max((np.array(l["vertices"]) for l in face["loops"]),key=lambda p:
             np.linalg.norm(np.cross(p-p[0],np.roll(p-p[0],-1,axis=0)).sum(axis=0)))
    normal=unit(face["normal"])
    axis=np.asarray(reference_axis)
    if abs(normal@axis)>tol.PARALLEL_SIN:
        return []
    axis=unit(axis-normal*(normal@axis))
    lateral=unit(np.cross(normal,axis))
    # Use the chosen edge's own origin to avoid georeferenced coordinate error.
    start,end=np.asarray(edge["ends"])
    length=(end-start)@axis
    if abs(length)<=tol.SNAP_MM or abs(unit(end-start)@axis)>=COS:
        return []
    if length<0:
        start,end=end,start
        length=-length
    across=(end-start)@lateral
    matches=[]
    for i,(p,q) in enumerate(zip(ring,np.roll(ring,-1,axis=0))):
        if np.linalg.norm(q-p)<=tol.SNAP_MM or abs(unit(q-p)@axis)<COS:
            continue
        x,y=(p-start)@axis,(q-start)@axis
        if min(x,y)>tol.SNAP_MM or max(x,y)<length-tol.SNAP_MM:
            continue
        offsets=[(p+(q-p)*(t-x)/(y-x)-start)@lateral for t in (0,length)]
        gaps=[offsets[0],offsets[1]-across]
        if gaps[0]*gaps[1]<=0:
            continue
        matches.append(dict(face=face["id"],slopeEdge=edge["edgeIndex"],oppositeEdge=i,
                            slopeEnds=edge["ends"],oppositeEnds=[p.tolist(),q.tolist()],
                            runMm=float(length),depthAtEndsMm=[float(abs(v)) for v in gaps]))
    return matches


def group_support(group, origin, parts, regions, links):
    if "curvedPathId" in group:
        pid = group["curvedPathId"]
        path = parts[pid]["sectionShell"]["curvedPath"]
        if path["state"] != "CONTINUOUS":
            raise ValueError(f"{pid} 沿弧实材连续证据缺失")
        component = dict(candidateIds=[], partIds=[pid], prioritySupportMm=path["supportMm"])
        return dict(groupId=group["groupId"], direction=group["direction"], curvedPathId=pid,
                    members={}, components=[component])
    axis = np.asarray(group["direction"])
    members, by_part = {}, defaultdict(list)
    for m in group["members"]:
        pid, rid = m["parentPartId"], m["regionId"]
        cid = m["candidateId"]
        edges = []
        spans = [m["interval"]]
        if m["source"]=="轮廓直边":
            edges = contour_edges(parts[pid],m["direction"])
            spans = _interval_union([sorted((np.asarray(e["ends"])-origin)@axis) for e in edges])
        members[cid] = dict(partId=pid, regionId=rid, position=m["position"], source=m["source"],
                            spans=spans, projectedInterval=m["interval"], edges=edges)
        by_part[pid].append(cid)

    graph = defaultdict(set)
    joints = []
    for link in links:
        p,q = link["parts"]
        if p not in by_part or q not in by_part:
            continue
        for a,b in product(by_part[p],by_part[q]):
            first,second=members[a],members[b]
            matches=[]
            for witness in link["witnesses"]:
                if witness["faces"] and any(fid not in regions[m["regionId"]]["finalFaceIds"]
                        for fid,m in zip(witness["faces"],(first,second))):
                    continue
                points=np.asarray(witness["points"])
                # In a folded part a common side face can span more than one panel.
                # Clip the witness line to the same halfspaces as the finite region.
                start,end=points[0],points[-1]
                lo,hi=0.,1.
                for m in (first,second):
                    for plane in regions[m["regionId"]].get("sectionPlanes",[]):
                        h=(start-plane["point"])@plane["inward"]+tol.SNAP_MM
                        rate=(end-start)@plane["inward"]
                        if abs(rate)<1e-12:
                            if h<0:
                                hi=-1.
                        elif rate>0:
                            lo=max(lo,-h/rate)
                        else:
                            hi=min(hi,-h/rate)
                if lo<=hi:
                    projected=(start+np.outer([lo,hi],end-start)-origin)@axis
                    wlow,whigh=sorted(projected)
                    if any(max(x[0],y[0],wlow)<=min(x[1],y[1],whigh)+tol.SNAP_MM
                           for x,y in product(first["spans"],second["spans"])):
                        matches.append([float(wlow),float(whigh)])
            if not matches:
                continue
            overlap=[s for x,y in product(first["spans"],second["spans"]) if (s:=shared(x,y))]
            normals=[regions[m["regionId"]]["plateNormal"] for m in (first,second)]
            cross_planes=all(n is not None for n in normals) and abs(np.dot(*normals))<np.cos(np.radians(tol.NEAR_DEG_5))
            graph[a].add(b)
            graph[b].add(a)
            joints.append(dict(id=link["id"],kind=link["kind"],candidates=[a,b],witnessIntervals=_interval_union(matches),
                               commonMaterialIntervals=_interval_union(overlap),differentPlatePlanes=bool(cross_planes)))

    components=[]
    unseen=set(members)
    while unseen:
        stack=[min(unseen)]
        visited=set()
        while stack:
            cid=stack.pop()
            if cid not in visited:
                visited.add(cid)
                stack.extend(graph[cid]-visited)
        unseen-=visited
        pair_evidence=[j for j in joints if j["candidates"][0] in visited]
        intervals=_interval_union([s for cid in visited for s in members[cid]["spans"]])
        common=_interval_union([s for j in pair_evidence for s in j["commonMaterialIntervals"]])
        cross=_interval_union([s for j in pair_evidence if j["differentPlatePlanes"] for s in j["commonMaterialIntervals"]])
        profiles=_interval_union([s for cid in visited if members[cid]["source"] in ("型材延伸","型材路径直段","型材局部直段") for s in members[cid]["spans"]])
        tested=_interval_union(cross+profiles)
        locations=[]
        for cid in sorted(visited):
            m=members[cid]
            if m["edges"]:
                ends=np.array([p for e in m["edges"] for p in e["ends"]])
                locations.append((ends.max(0)+ends.min(0))/2)
            else:
                locations.append(regions[m["regionId"]]["center"])
        reference=np.mean(locations,axis=0)
        zero=reference-axis*((reference-origin)@axis)
        components.append(dict(candidateIds=sorted(visited), partIds=sorted({members[c]["partId"] for c in visited}),
                               directIntervals=intervals,linkedOverlapIntervals=common,crossPlaneIntervals=cross,
                               profileIntervals=profiles, prioritySupportIntervals=tested,
                               prioritySupportMm=coverage(tested), referencePointAtZero=zero.tolist(),
                               referenceSegments=[[ (zero+axis*t).tolist() for t in pair] for pair in tested],
                               jointEvidence=pair_evidence))
    components.sort(key=lambda c:(-c["prioritySupportMm"],-coverage(c["linkedOverlapIntervals"]),c["candidateIds"]))
    return dict(groupId=group["groupId"],direction=axis.tolist(),members=members,components=components)
