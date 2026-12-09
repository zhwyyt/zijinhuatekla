"""Finished inner-loop dimensions in millimetres, independent of bolt declarations."""
import numpy as np
from shapely.geometry import Polygon, LinearRing

from .. import tolerances as tol
from .final_arc_features import _circle as fit_circle
from .sections import basis


def _ring_indices(points):
    # Exporters can repeat the closing vertex or subdivide a straight edge.
    p = np.asarray(points, dtype=float)
    indices = np.flatnonzero(np.linalg.norm(p - np.roll(p, 1, axis=0), axis=1) > 1e-7)
    p = p[indices]
    if len(p) < 3:
        return indices
    prev = p - np.roll(p, 1, axis=0)
    after = np.roll(p, -1, axis=0) - p
    cross = np.linalg.norm(np.cross(prev, after), axis=1)
    collinear = (cross <= 1e-7 * (np.linalg.norm(prev, axis=1) + np.linalg.norm(after, axis=1)))
    return indices[~(collinear & ((prev * after).sum(axis=1) > 0))]


def _rectangle_frames(xy, edges, lengths):
    """Four distinct straight edges supporting two pairs of parallel limits."""
    axes = edges / lengths[:, None]
    for u in axes:
        plane = np.array([u, [-u[1], u[0]]])
        q = xy @ plane.T
        lo, hi = q.min(axis=0), q.max(axis=0)
        sides = {}
        for dim in range(2):
            other = 1 - dim
            for sign, bound in enumerate((lo[dim], hi[dim])):
                drift = np.maximum(1e-6, lengths * tol.PARALLEL_SIN)
                distance = abs(q[:, dim] - bound)
                aligned = abs(axes @ plane[other]) >= tol.PARALLEL_COS
                hits = np.flatnonzero(aligned & (distance <= drift) & (np.roll(distance, -1) <= drift))
                if len(hits) == 1:
                    sides[int(hits[0])] = (dim, sign)
        if len(sides) == 4:
            yield plane, q, lo, hi, sides


def _rectangular(xy, edges, lengths, origin, uv):
    if not 4 <= len(xy) <= 8:
        return None
    candidates = {}
    for plane, q, lo, hi, sides in _rectangle_frames(xy, edges, lengths):
        spans = hi - lo
        key = tuple(sorted(sides))
        if key in candidates:
            continue
        center = (lo + hi) / 2
        corners = []
        for i in range(len(q)):
            if i in sides:
                continue
            before, after = sides.get((i-1) % len(q)), sides.get((i+1) % len(q))
            if before is None or after is None or before[0] == after[0]:
                break
            corner = np.empty(2)
            for dim, sign in (before, after):
                corner[dim] = (lo, hi)[sign][dim]
            offsets = abs(q[i] - q[(i+1) % len(q)])
            corners.append(dict(corner=(origin + uv @ (corner @ plane)).tolist(),
                                edgeStart=(origin + uv @ xy[i]).tolist(),
                                edgeEnd=(origin + uv @ xy[(i+1) % len(q)]).tolist(),
                                setbacksMm=offsets[np.argsort(-spans, kind="stable")].tolist()))
        else:
            fact = dict(kind="CHAMFERED_RECTANGLE" if corners else "RECTANGLE",
                        lengthMm=float(max(spans)), widthMm=float(min(spans)))
            if corners:
                fact.update(chamfers=corners, lengthAxis=(uv @ plane[int(np.argmax(spans))]).tolist())
            candidates[key] = (sum(lengths[list(key)]), fact, center @ plane)
    best = sorted(candidates.values(), key=lambda row: -row[0])
    if best and (len(best) == 1 or best[0][0] - best[1][0] > 1e-6):
        return best[0][1:]


