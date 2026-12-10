"""Global material support and the finite surfaces of a measured plate segment."""
import numpy as np

from .. import tolerances as tol


def exterior_index(face):
    loops = face["loops"]
    if len(loops) == 1:
        return 0

    def area_vector_length(loop):
        points = np.asarray(loop["vertices"], dtype=float)
        points = points - points[0]
        return np.linalg.norm(np.cross(points, np.roll(points, -1, axis=0)).sum(axis=0))

    return max(range(len(loops)), key=lambda i: area_vector_length(loops[i]))


def material_support(points):
    if not len(points):
        return dict(materialVertices=[], boundsGlobalMm=None)
    return dict(materialVertices=np.unique(points, axis=0).tolist(),
                boundsGlobalMm=[points.min(axis=0).tolist(), points.max(axis=0).tolist()])


def panel_boundaries(panel, faces):
    """Use only the L2-designated faces. Loop and face ids refer to the source snapshot."""
    surfaces = {}
    for fid in panel.get("broadFaceIds", []):
        face = faces[fid]
        rings = face["loops"]
        outer = exterior_index(face)
        surfaces[fid] = dict(outerLoopId=rings[outer].get("id", outer), outerIndex=outer,
                             rings=[loop["vertices"] for loop in rings])
    return surfaces


def measured_vertices(part):
    pts = part.get("localGeometry", {}).get("materialVertices")
    if pts is None:
        raise ValueError(f"{part.get('id', '?')} 缺少单件实材顶点，请重建单件几何")
    return np.asarray(pts)


def axial_overhang(points, body_points, direction):
    """How far a part runs past either end of the body along the member axis (negative: stays inside)."""
    axis = np.asarray(direction, float)
    axis = axis / np.linalg.norm(axis)
    part, body = np.asarray(points) @ axis, np.asarray(body_points) @ axis
    before, after = float(body.min() - part.min()), float(part.max() - body.max())
    return dict(overhangMm=max(before, after), endSide="START" if before >= after else "END",
                bodyRangeMm=[float(body.min()), float(body.max())], partRangeMm=[float(part.min()), float(part.max())])


def end_position(part, body_vertices, direction):
    """Compare all body material with the two outside planes of this one plate."""
    regions = part.get("localGeometry", {}).get("regions", [])
    if len(regions) != 1 or not regions[0].get("thicknessMm"):
        return dict(status="UNAVAILABLE", reason="板段缺少实测厚度")
    panel = regions[0]
    normal = panel.get("plateNormal")
    local = part["localGeometry"]
    if normal is None or not local.get("materialVertices") or not local.get("facePlanes"):
        return dict(status="UNAVAILABLE", reason="缺少板段法向、实材范围或面法向")
    if any(not len(points) for points in body_vertices.values()) or not body_vertices:
        return dict(status="UNAVAILABLE", reason="缺少主体实材范围")
    n = np.asarray(normal)
    along = float(abs(n @ direction))
    plane_ids = [fid for fid, face in local["facePlanes"].items()
                 if abs(np.dot(face["normal"], n)) >= tol.PARALLEL_COS]
    # A common local origin avoids subtracting two large global station values.
    points = measured_vertices(part)
    origin = points[0]
    levels = (points - origin) @ n
    lo, hi = float(levels.min()), float(levels.max())
    extents = {pid: (points - origin) @ n for pid, points in body_vertices.items()}
    below = max(float(extent.max()) for extent in extents.values()) - lo
    above = hi - min(float(extent.min()) for extent in extents.values())
    return dict(status="MEASURED", regionId=panel["regionId"], bodyIds=sorted(body_vertices),
                faceIds=plane_ids, transverseToAxis=along >= .5, axisNormalCos=along,
                belowOverrunMm=below, aboveOverrunMm=above, tolerance="COPLANAR_MM",
                bodyOnOneSide=min(below, above) <= tol.COPLANAR_MM)


def verify_probe_vertices(loops, part):
    """Compare supplemental acquisition against frozen material, independent of face order."""
    measured = np.asarray([v for face in loops for ring in face["loops"] for v in ring])
    return np.array_equal(np.unique(measured.round(4), axis=0),
                          np.unique(measured_vertices(part).round(4), axis=0))


def plate_panel(part):
    regions = part.get("localGeometry", {}).get("regions", [])
    if len(regions)==1:
        r = regions[0]
        if r.get("plateNormal") is not None and r.get("broadFaceIds") and r.get("thicknessMm"):
            return r


def is_plate_part(part):
    """Plate families, and a strip modelled along a curved path that measures as one flat plate
    (T2-4GKL-1 T2-4B-334: a half ring drawn as a polybeam)."""
    return part["family"] in ("直板", "轮廓板") or (part["family"] == "弧形板带" and plate_data(part) is not None)


def plate_data(part):
    panel = plate_panel(part)
    if panel is None:
        return None
    fid = panel["broadFaceIds"][0]
    local = part["localGeometry"]
    surfaces = panel.get("broadSurfaces", {})
    if fid not in surfaces or not local.get("facePlanes") or not local.get("materialVertices"):
        return None
    surface = surfaces[fid]
    return dict(normal=np.asarray(panel["plateNormal"]), thickness=panel["thicknessMm"],
                outline=np.asarray(surface["rings"][surface["outerIndex"]]), points=measured_vertices(part),
                faces=local["facePlanes"], broadSurfaces=surfaces)
