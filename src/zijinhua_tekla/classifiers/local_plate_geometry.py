"""Final polygonal shell -> complete prism -> local plate geometry, without role labels."""
import numpy as np
from shapely.geometry import LineString, Point, Polygon, mapping, box
from shapely.ops import unary_union

from ..geometry_facts.sections import basis

TOL = 0.1
ANGLE = 0.01
NUM = 1e-6


def _angle(a, b, unoriented=True):
    cosine = float(np.dot(a, b) / (np.linalg.norm(a)*np.linalg.norm(b)))
    return float(np.rad2deg(np.arccos(np.clip(abs(cosine) if unoriented else cosine, -1, 1))))


def _canonical(axis):
    return axis if axis[np.argmax(np.abs(axis))] >= 0 else -axis


def _clean_ring(coords):
    points = [np.array(p, float) for p in list(coords)[:-1]]
    changed = True
    while changed and len(points) > 3:
        changed = False
        for i, point in enumerate(points):
            if LineString([points[i-1], points[(i+1) % len(points)]]).distance(Point(point)) <= NUM:
                points.pop(i)
                changed = True
                break
    return [p.tolist() for p in points]


def _region(loops):
    result = Polygon()
    for loop in loops:
        ring = Polygon(np.round(loop/NUM)*NUM)
        if not ring.is_valid or ring.area <= NUM*NUM:
            raise ValueError("INVALID_PROJECTED_RING")
        result = result.symmetric_difference(ring)
    return result


def _match_regions(a, b):
    distance = float(a.boundary.hausdorff_distance(b.boundary))
    difference = float(a.symmetric_difference(b).area)
    return distance <= TOL and difference <= TOL*max(a.length, b.length), distance, difference


def _prism(part, normal):
    origin = part["points"].mean(axis=0)
    uv = basis(normal)
    levels = (part["points"]-origin) @ normal
    low, high = float(levels.min()), float(levels.max())
    if high-low <= TOL:
        raise ValueError("DEGENERATE_DEPTH")
    caps, cap_ids, sides = [[], []], [[], []], []
    for face in part["faces"]:
        xyz = np.concatenate(face["loops"])
        heights = (xyz-origin) @ normal
        if _angle(face["normal"], normal) <= ANGLE:
            index = 0 if np.max(np.abs(heights-low)) <= TOL else 1
            level = (low, high)[index]
            if np.max(np.abs(heights-level)) > TOL:
                raise ValueError("FACE_AT_INTERMEDIATE_DEPTH")
            caps[index].append(_region([(loop-origin) @ uv for loop in face["loops"]]))
            cap_ids[index].append(face["id"])
        elif abs(float(face["normal"] @ normal)) <= np.sin(np.deg2rad(ANGLE)):
            sides.append(face)
        else:
            raise ValueError("NON_EXTRUDED_FACE")
    if not all(caps):
        raise ValueError("MISSING_END_REGION")
    lower, upper = unary_union(caps[0]), unary_union(caps[1])
    if not isinstance(lower, Polygon) or not isinstance(upper, Polygon):
        raise ValueError("MULTIPLE_SECTION_COMPONENTS")
    matched, cap_distance, cap_difference = _match_regions(lower, upper)
    if not matched:
        raise ValueError("OPPOSITE_END_REGIONS_DIFFER")
    lower = Polygon(_clean_ring(lower.exterior.coords), [_clean_ring(r.coords) for r in lower.interiors])
    edge_records = []
    for ring in [lower.exterior, *lower.interiors]:
        points = list(ring.coords)
        for a, b in zip(points, points[1:]):
            edge_records.append({"a": np.array(a), "b": np.array(b), "faces": [], "regions": []})
    for face in sides:
        projected = (np.concatenate(face["loops"])-origin) @ uv
        matches = [edge for edge in edge_records if max(LineString([edge["a"], edge["b"]]).distance(Point(p)) for p in projected) <= TOL]
        if len(matches) != 1:
            raise ValueError("SIDE_FACE_BOUNDARY_ATTRIBUTION_AMBIGUOUS")
        edge = matches[0]
        tangent = (edge["b"]-edge["a"])/np.linalg.norm(edge["b"]-edge["a"])
        loops = [np.column_stack((((loop-origin) @ uv-edge["a"]) @ tangent,
                                  (loop-origin) @ normal-low)) for loop in face["loops"]]
        edge["regions"].append(_region(loops))
        edge["faces"].append(face["id"])
    errors = []
    for edge in edge_records:
        if not edge["regions"]:
            raise ValueError("MISSING_EXTRUSION_SIDE")
        actual = unary_union(edge["regions"])
        expected = box(0, 0, np.linalg.norm(edge["b"]-edge["a"]), high-low)
        matched, deviation, difference = _match_regions(actual, expected)
        if not matched:
            raise ValueError("SIDE_FACE_REGION_DOES_NOT_COVER_EXTRUSION")
        errors.append({"faceIds": edge["faces"], "boundaryDeviationMm": deviation, "areaDifferenceMm2": difference})
    return {"origin": origin, "normal": normal, "uv": uv, "low": low, "high": high,
            "region": lower, "capFaceIds": cap_ids, "edges": edge_records,
            "proof": {"capBoundaryDeviationMm": cap_distance, "capAreaDifferenceMm2": cap_difference,
                      "sideChecks": errors, "allFacesAccounted": True}}


