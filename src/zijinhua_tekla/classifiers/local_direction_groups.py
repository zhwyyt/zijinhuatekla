"""Local geometric regions -> direction candidates; no spatial or body inference."""
import numpy as np

from .direction_groups import _angle, _interval_union
from .local_plate_geometry import analyze_local_plate_geometry
from .instance_directions import face_points, segment_region


def _bounds(points):
    if not len(points):
        return None
    return [points.min(axis=0).tolist(), points.max(axis=0).tolist()]


def segment_points(part, segment):
    """Use finite panel regions, never the whole folded parent for every panel."""
    if "regionCaps" in segment:
        return np.concatenate(segment["regionCaps"])
    return part["points"]


def group_local_members(members, origin, window_deg=5.0):
    """Assign each local candidate once; coverage is a union, not a material sum."""
    if not 0 < window_deg < 90:
        raise ValueError("direction search window must be between zero and 90 degrees")
    ids = [m["localSegmentId"] for m in members]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate local segment identity")
    groups = []
    for member in sorted(members, key=lambda m: (-m["projectedSpanMm"], m["localSegmentId"])):
        axis = np.array(member["direction"], dtype=float)
        axis /= np.linalg.norm(axis)
        if axis[np.argmax(np.abs(axis))] < 0:
            axis = -axis
        group = next((g for g in groups if _angle(g["direction"], axis) <= window_deg), None)
        if group is None:
            group = {"direction": axis.tolist(), "anchorSegmentId": member["localSegmentId"], "members": []}
            groups.append(group)
        projection = (member["points"]-origin) @ group["direction"]
        group["members"].append({
            "localSegmentId": member["localSegmentId"], "parentPartId": member["parentPartId"],
            "direction": axis.tolist(), "anchorAngleDeg": _angle(axis, group["direction"]),
            "broadFaceIds": member["broadFaceIds"],
            "interval": [float(projection.min()), float(projection.max())]})
    for group in groups:
        by_parent = {}
        for member in group["members"]:
            by_parent.setdefault(member["parentPartId"], []).append(member["interval"])
        parent_coverage = [{"partId": pid, "intervals": _interval_union(intervals)}
                           for pid, intervals in sorted(by_parent.items())]
        intervals = _interval_union([interval for p in parent_coverage for interval in p["intervals"]])
        gaps = [[a[1], b[0]] for a, b in zip(intervals, intervals[1:])]
        group.update(source="FINAL_LOCAL_GEOMETRY", state="DIRECTION_GROUP_ONLY", origin=origin.tolist(),
                     segmentIds=[m["localSegmentId"] for m in group["members"]],
                     supportIds=sorted(by_parent), segmentCount=len(group["members"]), parentCount=len(by_parent),
                     parentCoverage=parent_coverage, coverageIntervals=intervals,
                     coverageMm=sum(b-a for a, b in intervals), envelopeSpanMm=intervals[-1][1]-intervals[0][0],
                     gaps=gaps, totalGapMm=sum(b-a for a, b in gaps),
                     maxPairAngleDeg=max((_angle(a["direction"], b["direction"])
                                          for i, a in enumerate(group["members"]) for b in group["members"][i+1:]), default=0.0))
    groups.sort(key=lambda g: (-g["coverageMm"], g["anchorSegmentId"]))
    for index, group in enumerate(groups, 1):
        group["groupId"] = f"local-direction-group-{index}"
    return groups


