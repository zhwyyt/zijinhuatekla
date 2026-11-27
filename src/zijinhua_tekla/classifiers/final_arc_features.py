"""Explain open circular strips on final faces attributed to Boolean cuts."""
from collections import defaultdict

import numpy as np

from .native_section_trial import NUM, PLANE_TOL, basis
from .. import tolerances as tol

CURVED_EDGE = "EDGE_TYPE_CURVED_SURFACE"
AXIS_SINE_TOL = tol.PARALLEL_SIN


def _value(field):
    if isinstance(field, dict) and "status" in field:
        return field.get("value") if field["status"] == "READ" else None
    return field


def _edge_key(a, b):
    return tuple(sorted(tuple(np.rint(np.asarray(p) / NUM).astype(np.int64)) for p in (a, b)))


def _circle(points):
    centered = points - points.mean(axis=0)
    matrix = np.column_stack((2 * centered, np.ones(len(points))))
    solution, _, rank, _ = np.linalg.lstsq(matrix, (centered ** 2).sum(axis=1), rcond=None)
    if rank < 3:
        return None
    center = solution[:2]
    return center + points.mean(axis=0), float(np.sqrt(solution[2] + center @ center))


def _turns(points, center):
    radial = points - center
    angles = np.arctan2(radial[:, 1], radial[:, 0])
    return np.diff(np.unwrap(angles))


def _fits(points, center, radius, direction):
    turns = _turns(points, center) * direction
    return np.all(turns > 0) and turns.sum() < 2 * np.pi and (
        np.max(np.abs(np.linalg.norm(points - center, axis=1) - radius)) <= PLANE_TOL
    )


def _fit_strip(ordered_faces, joins, face_edges):
    if len(joins) < 4:
        return None, "INSUFFICIENT_INTERNAL_EDGES"
    pairs = np.array([face_edges[f][key] for f, key in zip(ordered_faces, joins)])
    spans = pairs[:, 1] - pairs[:, 0]
    lengths = np.linalg.norm(spans, axis=1)
    if np.any(lengths < NUM):
        return None, "DEGENERATE_INTERNAL_EDGE"
    axis = spans[0] / lengths[0]
    if np.max(np.linalg.norm(np.cross(spans / lengths[:, None], axis), axis=1)) > AXIS_SINE_TOL:
        return None, "NONPARALLEL_INTERNAL_EDGES"
    pairs = np.array([pair if span @ axis > 0 else pair[::-1] for pair, span in zip(pairs, spans)])
    origin = pairs[0, 0]
    uv = basis(axis)
    sides = (pairs - origin).transpose(1, 0, 2)
    planar = sides @ uv
    heights = sides @ axis
    side_heights = heights.mean(axis=1)
    if np.max(np.abs(heights - side_heights[:, None])) > PLANE_TOL:
        return None, "NONPLANAR_SIDE_SAMPLES"
    chord = planar[0, -1] - planar[0, 0]
    length = np.linalg.norm(chord)
    if length < NUM or np.max(np.abs((planar[0] - planar[0, 0]) @ np.array([-chord[1], chord[0]]) / length)) <= PLANE_TOL:
        return None, "INSUFFICIENT_CURVATURE"
    circles = [_circle(side) for side in planar]
    if any(circle is None for circle in circles):
        return None, "CIRCLE_UNCONSTRAINED"
    (first_center, first_radius), (second_center, second_radius) = circles
    if np.linalg.norm(first_center - second_center) > PLANE_TOL or abs(first_radius - second_radius) > PLANE_TOL:
        return None, "INCONSISTENT_SIDE_CIRCLES"
    center = (first_center + second_center) / 2
    radius = (first_radius + second_radius) / 2
    direction = np.sign(_turns(planar[0], center)[0])
    if not all(_fits(side, center, radius, direction) for side in planar):
        return None, "NOT_A_SINGLE_CIRCULAR_ARC"

    included = ordered_faces[1:-1]
    samples = list(pairs)
    for at_start, face, key in (
        (True, ordered_faces[0], joins[0]), (False, ordered_faces[-1], joins[-1])
    ):
        # The edge opposite a shared edge on a quad is the actual strip boundary.
        end_pair = next(points for edge, points in face_edges[face].items() if not set(edge) & set(key))
        if (end_pair[1] - end_pair[0]) @ axis < 0:
            end_pair = end_pair[::-1]
        extended = [end_pair, *samples] if at_start else [*samples, end_pair]
        side_points = (np.asarray(extended) - origin).transpose(1, 0, 2)
        if all(_fits(side, center, radius, direction) for side in side_points @ uv):
            terminal = end_pair - origin
            radial = np.linalg.norm(terminal @ uv - center, axis=1) - radius
            if np.max(np.hypot(radial, terminal @ axis - side_heights)) <= PLANE_TOL:
                samples = extended
                included = [face, *included] if at_start else [*included, face]

    side_points = (np.asarray(samples) - origin).transpose(1, 0, 2)
    radial = np.linalg.norm(side_points @ uv - center, axis=2) - radius
    residual = float(np.max(np.hypot(radial, side_points @ axis - side_heights[:, None])))
    if residual > PLANE_TOL:
        return None, "SIDE_POINT_RESIDUAL_EXCEEDED"
    return {
        "kind": "FITTED_CIRCULAR_ARC_STRIP",
        "faceIds": included,
        "radiusMm": radius,
        "axis": axis.tolist(),
        "sideCenters": [(origin + uv @ center + h * axis).tolist() for h in side_heights],
        "startEdge": samples[0].tolist(),
        "endEdge": samples[-1].tolist(),
        "sweepDegBySide": [float(np.degrees(abs(_turns(side, center).sum()))) for side in side_points @ uv],
        "maxPointResidualMm": residual,
    }, None


