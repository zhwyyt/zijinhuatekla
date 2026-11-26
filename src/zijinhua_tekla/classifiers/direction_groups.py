"""Whole-part surface descriptors, NOT validated local directions for body grouping."""
import numpy as np


def _principal(covariance):
    values, vectors = np.linalg.eigh(covariance)
    axis = vectors[:, -1]
    if axis[np.argmax(np.abs(axis))] < 0:
        axis = -axis
    return axis, values[::-1]


def surface_moments(part):
    """Signed polygon integrals remain invariant under collinear subdivision."""
    reference = part["points"].mean(axis=0)
    area, first, second = 0., np.zeros(3), np.zeros((3, 3))
    for face in part["faces"]:
        region = face["region"]
        polygons = [region] if region.geom_type == "Polygon" else region.geoms
        for polygon in polygons:
            for ring, sign in [(polygon.exterior, 1)] + [(r, -1) for r in polygon.interiors]:
                uv = np.asarray(ring.coords)[:-1]
                offsets = uv-uv[0]
                double_areas = offsets[1:-1, 0]*offsets[2:, 1]-offsets[1:-1, 1]*offsets[2:, 0]
                orientation = np.sign(double_areas.sum())
                points = face["origin"]-reference + uv @ face["uv"].T
                for index, double_area in enumerate(double_areas, 1):
                    weight = sign * orientation * double_area / 2
                    triangle = points[[0, index, index+1]]
                    total = triangle.sum(axis=0)
                    area += weight
                    first += weight * total / 3
                    second += weight * (triangle.T @ triangle + np.outer(total, total)) / 12
    if area <= 0:
        raise ValueError("nonpositive surface area")
    mean = first / area
    covariance = second / area - np.outer(mean, mean)
    return reference+mean, covariance, float(area)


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


def analyze_direction_groups(parts, window_deg=5.0):
    if not 0 < window_deg < 90:
        raise ValueError("direction search window must be between zero and 90 degrees")
    rows, local, moments = [], [], []
    for part in sorted(parts, key=lambda p: p["partId"]):
        row = {"partId": part["partId"], "position": part.get("position"), "state": "UNRESOLVED",
               "directionScope": "WHOLE_PART_SUMMARY", "localDirectionsState": "NOT_ANALYZED"}
        if part["state"] != "PLANAR_SHELL_READY":
            row["reason"] = part.get("reason", "FINAL_GEOMETRY_UNAVAILABLE")
        else:
            center, covariance, area = surface_moments(part)
            moments.append((part["partId"], center, covariance, area))
            axis, values = _principal(covariance)
            gap = float((values[0]-values[1])/max(values[0], 1e-30))
            row.update(source="FINAL_FACE_AREA_MOMENTS", surfaceAreaMm2=area,
                       eigenvalues=values.tolist(), relativeEigenGap=gap,
                       maxPlaneResidualMm=part.get("maxPlaneResidualMm", 0))
            if gap <= 1e-10:
                row["reason"] = "NON_UNIQUE_SHAPE_DIRECTION"
            else:
                span = float(np.ptp((part["points"]-center) @ axis))
                row.update(state="DIRECTION_CANDIDATE", direction=axis.tolist(), projectedSpanMm=span)
                local.append((span, part["partId"], axis, part))
        rows.append(row)
    if not moments:
        return {"rows": rows, "groups": [], "globalCandidate": None, "windowDeg": window_deg,
                "stepAcceptance": "NOT_ACCEPTED", "bodyGroupingAllowed": False}
    reference = moments[0][1]
    total_area = sum(m[3] for m in moments)
    origin = reference+sum((m[1]-reference)*m[3] for m in moments)/total_area
    covariance = sum((m[2]+np.outer(m[1]-origin, m[1]-origin))*m[3] for m in moments)/total_area
    global_axis, global_values = _principal(covariance)
    global_gap = float((global_values[0]-global_values[1])/max(global_values[0], 1e-30))
    global_candidate = {"source": "GLOBAL_SURFACE_MOMENTS", "origin": origin.tolist(),
                        "direction": global_axis.tolist() if global_gap > 1e-10 else None,
                        "eigenvalues": global_values.tolist(), "supportIds": [m[0] for m in moments],
                        "state": "CANDIDATE_ONLY" if global_gap > 1e-10 else "UNRESOLVED"}
    groups = []
    for _, _, axis, part in sorted(local, key=lambda x: (-x[0], x[1])):
        group = next((g for g in groups if _angle(g["direction"], axis) <= window_deg), None)
        if group is None:
            group = {"direction": axis.tolist(), "anchorPartId": part["partId"], "members": []}
            groups.append(group)
        projection = (part["points"]-origin) @ group["direction"]
        group["members"].append({"partId": part["partId"], "direction": axis.tolist(),
                                 "anchorAngleDeg": _angle(axis, group["direction"]),
                                 "interval": [float(projection.min()), float(projection.max())]})
    for group in groups:
        intervals = _interval_union([m["interval"] for m in group["members"]])
        span = intervals[-1][1]-intervals[0][0]
        gaps = [[a[1], b[0]] for a, b in zip(intervals, intervals[1:])]
        members = group["members"]
        group.update(source="DIRECTION_GROUP_SURFACE_MOMENTS", state="DIRECTION_GROUP_ONLY",
                     origin=origin.tolist(), supportIds=[m["partId"] for m in members],
                     coverageIntervals=intervals, coverageMm=sum(b-a for a, b in intervals),
                     envelopeSpanMm=span, gaps=gaps, totalGapMm=sum(b-a for a, b in gaps),
                     maxPairAngleDeg=max((_angle(a["direction"], b["direction"])
                                          for i, a in enumerate(members) for b in members[i+1:]), default=0.0))
    groups.sort(key=lambda g: (-g["coverageMm"], g["anchorPartId"]))
    for index, group in enumerate(groups, 1):
        group["groupId"] = f"direction-group-{index}"
    return {"rows": rows, "groups": groups, "globalCandidate": global_candidate, "windowDeg": window_deg,
            "stepAcceptance": "NOT_ACCEPTED", "bodyGroupingAllowed": False,
            "blockingReason": "LOCAL_GEOMETRY_AND_SEGMENT_DIRECTIONS_NOT_ANALYZED",
            "meaning": "Direction neighborhoods and projection coverage only; no spatial/weld screening or body-axis selection"}
