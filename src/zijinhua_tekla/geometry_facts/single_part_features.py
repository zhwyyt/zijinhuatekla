"""Single-part outline and cut facts, measured on final material in millimetres."""
import numpy as np
from shapely.geometry import Polygon
from shapely.ops import unary_union

from .. import tolerances as tol
from .sections import NUM, basis


def flat_outline(part, normal):
    # Union of projected exterior rings retains notches even when lands are split.
    uv = basis(normal)
    polygons = []
    source_faces = []
    origin = np.asarray(part["finalFaces"][0]["loops"][0]["vertices"][0])
    for face in part["finalFaces"]:
        if abs(np.dot(face["normal"], normal)) < 1e-8:
            continue
        rings = [Polygon((np.asarray(loop["vertices"])-origin) @ uv) for loop in face["loops"]]
        poly = max(rings, key=lambda p: p.area)
        if poly.area > 1e-8:
            polygons.append(poly.buffer(0))
            source_faces.append(face["id"])
    outline = unary_union(polygons)
    if outline.geom_type != "Polygon":
        return dict(shape="外形待核", faceIds=source_faces)
    rectangle = outline.minimum_rotated_rectangle
    rectangular = outline.exterior.hausdorff_distance(rectangle.exterior) <= tol.COPLANAR_MM
    # A block also keeps one thickness: faces parallel to the plate sit on two levels only.
    levels = []
    for face in part["finalFaces"]:
        if abs(np.dot(face["normal"], normal)) >= tol.PARALLEL_COS:
            level = float(np.mean(np.asarray(face["loops"][0]["vertices"]) @ normal))
            if all(abs(level - other) > tol.COPLANAR_MM for other in levels):
                levels.append(level)
    result = dict(shape="方块" if rectangular and len(levels) <= 2 else "异形",
                  faceIds=source_faces, projectionOrigin=origin.tolist(), axes=uv.T.tolist(),
                  exteriorMm=list(map(list, outline.exterior.coords)), faceLevelsMm=sorted(levels))
    if rectangular and len(levels) > 2:
        result["reason"] = "外轮廓为矩形，但板面有多个厚度层位"
    return result


def _unit(vector):
    vector = np.asarray(vector, dtype=float)
    length = np.linalg.norm(vector)
    return vector / length if length > 1e-9 else None


_MM = tol.SNAP_MM
_ANGLE = tol.PARALLEL_SIN


def _points(face):
    return np.asarray(face["loops"][0]["vertices"], dtype=float)


def _cut_section(face, axis, levels, skins=()):
    """Measure the inclined boundary in a local material-thickness section."""
    normal = _unit(face["normal"])
    if normal is None:
        return "切面法向缺失"
    points = _points(face)
    cosine = abs(normal @ axis)
    if cosine <= _ANGLE or cosine >= tol.PARALLEL_COS or np.ptp(points @ axis) <= NUM:
        return None
    along = _unit(np.cross(normal, axis))
    if along is None:
        return None
    cross = _unit(np.cross(axis, along))
    profile = np.column_stack((points @ cross, points @ axis))
    lo, hi = np.argmin(profile[:, 1]), np.argmax(profile[:, 1])
    ends = profile[[lo, hi]]
    depth = float(ends[1, 1] - ends[0, 1])
    setback = float(abs(ends[1, 0] - ends[0, 0]))
    if setback <= NUM:
        return None
    # Match the two finite ridges. Keep a stepped or varying cut unresolved, except a single plane
    # whose ridges only run out beyond their common span (rounded or sniped ends of one bevel).
    resolution = min(_MM, np.linalg.norm(ends[1]-ends[0]) / 4)
    distance = np.linalg.norm(profile[:, None]-ends, axis=2)
    off = distance.min(axis=1) > resolution
    varying = bool(off.any())
    if varying:
        run = points @ along
        ridges = [run[distance[:, k] <= resolution] for k in (0, 1)]
        if min(len(r) for r in ridges) < 2 or np.max(np.abs((points - points[0]) @ normal)) > _MM:
            return "切面沿边的厚度截面不一致"
        start, end = max(r.min() for r in ridges), min(r.max() for r in ridges)
        if end - start <= resolution or np.any((run[off] >= start - resolution) & (run[off] <= end + resolution)):
            return "切面沿边的厚度截面不一致"
    # Evaluate the already identified reference surfaces at this cut. Their
    # separation at the panel witness may differ on a slightly tapered plate.
    references = sorted(skins, key=lambda skin: np.mean(_points(skin) @ axis))
    if references:
        levels = []
        for point, skin in zip(points[[lo, hi]], references, strict=True):
            n = np.asarray(skin["normal"])
            vertices = _points(skin)
            offset = (vertices[0]-point) @ n / (axis @ n)
            if np.min(np.linalg.norm(vertices-point, axis=1)) <= NUM:
                offset = 0.0  # A shared final-solid vertex locates the side directly.
            levels.append(float(point @ axis + offset))
    gaps = [float(ends[0, 1]-levels[0]), float(levels[1]-ends[1, 1])]
    sides = [name for name, gap in zip(("LOW", "HIGH"), gaps) if abs(gap) <= NUM]
    extent_known = bool(sides) and min(gaps) >= -NUM
    return dict(faceId=face["id"], thicknessAxis=axis.tolist(), thicknessLevelsMm=list(levels),
                referenceFaceIds=[f["id"] for f in references], thicknessMm=float(levels[1]-levels[0]),
                depthMm=depth, setbackMm=setback, landMm=max(0., max(gaps)) if extent_known else None,
                reachedSides=sides if extent_known else [], sideOffsetsMm=gaps,
                sectionPoints=[points[lo].tolist(), points[hi].tolist()], depthVariesAlongEdge=varying)