def explain_final_arcs(solid, cut_operation_ids=()):
    """Fit local cut boundaries using actual final faces and their source IDs."""
    cuts = set(cut_operation_ids)
    result = {"state": "NO_BOOLEAN_CUT_IN_SCOPE", "features": [], "unresolved": [], "markedEdgeCount": 0}
    if not cuts:
        return result
    edges = _value(solid.get("edges"))
    faces = _value(solid.get("faces"))
    if not isinstance(edges, list) or not isinstance(faces, list):
        result["state"] = "FINAL_EDGE_DATA_UNAVAILABLE"
        return result
    marked = {edge["id"]: _edge_key(edge["start"], edge["end"])
              for edge in edges if edge.get("apiType") == CURVED_EDGE}
    sources = {face["id"]: _value(face.get("originPartId")) for face in faces}
    cut_faces = {face_id for face_id, origin in sources.items() if origin in cuts}
    if not cut_faces:
        result["state"] = "NO_FINAL_FACES_ATTRIBUTED_TO_CUT"
        return result

    faces_by_edge = defaultdict(list)
    face_edges = {}
    marked_keys = set(marked.values())
    for face in faces:
        face_id = face["id"]
        loops = _value(face.get("loops")) or []
        for loop in loops:
            points = _value(loop.get("vertices")) or []
            pairs = {_edge_key(a, b): np.asarray([a, b]) for a, b in zip(points, points[1:] + points[:1])}
            for key in marked_keys.intersection(pairs):
                faces_by_edge[key].append(face_id)
            if len(loops) == 1 and len(points) == len(pairs) == 4 and all(a != b for a, b in pairs):
                face_edges[face_id] = pairs

    # Internal seams may join faces contributed by different cuts. A seam
    # against the original body is a boundary of this local fitting scope.
    marked = {edge_id: key for edge_id, key in marked.items()
              if faces_by_edge[key] and set(faces_by_edge[key]) <= cut_faces}
    result.update(state="NO_MARKED_CUT_SEAMS", markedEdgeCount=len(marked))
    if not marked:
        return result

    adjacency = defaultdict(list)
    for edge_id, key in marked.items():
        owners = faces_by_edge[key]
        if len(set(owners)) != 2 or len(owners) != 2 or any(f not in face_edges for f in owners):
            result["unresolved"].append({"edgeIds": [edge_id], "reason": "UNSUPPORTED_FACE_ADJACENCY"})
            # Keep unsupported edges incident to a quad from being mistaken for
            # unmarked terminal edges on an otherwise usable component.
            for face in set(owners) & face_edges.keys():
                adjacency[face].append((None, edge_id))
            continue
        a, b = owners
        adjacency[a].append((b, edge_id))
        adjacency[b].append((a, edge_id))

    pending = set(adjacency)
    while pending:
        stack = [min(pending)]
        component = set()
        while stack:
            face = stack.pop()
            if face in pending:
                pending.remove(face)
                component.add(face)
                stack.extend(other for other, _ in adjacency[face] if other is not None)
        edge_ids = sorted({edge for face in component for other, edge in adjacency[face] if other is not None})
        if not edge_ids:
            continue
        ends = sorted(face for face in component if len(adjacency[face]) == 1)
        reason = None
        if len(ends) != 2 or any(len(adjacency[f]) > 2 or any(n is None for n, _ in adjacency[f]) for f in component):
            reason = "NOT_AN_OPEN_FACE_STRIP"
        else:
            ordered, joins, ordered_ids = [ends[0]], [], []
            while True:
                next_edges = [(f, e) for f, e in adjacency[ordered[-1]] if e not in ordered_ids]
                if not next_edges:
                    break
                neighbor, edge_id = next_edges[0]
                ordered_ids.append(edge_id)
                joins.append(marked[edge_id])
                ordered.append(neighbor)
            if any(set(a) & set(b) for a, b in zip(joins, joins[1:])):
                reason = "INTERNAL_EDGES_NOT_OPPOSITE"
            else:
                feature, reason = _fit_strip(ordered, joins, face_edges)
                if feature:
                    included = set(feature["faceIds"])
                    feature.update(
                        supportingEdgeIds=ordered_ids,
                        cutOperationIds=sorted({sources[f] for f in included} & cuts),
                        adjacentExcludedFaceIds=[f for f in ordered if f not in included],
                    )
                    result["features"].append(feature)
        if reason:
            result["unresolved"].append({"edgeIds": edge_ids, "faceIds": sorted(component), "reason": reason})
    result["state"] = "REVIEW" if result["unresolved"] else "FITTED"
    return result
