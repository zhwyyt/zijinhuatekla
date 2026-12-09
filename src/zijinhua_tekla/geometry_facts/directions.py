"""Measured local direction intervals in a common assembly frame."""
import numpy as np

from .. import tolerances as tol


def _interval_union(intervals):
    result = []
    for low, high in sorted(intervals):
        if result and low <= result[-1][1]:
            result[-1][1] = max(result[-1][1], high)
        else:
            result.append([float(low), float(high)])
    return result


def _angle(a, b):
    return float(np.rad2deg(np.arccos(np.clip(abs(np.dot(a, b)), 0, 1))))


def group_local_members(members, origin, window_deg=tol.DIRECTION_GROUP_DEG):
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


def group_instance_candidates(geometry, directions, window_deg=tol.DIRECTION_GROUP_DEG):
    """Group all straight candidates from one assembly in a common projection frame."""
    parts = {r["id"]: r for r in geometry}
    if (not parts or len(parts) != len(geometry) or len(parts) != len(directions)
            or set(parts) != {r["partId"] for r in directions}
            or len({r["assembly"] for r in geometry}) != 1):
        raise ValueError("Expected matching unique instances of a single assembly")
    if any("boundsGlobalMm" not in row for row in directions):
        raise ValueError("缺少单件全局范围，需重建单件几何")
    bounds = np.asarray([row["boundsGlobalMm"] for row in directions])
    origin = (bounds[:,0].min(axis=0) + bounds[:,1].max(axis=0)) / 2
    members, refs, inventory = [], {}, []
    for row in sorted(directions, key=lambda r: r["partId"]):
        pid = row["partId"]
        part = parts[pid]
        if row["assembly"] != part["assembly"]:
            raise ValueError(f"Assembly mismatch for {pid}")
        candidate_ids = []
        by_segment = {}
        for region in row["regions"]:
            if region["candidates"] and not region.get("supportVertices"):
                raise ValueError(f"{region['regionId']} 缺少已裁剪的段材料范围，需重建单件几何")
            points = np.asarray(region.get("supportVertices",[]))
            for index, c in enumerate(region["candidates"], 1):
                cid = f"{region['regionId']}/{index}"
                axis = np.asarray(c["axis"], float)
                members.append(dict(localSegmentId=cid, parentPartId=pid, points=points,
                                    broadFaceIds=region["finalFaceIds"], direction=axis,
                                    projectedSpanMm=c["spanMm"]))
                refs[cid] = dict(candidateId=cid, regionId=region["regionId"], source=c["source"],
                                 position=row["partPosition"], candidateSpanMm=c["spanMm"],
                                 pathSegmentIndices=region.get("pathSegmentIndices", []))
                candidate_ids.append(cid)
                for index_in_path in region.get("pathSegmentIndices", []):
                    by_segment.setdefault(index_in_path, []).append(cid)
        paths = []
        for index, segment in enumerate(part.get("segments", []), 1):
            region_id = f"{pid}/{index}"
            linked = by_segment.get(index, [])
            kind = segment["kind"]
            if kind == "三点圆弧":
                if linked:
                    raise ValueError(f"{region_id} 圆弧被登记为直线候选")
                fact = part.get("sectionShell", {}).get("curvedPath", {})
                reason = ("" if fact.get("state") == "CONTINUOUS" else
                          fact.get("reason", "缺少沿弧实材切片；需要重建单件几何"))
            elif linked:
                reason = ""
            else:
                reason = next((s for s in row.get("issues", []) if region_id+" " in s),
                              row.get("reason") or "局部段没有已交付的实材方向")
            paths.append(dict(segmentIndex=index, kind=kind, controls=segment["controls"],
                              candidateIds=linked, reason=reason))
            if kind == "三点圆弧" and not reason:
                paths[-1]["curvedPathId"] = pid
        inventory.append(dict(partId=pid, position=row["partPosition"], family=row["family"],
                              pathSegments=paths,
                              candidateIds=candidate_ids, curveCount=len(row["curves"]),
                              planeOnlyRegions=[r["regionId"] for r in row["regions"] if not r["candidates"]]))
    groups = group_local_members(members, origin, window_deg)
    for pid,part in sorted(parts.items()):
        fact = part.get("sectionShell", {}).get("curvedPath", {})
        if fact.get("state") == "CONTINUOUS":
            groups.append(dict(groupId=f"curved-path-{pid}", curvedPathId=pid,
                               direction=fact["stations"][0]["direction"], pathSupportMm=fact["supportMm"],
                               members=[], segmentIds=[],
                               segmentCount=0, anchorSegmentId=None))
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