def group_instance_candidates(geometry, directions, window_deg=5.0):
    """Group all straight candidates from one assembly in a common projection frame."""
    parts = {r["id"]: r for r in geometry}
    if (not parts or len(parts) != len(geometry) or len(parts) != len(directions)
            or set(parts) != {r["partId"] for r in directions}
            or len({r["assembly"] for r in geometry}) != 1):
        raise ValueError("Expected matching unique instances of a single assembly")
    all_points = np.concatenate([face_points(r["finalFaces"]) for r in geometry])
    origin = (all_points.min(axis=0) + all_points.max(axis=0)) / 2
    members, refs, inventory = [], {}, []
    for row in sorted(directions, key=lambda r: r["partId"]):
        pid = row["partId"]
        part = parts[pid]
        if row["assembly"] != part["assembly"]:
            raise ValueError(f"Assembly mismatch for {pid}")
        by_face = {f["id"]: f for f in part["finalFaces"]}
        candidate_ids = []
        for region in row["regions"]:
            planes = [(np.array(p["point"]), np.array(p["inward"])) for p in region.get("sectionPlanes", [])]
            if planes:
                points, ids = segment_region(part["finalFaces"], planes)
                if set(ids) != set(region["finalFaceIds"]):
                    raise ValueError(f"Local region faces changed for {pid}")
            else:
                points = face_points([by_face[fid] for fid in region["finalFaceIds"]])
            for index, c in enumerate(region["candidates"], 1):
                cid = f"{region['regionId']}/{index}"
                axis = np.asarray(c["axis"], float)
                projected = (points-row["origin"]) @ axis
                if not np.allclose([projected.min(), projected.max()], c["intervalMm"], atol=1e-6, rtol=0):
                    raise ValueError(f"Local projection mismatch for {cid}")
                members.append(dict(localSegmentId=cid, parentPartId=pid, points=points,
                                    broadFaceIds=region["finalFaceIds"], direction=axis,
                                    projectedSpanMm=c["spanMm"]))
                refs[cid] = dict(candidateId=cid, regionId=region["regionId"], source=c["source"],
                                 position=row["partPosition"], candidateSpanMm=c["spanMm"])
                candidate_ids.append(cid)
        inventory.append(dict(partId=pid, position=row["partPosition"], family=row["family"],
                              candidateIds=candidate_ids, curveCount=len(row["curves"]),
                              planeOnlyRegions=[r["regionId"] for r in row["regions"] if not r["candidates"]]))
    groups = group_local_members(members, origin, window_deg)
    for group in groups:
        for m in group["members"]:
            m.update(refs[m.pop("localSegmentId")])
            m["finalFaceIds"] = m.pop("broadFaceIds")
        group["candidateIds"] = group.pop("segmentIds")
        group["candidateCount"] = group.pop("segmentCount")
        group["anchorCandidateId"] = group.pop("anchorSegmentId")
        group["regionCount"] = len({m["regionId"] for m in group["members"]})
    return dict(assembly=geometry[0]["assembly"], origin=origin.tolist(), windowDeg=window_deg,
                groups=groups, parts=inventory, candidateCount=len(members))


def analyze_local_direction_groups(parts, window_deg=5.0):
    parts = sorted(parts, key=lambda p: p["partId"])
    if len({p["partId"] for p in parts}) != len(parts):
        raise ValueError("duplicate parent instance")
    rows, facts, members, pending = [], [], [], []
    ready = [p["points"] for p in parts if p["state"] == "PLANAR_SHELL_READY"]
    points = np.concatenate(ready) if ready else np.empty((0, 3))
    origin = (points.min(axis=0)+points.max(axis=0))/2 if len(points) else np.zeros(3)
    for part in parts:
        fact = analyze_local_plate_geometry(part)
        facts.append(fact)
        bounds = _bounds(part.get("points", np.empty((0, 3))))
        row = {"partId": part["partId"], "position": part.get("position"),
               "shapeState": fact["shapeState"], "shapeType": fact["shapeType"],
               "bounds": bounds, "segmentIds": [], "groupedSegmentIds": [], "pendingSegmentIds": []}
        if fact["shapeState"] != "SUPPORTED":
            reason = part.get("reason") if part["state"] != "PLANAR_SHELL_READY" else fact.get("reason")
            pending.append({"partId": part["partId"], "position": part.get("position"),
                            "localSegmentId": None, "reason": reason or "UNRESOLVED_LOCAL_GEOMETRY",
                            "bounds": bounds, "impactState": "REQUIRES_SPATIAL_REVIEW"})
        for segment in fact["localSegments"]:
            sid = segment["localSegmentId"]
            row["segmentIds"].append(sid)
            local_points = segment_points(part, segment)
            axis = segment["longDirectionCandidate"]
            if axis is None:
                row["pendingSegmentIds"].append(sid)
                pending.append({"partId": part["partId"], "position": part.get("position"),
                                "localSegmentId": sid, "reason": segment["directionState"],
                                "bounds": _bounds(local_points), "impactState": "REQUIRES_SPATIAL_REVIEW"})
                continue
            axis = np.asarray(axis, float)
            row["groupedSegmentIds"].append(sid)
            members.append({"localSegmentId": sid, "parentPartId": part["partId"],
                            "direction": axis, "projectedSpanMm": float(np.ptp((local_points-origin) @ axis)),
                            "points": local_points, "broadFaceIds": segment["broadFaceIds"]})
        row["state"] = ("LOCAL_DIRECTIONS_READY" if row["groupedSegmentIds"] and not row["pendingSegmentIds"]
                        else "PARTIAL_LOCAL_DIRECTIONS" if row["groupedSegmentIds"] else "UNRESOLVED")
        rows.append(row)
    groups = group_local_members(members, origin, window_deg)
    return {"schema": "localDirectionGroups.v1", "rows": rows, "geometryFacts": facts,
            "groups": groups, "unresolved": pending, "windowDeg": window_deg,
            "stepAcceptance": "PENDING_VALIDATION", "bodyGroupingAllowed": False,
            "downstreamState": "BLOCKED_PENDING_SELECTED_SAMPLE_ACCEPTANCE",
            "meaning": "Local-region directions and projection union only; unresolved geometry may affect any dependent body conclusion"}
