"""Directed straight-profile end interfaces in the collected global solid geometry."""
from collections import defaultdict

import numpy as np
from shapely.geometry import MultiPoint, Point, Polygon

from .. import tolerances as tol
from .contacts import _region, finite_contacts
from .sections import basis
from .instance_geometry_facts import clip_ring


def end_bolt_state(src, dst, end, hit, bolts):
    """Require both participants and a bolt axis passing through the end footprint."""
    _, normal, rings, _, _ = end
    origin = rings[0][0]
    axes = basis(normal)
    outer = max((Polygon((r-origin)@axes) for r in rings), key=lambda p:p.area)
    ids, declared = [], []
    for group in bolts.get(src, []):
        refs = [group[k].get("value") for k in ("partToBoltTo","partToBeBolted")]
        refs.extend(group["otherParts"].get("value") or [])
        if dst not in {str(p["id"]) for p in refs if p}:
            continue
        declared.append(group["identity"]["id"])
        cs = group["coordinateSystem"].get("value")
        reach = group["properties"]["CutLength"].get("value")
        if not cs or not reach:
            continue
        axis = np.cross(cs["axisX"],cs["axisY"])
        norm = np.linalg.norm(axis)
        if not norm or abs(axis@normal/norm) < tol.PARALLEL_COS:
            continue
        axis = axis/norm
        for point in group["positions"].get("value") or []:
            t = (origin-point)@normal/(axis@normal)
            if abs(t)+hit["maxPlaneOffsetMm"] > reach:
                continue
            if outer.covers(Point((point+t*axis-origin)@axes)):
                ids.append(group["identity"]["id"])
                break
    return dict(state="BOLTED" if ids else "DECLARED_UNLOCATED" if declared else "NO_PAIR_BOLT",
                boltIds=ids, declaredIds=declared)


def end_interfaces(parts, targets, cache, bounds, bolt_groups, issues):
    bolts = defaultdict(list)
    for group in bolt_groups:
        if group["properties"]["Bolt"].get("value") is True:
            refs = [group[k].get("value") for k in ("partToBoltTo","partToBeBolted")]
            refs.extend(group["otherParts"].get("value") or [])
            for i in {str(p["id"]) for p in refs if p}:
                bolts[i].append(group)
    ids = sorted(bounds)
    low = np.array([bounds[i][0] for i in ids])
    high = np.array([bounds[i][1] for i in ids])
    points, results = {}, []
    for pid in sorted(targets & cache.keys()):
        part = parts[pid]
        if part.get("family") not in ("直型材","整体 H 型钢") or not part.get("assemblyId"):
            continue
        regions = part.get("localGeometry",{}).get("regions",[])
        ends = {fid:r["regionId"] for r in regions for fid in r.get("wholeEndFaceIds",[])}
        if not ends:
            issues.append(dict(part=pid,reason="缺少已定位的型材整端面"))
        for end in cache[pid]:
            fid,n,rings,lo,hi = end
            if fid not in ends:
                continue
            shift = n * tol.PROFILE_END_SEARCH_MM
            neighbours = [ids[j] for j in np.flatnonzero(np.all(
                (low <= hi+np.maximum(shift,0)+tol.COPLANAR_MM) &
                (high >= lo+np.minimum(shift,0)-tol.COPLANAR_MM),axis=1)) if ids[j]!=pid]
            origin, uv = rings[0][0], basis(n)
            end_area = _region(rings,origin,uv).area
            candidates = []
            for host in neighbours:
                if parts[host].get("assemblyId")!=part["assemblyId"]:
                    continue
                try:
                    hits = finite_contacts([end],cache[host],tol.PROFILE_END_SEARCH_MM)
                except ValueError as error:
                    issues.append(dict(parts=[pid,host],face=fid,reason=str(error)))
                    continue
                for h in hits:
                    if h["areaMm2"]<=0 or h["contactState"]=="INTERFERENCE":
                        continue
                    coverage = min(1.,h["areaMm2"]/end_area)
                    whole_face = coverage>=tol.WHOLE_FACE_COVER_RATIO and Polygon((np.array(h["boundary"])-origin)@uv).buffer(tol.COPLANAR_MM).covers(_region(rings,origin,uv))
                    blockers = []
                    gap = max(h["signedOffsetsMm"])
                    if h["contactState"] != "COPLANAR":
                        footprint = Polygon((np.array(h["boundary"])-origin)@uv)
                        for other in neighbours:
                            if other==host:
                                continue
                            if other not in points:
                                points[other]=np.concatenate([r for f in cache[other] for r in f[2]])
                            xyz = points[other]-origin
                            depths = xyz@n
                            if max(depths)<=1e-6 or min(depths)>=gap-1e-6:
                                continue
                            # A convex bound may conservatively flag an intervening piece for review.
                            if footprint.intersection(MultiPoint(xyz@uv).convex_hull).area<=1e-6:
                                continue
                            inside = []
                            for face in cache[other]:
                                for ring in face[2]:
                                    cut = clip_ring(ring,origin+1e-6*n,n)
                                    if len(cut):
                                        inside.extend(clip_ring(cut,origin+gap*n,-n))
                            if inside and footprint.intersection(MultiPoint((np.asarray(inside)-origin)@uv).convex_hull).area>1e-6:
                                blockers.append(other)
                    candidates.append(dict(profile=pid,host=host,assemblyId=part["assemblyId"],regionId=ends[fid],
                        faces=h["faces"],signedOffsetsMm=h["signedOffsetsMm"],areaMm2=h["areaMm2"],
                        coverage=coverage,point=h["point"],blockers=blockers,
                        extendedGap=min(h["signedOffsetsMm"])>tol.CONTACT_GAP_MM,
                        status="PARTIAL" if not whole_face else "OBSTRUCTED" if blockers else "FACING",
                        bolt=end_bolt_state(pid,host,end,h,bolts)))
            whole = [h for h in candidates if h["status"]=="FACING"]
            if len(whole)>1:
                for h in whole:
                    h["status"]="COMPETING"
            results.extend(candidates)
    return results
