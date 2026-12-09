"""Local geometric regions -> direction candidates; no spatial or body inference."""
import numpy as np

from ..geometry_facts.directions import group_local_members, group_instance_candidates
from .local_plate_geometry import analyze_local_plate_geometry


def _bounds(points):
    if not len(points):
        return None
    return [points.min(axis=0).tolist(), points.max(axis=0).tolist()]


def segment_points(part, segment):
    """Use finite panel regions, never the whole folded parent for every panel."""
    if "regionCaps" in segment:
        return np.concatenate(segment["regionCaps"])
    return part["points"]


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