def _quarter_arc(points, incoming, outgoing, evidence, origin, uv):
    if len(points) < 3:
        return None
    start, end = points[0], points[-1]
    if abs(incoming @ outgoing) > tol.PARALLEL_SIN:
        return None
    if evidence:
        if len(evidence) != 1:
            return None
        index, arc = evidence[0]
        axis = np.cross(uv[:, 0], uv[:, 1])
        if abs(axis @ arc["axis"]) < tol.PARALLEL_COS:
            return None
        side_centers = np.asarray(arc["sideCenters"]) - origin
        offset = side_centers @ axis
        nearest = np.argmin(abs(offset))
        if abs(offset[nearest]) > tol.COPLANAR_MM:
            return None
        center, radius = side_centers[nearest] @ uv, arc["radiusMm"]
    else:
        circle = fit_circle(points)
        if circle is None:
            return None
        center, radius = circle

    radial = points - center
    # Tangency at BOTH ends distinguishes actual straights from chords of a circle.
    end_chords = np.linalg.norm(points[[1, -1]] - points[[0, -2]], axis=1)
    allowance = min(tol.radius_fit_mm(radius), min(end_chords) / 4, radius / 10)
    if max(abs(radial[0] @ incoming), abs(radial[-1] @ outgoing)) > allowance:
        return None
    error = float(max(abs(np.linalg.norm(radial, axis=1) - radius)))
    angles = np.unwrap(np.arctan2(radial[:, 1], radial[:, 0]))
    turns = np.diff(angles)
    handedness = incoming[0]*outgoing[1] - incoming[1]*outgoing[0]
    if error > allowance or min(turns * handedness) <= 0 or abs(angles[-1]-angles[0]) >= np.pi:
        return None
    distance = np.linalg.solve(np.column_stack((incoming, outgoing)), end-start)
    if min(distance) <= 0:
        return None
    fact = dict(corner=(origin + uv @ (start + distance[0]*incoming)).tolist(),
                center=(origin + uv @ center).tolist(), radiusMm=float(radius),
                startPoint=(origin + uv @ start).tolist(), endPoint=(origin + uv @ end).tolist(),
                maxRadialErrorMm=error, source="CUT_ARC" if evidence else "RIM_POINTS")
    if evidence:
        fact["cutArcIndex"] = index
    return fact


def _rounded_rectangle(xy, edges, lengths, origin, uv, retained, edge_walls, cut_arcs):
    if len(xy) < 12:
        return None
    directions = edges / lengths[:, None]
    for plane, _, lo, hi, sides in _rectangle_frames(xy, edges, lengths):
        ordered = sorted(sides)
        corners = []
        for i, j in zip(ordered, ordered[1:] + ordered[:1]):
            indices = np.arange(i+1, j+1 if j > i else j+len(xy)+1) % len(xy)
            wall_ids = set()
            if edge_walls is not None:
                start, stop = retained[indices[0]], retained[j]
                count = (stop - start) % len(edge_walls)
                for k in range(count):
                    wall_ids.update(edge_walls[(start+k) % len(edge_walls)])
            evidence = [(index, arc) for index, arc in cut_arcs
                        if wall_ids.intersection(arc["faceIds"])]
            corner = _quarter_arc(xy[indices], directions[i], directions[j], evidence, origin, uv)
            if corner is None:
                break
            corner["wallFaceIds"] = sorted(wall_ids)
            corners.append(corner)
        if len(corners) == 4:
            spans = hi-lo
            return (dict(kind="ROUNDED_RECTANGLE", lengthMm=float(max(spans)),
                         widthMm=float(min(spans)), corners=corners), ((lo+hi)/2) @ plane)


def _slot(xy, edges, lengths):
    # Opposite tangent straights bracket two sampled semicircles.
    n = len(xy)
    if n < 10:
        return None
    directions = edges / lengths[:, None]
    for i, u in enumerate(directions):
        v = np.array([-u[1], u[0]])
        for j in np.flatnonzero((directions @ u <= -tol.PARALLEL_COS) & (np.arange(n) > i)):
            a, b = xy[i], xy[(i+1) % n]
            c, d = xy[j], xy[(j+1) % n]
            if len(range(i+1, j+1)) < 5 or n-j+i < 4:
                continue
            radius = abs((c-b) @ v) / 2
            if radius <= 1e-7:
                continue
            error = tol.radius_fit_mm(radius)
            if max(abs((c-b) @ u), abs((d-a) @ u)) > error:
                continue
            right, left = (b+c)/2, (a+d)/2
            arcs = (xy[i+1:j+1] - right, np.concatenate((xy[j+1:], xy[:i+1])) - left)
            if max(abs(np.linalg.norm(arc, axis=1) - radius).max() for arc in arcs) > error:
                continue
            if np.min(arcs[0] @ u) < -error or np.max(arcs[1] @ u) > error:
                continue
            # Independently fitted cap centers must coincide with the tangent ends.
            cap_errors = []
            for arc in arcs:
                fit = np.linalg.lstsq(np.column_stack([2*arc, np.ones(len(arc))]),
                                      (arc*arc).sum(axis=1), rcond=None)[0]
                cap_errors.append(np.linalg.norm(fit[:2]))
            if max(cap_errors) > min(error, np.linalg.norm(right-left)/4):
                continue
            # Require samples at the crowns to distinguish shallow clips from caps.
            if min(max(arcs[0] @ u), max(-arcs[1] @ u)) < tol.SLOT_ARC_REACH_RATIO * radius:
                continue
            straight = float((right-left) @ u)
            return (dict(kind="SLOT", lengthMm=straight+2*radius, widthMm=2*radius,
                         endRadiusMm=radius, straightLengthMm=straight), (right+left)/2)