def _strips(region):
    if region.interiors:
        return []
    points = _clean_ring(region.exterior.coords)
    if len(points) < 6 or len(points) % 2:
        return []
    half, results = len(points)//2, []
    for i in range(len(points)):
        ring = points[i:]+points[:i]
        a, b = np.array(ring[:half]), np.array(ring[half:][::-1])
        middle = (a+b)/2
        if tuple(middle[0]) > tuple(middle[-1]):
            a, b, middle = a[::-1], b[::-1], middle[::-1]
        path = LineString(middle)
        lengths = np.linalg.norm(np.diff(middle, axis=0), axis=1)
        thickness = float(np.linalg.norm(a[0]-b[0]))
        if not path.is_simple or thickness <= TOL or np.min(lengths) <= thickness+TOL:
            continue
        if abs(np.linalg.norm(a[-1]-b[-1])-thickness) > TOL:
            continue
        valid = True
        for j in range(half-1):
            da, db = a[j+1]-a[j], b[j+1]-b[j]
            if min(np.linalg.norm(da), np.linalg.norm(db)) <= NUM or _angle(da, db, False) > ANGLE:
                valid = False
                break
            offset = b[j]-a[j]
            distance = abs(da[0]*offset[1]-da[1]*offset[0])/np.linalg.norm(da)
            if abs(distance-thickness) > TOL:
                valid = False
                break
        if not valid:
            continue
        directions = np.diff(middle, axis=0)/lengths[:, None]
        angles = [_angle(left, right, False) for left, right in zip(directions, directions[1:])]
        if max(angles, default=0) <= ANGLE:
            continue
        reconstructed = path.buffer(thickness/2, cap_style=2, join_style=2)
        matched, deviation, difference = _match_regions(region, reconstructed)
        if not matched:
            continue
        if any(LineString(r["middle"]).hausdorff_distance(path) <= NUM for r in results):
            continue
        results.append({"a": a, "b": b, "middle": middle, "thickness": thickness, "angles": angles,
                        "boundaryDeviationMm": deviation, "areaDifferenceMm2": difference})
    return results


def _rectangle_axes(region):
    corners = np.array(region.minimum_rotated_rectangle.exterior.coords)[:4]
    edges = np.diff(np.vstack([corners, corners[0]]), axis=0)[:2]
    lengths = np.linalg.norm(edges, axis=1)
    order = np.argsort(-lengths)
    return edges[order]/lengths[order, None], lengths[order]


def _world(prism, points, level):
    return (prism["origin"] + np.asarray(points) @ prism["uv"].T + level*prism["normal"]).tolist()


def _support_faces(prism, a, b):
    line = LineString([a, b])
    return sorted({face for edge in prism["edges"]
                   if max(line.distance(Point(edge["a"])), line.distance(Point(edge["b"]))) <= TOL
                   for face in edge["faces"]})