def _inspect(face, normal, levels, panel, skins, hits, pending, scope="LOCAL_EDGE"):
    cut = _cut_section(face, normal, levels, skins)
    if isinstance(cut, str):
        pending.append(f"{panel['regionId']} {face['id']}（{cut}）")
    elif cut:
        hits.append(dict(cut, scope=scope, regionId=panel["regionId"]))


def _plate_cuts(part, panel):
    faces = part["finalFaces"]
    if "thicknessLevelsMm" not in panel:
        return dict(faces=[], unresolved=[panel.get("reason", "缺少板面厚度事实")])
    normal = np.asarray(panel["plateNormal"])
    levels = panel["thicknessLevelsMm"]
    skins = [f for f in faces if f["id"] in panel["broadFaceIds"]]
    hole_walls = {wall for opening in part["openings"] for wall in opening["walls"]}
    hits, pending = [], []
    for face in faces:
        if face["id"] not in hole_walls and face["id"] not in panel["broadFaceIds"]:
            _inspect(face, normal, levels, panel, skins, hits, pending)
    return dict(faces=hits, unresolved=pending)


def _folded_cuts(part):
    # Use the face IDs and measured thickness levels produced for each leg.
    faces = {f["id"]: f for f in part["finalFaces"]}
    panels, skins, pending, uncertain_faces = [], set(), [], set()
    holes = {wall for opening in part["openings"] for wall in opening["walls"]}
    for panel, segment in zip(part["localGeometry"]["regions"], part["segments"], strict=True):
        if "thicknessLevelsMm" not in panel:
            uncertain_faces.update(panel["finalFaceIds"])
            pending.append(f"{panel['regionId']}：{panel.get('reason', '折段两侧板面待核')}")
            continue
        axis = np.asarray(panel["plateNormal"])
        along = np.asarray(panel["candidates"][0]["axis"])
        width = np.cross(axis, along)
        lands = [faces[k] for k in panel["broadFaceIds"]]
        panels.append((lands, along, width, axis, panel))
        skins.update(panel["broadFaceIds"])
        # Coplanar side walls are longitudinal closures of this panel.
        for fid in segment["parallelFacesAtControlMidstation"]:
            if abs(np.dot(faces[fid]["normal"], width)) >= tol.PARALLEL_COS:
                skins.add(fid)
    if not panels:
        return dict(faces=[], unresolved=pending or ["折段两侧板面"])
    hits, ends = [], []
    for fid, face in faces.items():
        if fid in skins or fid in holes or fid in uncertain_faces:
            continue
        points = _points(face)
        # Shared vertices link a cut to the bounded panel, even at a bend.
        adjacent = []
        for lands, along, width, axis, panel in panels:
            count = sum(np.any(np.linalg.norm(points[:, None] - _points(f), axis=2) <= _MM) for f in lands)
            if count:
                adjacent.append((count, lands, along, width, axis, panel))
        if len(adjacent) != 1:
            pending.append(fid)
            continue
        count, lands, along, width, axis, panel = adjacent[0]
        scope = "LOCAL_EDGE"
        if count == 2 and abs(_unit(face["normal"]) @ along) > _ANGLE:
            # A single closure spans the entire width and joins both skins.
            full_width = min(np.ptp(_points(f) @ width) for f in lands)
            square = abs(_unit(face["normal"]) @ axis) <= _ANGLE
            spans_width = abs(np.ptp(points @ width) - full_width) <= _MM
            fitting = any(op["kind"] == "Fitting" and fid in op["faces"]
                          for op in part.get("planarOperations", []))
            if spans_width and (square or fitting):
                ends.append(fid)
                scope = "WHOLE_PANEL_END"
        _inspect(face, axis, panel["thicknessLevelsMm"], panel, lands, hits, pending, scope)
    return dict(faces=hits, unresolved=pending, fullEndFaceIds=ends)


def _section_polygon(face, uv, origin):
    rings = [(np.asarray(loop["vertices"]) - origin) @ uv for loop in face["loops"]]
    outer = max(range(len(rings)), key=lambda i: Polygon(rings[i]).area)
    return Polygon(rings[outer], [r for i,r in enumerate(rings) if i != outer])


