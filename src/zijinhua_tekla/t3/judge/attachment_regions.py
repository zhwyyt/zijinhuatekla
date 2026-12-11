"""Finite face contact and relative section position for assembly attachments."""
from collections import defaultdict

import numpy as np
from shapely.geometry import Polygon
from ...geometry_facts.sections import positions

from ...geometry_facts.sections import basis
from ...geometry_facts.contacts import face_cache, finite_contacts, edge_bearings
from ...spatial_features import _collect_appendage_clusters
from ... import tolerances as tol


def spatial_state(samples, reach=None):
    """`reach` is how far the part's vertices go outside the body envelope at their nearest body
    station; it catches protrusions that fall between sampled stations."""
    if not samples:
        return "无完整主体同站"
    inside=any(s["areaMm2"]-s["outsideMm2"]>tol.AREA_PRESENT_MM2 for s in samples)
    outside=(any(s["outsideMm2"]>tol.AREA_PRESENT_MM2 for s in samples)
             or (reach is not None and reach>tol.COPLANAR_MM))
    return "跨主体包络" if inside and outside else "主体外侧" if outside else "主体包络内"


def end_witnesses(core, hosts, axis):
    """Project a finite cut end onto an opposing finite host face; retain signed offsets."""
    options=[]
    for fid,n,rings,lo,hi in core:
        if abs(n@axis)<tol.ALIGNED_COS_26:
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
                if n@m>-tol.OPPOSED_COS_11 or np.any(lo>high+tol.END_WITNESS_SLACK_MM) or np.any(low>hi+tol.END_WITNESS_SLACK_MM):
                    continue
                overlap=end.intersection(region(other))
                if overlap.area<=tol.AREA_PRESENT_MM2:
                    continue
                hull=overlap.convex_hull
                xyz=origin+np.array(hull.exterior.coords)@uv.T
                distances=((other[0][0]-xyz)@m)/(n@m)
                if max(abs(distances))>tol.END_WITNESS_SLACK_MM:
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
                       overlapMm2=h["areaMm2"], lengthMm=h.get("lengthMm") or 0.0, contactState=h["contactState"],
                       signedOffsetsMm=h["signedOffsetsMm"],
                       point=h["point"], kind=h["kind"])


def profile_branch(part_id, facts, state, family):
    """Interpret measured profile branch facts without reading source geometry."""
    if state not in ("主体外侧", "跨主体包络") or family not in ("直型材", "整体 H 型钢"):
        return None
    if facts.get("state") != "READY":
        return None
    axis = np.asarray(facts["axis"])
    if facts["bodyAxisAlignment"] >= np.cos(np.radians(tol.BRANCH_AXIS_DEG)):
        return None
    witnesses = [hit for hit in facts["rootWitnesses"]
                 if hit["overlapMm2"] > 0 and hit["axisAlignment"] >= tol.ALIGNED_COS_26]
    if len(facts["endRoots"]) > 1:
        return None
    joint = facts["endRoots"][0] if facts["endRoots"] else None
    if joint:
        anchor_position = joint["axisPositionMm"]
    elif witnesses:
        anchor_position = witnesses[0]["axisPositionMm"]
    elif facts["contactAnchor"] is not None:
        anchor_position = facts["contactAnchorAxisPositionMm"]
    else:
        return None
    projections = np.asarray(facts["axisPositionsMm"]) - anchor_position
    near = int(np.argmin(abs(projections)))
    far = 1 - near
    radii = facts["radialDistancesMm"]
    if radii[far] <= radii[near] + tol.SNAP_MM:
        return None
    outward = axis * np.sign(projections[far] - projections[near])
    root_state = "根部成品几何接触" if facts["contactRootHosts"] else "根部端面投影邻近"
    if joint:
        root_state = "型材整端对向主体"
    result_joint = {key: value for key, value in joint.items() if key != "axisPositionMm"} if joint else None
    result_witnesses = [{key: value for key, value in hit.items() if key not in ("axisAlignment", "axisPositionMm")}
                        for hit in witnesses]
    return dict(core=part_id, rootInterface=result_joint, direction=outward.tolist(),
                projectedLengthMm=abs(np.diff(projections)[0]), rootState=root_state,
                rootEndVertices=facts["endVertices"][near], outerEndVertices=facts["endVertices"][far],
                rootHosts=[joint["host"]] if joint else sorted(set(facts["rootHosts"])
                    | {hit["host"] for hit in result_witnesses}),
                endWitnesses=result_witnesses, members=[part_id], shared=[], contactNeighbors=[])


def group_branches(branches, facts, relations):
    """Group measured contacts while retaining the identity of every branch."""
    for row in facts["contacts"]:
        core, other = row["core"], row["other"]
        seated = row["transverse"] and row["perpendicularLands"]
        if seated or relations.get(tuple(row["pair"])) or (row["axialFraction"]>=.5 and len(row["faceIds"])>=2):
            branches[core]["members"].append(other)
        else:
            branches[core]["contactNeighbors"].append(other)
    for core, issues in facts["missing"].items():
        branches[core]["groupReview"] = issues
    for item in facts["opposed"]:
        pid = item["plate"]
        for core in item["branches"]:
            branch = branches[core]
            branch["shared"].append(pid)
            for field in ("members","contactNeighbors"):
                if pid in branch[field]:
                    branch[field].remove(pid)
    return facts["opposed"]