def analyze_local_plate_geometry(part):
    result = {"schema": "localPlateGeometry.v1", "partId": part["partId"], "position": part.get("position"),
              "sourceScope": "FINAL_SOLID", "shapeState": "UNRESOLVED", "shapeType": "UNRESOLVED",
              "localSegments": [], "foldRelations": [], "diagnostics": [], "bodyGroupingAllowed": False,
              "limits": ["Final polygonal geometry only; not proof of bending process or bend radius",
                         "Local segments reference one parent part; no new Tekla parts or developed lengths"]}
    if part["state"] != "PLANAR_SHELL_READY":
        return dict(result, reason="FINAL_GEOMETRY_UNAVAILABLE")
    axes, prisms = [], []
    for face in sorted(part["faces"], key=lambda f: f["id"]):
        normal = _canonical(face["normal"])
        if any(_angle(normal, existing) <= ANGLE for existing in axes):
            continue
        axes.append(normal)
        try:
            prisms.append(_prism(part, normal))
        except ValueError as error:
            result["diagnostics"].append({"candidateNormal": normal.tolist(), "reason": str(error)})
    flat, folded = [], []
    for prism in prisms:
        axes_2d, spans = _rectangle_axes(prism["region"])
        depth = prism["high"]-prism["low"]
        if depth < min(spans)-TOL:
            flat.append((prism, axes_2d, spans))
        for strip in _strips(prism["region"]):
            if depth > strip["thickness"]+TOL:
                folded.append((prism, strip))
    if len(folded) > 1 or (folded and flat) or len(flat) > 1:
        return dict(result, shapeState="AMBIGUOUS", reason="MULTIPLE_COMPLETE_GEOMETRIC_INTERPRETATIONS")
    if folded:
        prism, strip = folded[0]
        depth = prism["high"]-prism["low"]
        for i, (start, end) in enumerate(zip(strip["middle"], strip["middle"][1:])):
            length = float(np.linalg.norm(end-start))
            direction = prism["uv"] @ ((end-start)/length)
            side_a, side_b = strip["a"][i:i+2], strip["b"][i:i+2]
            section = [side_a[0], side_a[1], side_b[1], side_b[0]]
            normal = np.cross(direction, prism["normal"])
            row = {"localSegmentId": f"{part['partId']}:panel-{i+1}", "parentPartId": part["partId"],
                   "plateNormal": normal.tolist(), "pathDirection": direction.tolist(),
                   "widthDirection": prism["normal"].tolist(), "widthMm": depth, "centerPathLengthMm": length,
                   "sideLengthsMm": [float(np.linalg.norm(side_a[1]-side_a[0])), float(np.linalg.norm(side_b[1]-side_b[0]))],
                   "centerPath": _world(prism, [start, end], (prism["low"]+prism["high"])/2),
                   "regionCaps": [_world(prism, section, level) for level in (prism["low"], prism["high"])],
                   "broadFaceIds": [_support_faces(prism, *side_a), _support_faces(prism, *side_b)],
                   "directionState": "NON_UNIQUE" if abs(length-depth) <= TOL else "LOCAL_RECTANGLE_EXTENT_CANDIDATE"}
            row["longDirectionCandidate"] = None if row["directionState"] == "NON_UNIQUE" else (direction if length > depth else prism["normal"]).tolist()
            result["localSegments"].append(row)
        for i, angle in enumerate(strip["angles"]):
            boundary = [strip["a"][i+1], strip["b"][i+1]]
            result["foldRelations"].append({
                "segmentIds": [result["localSegments"][i]["localSegmentId"],
                               result["localSegments"][i+1]["localSegmentId"]],
                "parentPartId": part["partId"], "directionChangeDeg": angle,
                "relationType": "SAME_PART_GEOMETRIC_FOLD",
                "sharedPartitionCaps": [_world(prism, boundary, level) for level in (prism["low"], prism["high"])]})
        result.update(shapeState="SUPPORTED", shapeType="FOLDED_PLATE_GEOMETRY", thicknessMm=strip["thickness"],
                      foldAnglesDeg=strip["angles"], widthMm=depth, prismProof=prism["proof"],
                      stripProof={k: strip[k] for k in ("boundaryDeviationMm", "areaDifferenceMm2")},
                      capFaceIds=prism["capFaceIds"])
    elif flat:
        prism, axes_2d, spans = flat[0]
        directions = [prism["uv"] @ axis for axis in axes_2d]
        result.update(shapeState="SUPPORTED", shapeType="FLAT_PLATE_GEOMETRY",
                      thicknessMm=prism["high"]-prism["low"], prismProof=prism["proof"],
                      capFaceIds=prism["capFaceIds"], sectionRegion=mapping(prism["region"]))
        result["localSegments"] = [{"localSegmentId": f"{part['partId']}:panel-1", "parentPartId": part["partId"],
                                    "plateNormal": prism["normal"].tolist(), "inPlaneDirections": [a.tolist() for a in directions],
                                    "projectedSpansMm": spans.tolist(), "broadFaceIds": prism["capFaceIds"],
                                    "directionState": "NON_UNIQUE" if abs(spans[0]-spans[1]) <= TOL else "BOUNDING_RECTANGLE_CANDIDATE",
                                    "longDirectionCandidate": directions[0].tolist() if abs(spans[0]-spans[1]) > TOL else None,
                                    "regionOrigin": prism["origin"].tolist(), "regionAxes": prism["uv"].tolist(),
                                    "normalLevelsMm": [prism["low"], prism["high"]], "sectionRegion": mapping(prism["region"])}]
    else:
        result["reason"] = "NO_UNIQUE_COMPLETE_PLATE_INTERPRETATION"
    return result