def measure_rim(vertices, normal, edge_walls=None, cut_arcs=()):
    retained = _ring_indices(vertices)
    p = np.asarray(vertices, dtype=float)[retained]
    origin = np.mean(vertices, axis=0)
    n = np.asarray(normal, dtype=float)
    if len(p) < 3 or np.linalg.norm(n) < 1e-10:
        return dict(kind="UNRESOLVED", reason="孔口顶点或承载面不足"), origin.tolist()
    uv = basis(n / np.linalg.norm(n))
    xy = (p - origin) @ uv
    polygon = Polygon(xy)
    if not polygon.is_valid or polygon.area < 1e-8:
        return dict(kind="UNRESOLVED", reason="孔口投影无有效闭合面积"), origin.tolist()
    edges = np.roll(xy, -1, axis=0) - xy
    lengths = np.linalg.norm(edges, axis=1)
    fitted = _rectangular(xy, edges, lengths, origin, uv)
    if fitted is None:
        fitted = _rounded_rectangle(xy, edges, lengths, origin, uv, retained, edge_walls, cut_arcs)
    if fitted is None and len(xy) >= 10:
        # Paired arc endpoints are not by themselves proof of a circle.
        params = np.linalg.lstsq(np.column_stack([2*xy, np.ones(len(xy))]),
                                 (xy*xy).sum(axis=1), rcond=None)[0]
        delta = xy - params[:2]
        radii = np.linalg.norm(delta, axis=1)
        radius = float(radii.mean())
        angles = np.sort(np.arctan2(delta[:, 1], delta[:, 0]))
        gaps = np.diff(np.append(angles, angles[0] + 2*np.pi))
        if max(gaps) <= np.pi/4 + 1e-6 and max(abs(radii-radius)) <= tol.radius_fit_mm(radius):
            fitted = dict(kind="CIRCLE", diameterMm=2*radius,
                          maxRadialErrorMm=float(max(abs(radii-radius)))), params[:2]
        # A short slot can also fit a circle within the arc tolerance.
        slot = _slot(xy, edges, lengths)
        if slot is not None:
            fitted = slot
    if fitted is None:
        box = np.asarray(polygon.minimum_rotated_rectangle.exterior.coords)[:4]
        sides = np.linalg.norm(box - np.roll(box, 1, axis=0), axis=1)
        fitted = dict(kind="OTHER", lengthMm=float(max(sides)), widthMm=float(min(sides)),
                      edgeCount=len(p)), np.asarray(polygon.centroid.coords[0])
    fact, center = fitted
    return fact, (origin + uv @ center).tolist()


def opening_status(ends, faces):
    if len(ends) != 2 or ends[0]["face"] == ends[1]["face"]:
        return "THROUGH_UNCONFIRMED"
    first, second = ends
    a, b = (end["measurement"] for end in ends)
    if "UNRESOLVED" in (a["kind"], b["kind"]):
        return "UNRESOLVED"
    if a["kind"] != b["kind"]:
        return "DIFFERENT_RIMS"
    # Compare the two mouths at the recorded linear resolution. For non-round
    # openings the outlines must also coincide after center translation.
    if a["kind"] == "CIRCLE":
        return "MATCHED_RIMS" if abs(a["diameterMm"]-b["diameterMm"]) <= tol.MEASURE_MM else "DIFFERENT_RIMS"
    normal = np.asarray(faces[first["face"]]["normal"], dtype=float)
    other = np.asarray(faces[second["face"]]["normal"], dtype=float)
    if abs(normal @ other) < tol.PARALLEL_COS * np.linalg.norm(normal) * np.linalg.norm(other):
        return "DIFFERENT_RIMS"
    uv = basis(normal / np.linalg.norm(normal))
    rings = []
    for end in ends:
        loop = next(loop for loop in faces[end["face"]]["loops"] if loop["id"] == end["loop"])
        rings.append(LinearRing((np.asarray(loop["vertices"]) - end["center"]) @ uv))
    return "MATCHED_RIMS" if rings[0].hausdorff_distance(rings[1]) <= tol.MEASURE_MM else "DIFFERENT_RIMS"


def declared_hole(group):
    diameter = None
    if None not in (group.get("boltSizeMm"), group.get("toleranceMm")):
        diameter = group["boltSizeMm"] + group["toleranceMm"]
    x, y = group.get("slottedHoleXmm"), group.get("slottedHoleYmm")
    fact = dict(kind="BOLT_GROUP", baseDiameterMm=diameter, holeType=group.get("holeType"),
                slottedHoleXmm=x, slottedHoleYmm=y)
    if (group.get("holeType") == "HOLE_TYPE_SLOTTED" and diameter is not None
            and None not in (x, y) and min(x, y) == 0 and max(x, y) > 0):
        fact.update(lengthMm=diameter+max(x, y), widthMm=diameter)
    return fact