def _profile_cuts(part):
    axis = _unit(part["frame"]["axisX"])
    faces = part["finalFaces"]
    by_id = {f["id"]: f for f in faces}
    uv = basis(axis)
    origin = _points(faces[0])[0]
    longitudinal, ends = [], []
    for face in faces:
        if abs(_unit(face["normal"]) @ axis) <= _ANGLE:
            longitudinal.append(face)
        else:
            ends.append(face)
    square = [f for f in ends if np.ptp(_points(f) @ axis) <= _MM]
    caps = [_section_polygon(f, uv, origin) for f in square]
    hits, pending, whole = [], [], []
    for face in ends:
        if any(face is f for f in square):
            continue
        shape = _section_polygon(face, uv, origin)
        if any(shape.is_valid and cap.is_valid and shape.boundary.hausdorff_distance(cap.boundary) <= _MM
               for cap in caps):
            whole.append(face["id"])
            continue
        # At a local cut find the outer skin sharing its edge and the opposite
        # wall skin behind it. A rolled corner or unsupported section stays open.
        points = _points(face)
        candidates = []
        for skin in longitudinal:
            n = _unit(skin["normal"])
            if abs(n @ _unit(face["normal"])) <= _ANGLE:
                continue
            plane = float(_points(skin)[0] @ n)
            if np.min(abs(points @ n - plane)) > _MM or np.max(points @ n) > plane + _MM:
                continue
            if np.count_nonzero(np.min(np.linalg.norm(points[:, None] - _points(skin), axis=2), axis=1) <= _MM) < 2:
                continue
            # The two wall surfaces must overlap along the run of this edge.
            run = _unit(np.cross(axis, n))
            station = float((min(points @ run) + max(points @ run))/2)
            inner = [(float(_points(f)[0] @ n), f["id"]) for f in longitudinal
                     if np.linalg.norm(_unit(f["normal"]) + n) <= _ANGLE
                     and min(_points(f) @ run) - _MM <= station <= max(_points(f) @ run) + _MM
                     and float(_points(f)[0] @ n) < plane - _MM]
            if inner:
                level, inner_id = max(inner)
                # Both skins of the same wall can witness this cut in opposite directions.
                axis_sign = 1 if n[np.argmax(abs(n))] >= 0 else -1
                measure = _cut_section(face, axis_sign*n, sorted((axis_sign*level, axis_sign*plane)),
                                       [by_id[inner_id], skin])
                if isinstance(measure, dict):
                    candidates.append(dict(measure, scope="LOCAL_EDGE"))
        if candidates:
            first = candidates[0]
            same_wall = all(np.allclose(first["thicknessAxis"], c["thicknessAxis"], atol=NUM, rtol=0)
                            and first["reachedSides"] == c["reachedSides"]
                            and np.allclose(first["thicknessLevelsMm"], c["thicknessLevelsMm"], atol=NUM, rtol=0)
                            for c in candidates[1:])
            if same_wall:
                hits.append(first)
                continue
        pending.append(face["id"])
    return dict(faces=hits, unresolved=pending, wholeSectionEndFaceIds=whole)


def geometry_features(part):
    family, profile = part["family"], part["native"]["profile"]
    flat = family in ("直板", "轮廓板")
    regions = part["localGeometry"]["regions"]
    panel = regions[0] if regions else {}
    n = panel.get("plateNormal")
    if family == "弧形板带":
        flat = ("thicknessMm" in panel and
                abs(panel["thicknessMm"] - panel["nominalThicknessMm"]) <= tol.ARC_STRIP_FLAT_MM and
                panel["thicknessExtentDeviationMm"] <= tol.ARC_STRIP_FLAT_MM)
    if flat:
        form = "平板" + ("（弧形板带）" if family == "弧形板带" else "")
    elif family == "折板":
        form = "折板"
    elif family in ("直板", "轮廓板", "弧形板带"):
        form = family
    else:
        form = f"型材（原生规格 {profile}）" if regions else f"{family}（成品形态待核）"
    if flat:
        cuts = _plate_cuts(part, panel)
    elif family == "折板":
        cuts = _folded_cuts(part)
    elif family in ("整体 H 型钢", "直型材"):
        cuts = _profile_cuts(part)
    else:
        cuts = dict(faces=[], unresolved=["该基本形态的局部材料截面待核"])
    outline = flat_outline(part, np.asarray(n)) if flat and n is not None else None
    shape = outline["shape"] if outline else ("外形待核" if flat else "异形")
    if family in ("直板", "轮廓板", "折板", "弧形板带"):
        form_evidence = dict(regions=[r["regionId"] for r in regions if r.get("broadFaceIds")],
                             source="最终实体局部板面及原生路径或轮廓")
        if flat and n is None:
            form = "原生板件，成品板面待核"
    else:
        form_evidence = dict(source="原生建模路径及声明规格", profile=profile,
                             sectionRegions=[r["regionId"] for r in regions
                                             if r.get("section", {}).get("status") == "SECTION_READY"])
    return dict(shape=shape, form=form, faceIds=[f["id"] for f in part["finalFaces"]], formEvidence=form_evidence, flatOutline=outline, thicknessCuts=cuts)
