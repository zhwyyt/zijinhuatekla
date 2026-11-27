"""User-facing part features from staged final solids and instance connections (mm)."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
import re

import numpy as np
from shapely.geometry import Point, Polygon
from shapely.ops import unary_union

from .native_section_trial import basis
from .. import tolerances as tol


def connection_context(batch, geometry, parts):
    axes, studs = {}, set()
    if batch is None:
        return axes, studs
    manifest = json.loads((batch / "manifest.json").read_bytes())
    hashes = {f["path"]: f["sha256"] for f in manifest["files"]}
    raw = (batch / "connections.json").read_bytes()
    targets = {str(r["id"]) for r in manifest["parts"] if r["scopeRole"] == "TARGET"}
    if (manifest["batchId"] != geometry["batchId"] or targets != parts.keys()
            or sha256(raw).hexdigest() != hashes["connections.json"]
            or any(hashes.get(f"parts/{i}.json") != p["sourceSha256"] for i, p in parts.items())):
        raise ValueError("连接表与目标实例几何的批次或摘要不符")
    data = json.loads(raw)
    for group in data["boltGroups"]:
        standard = group["properties"].get("BoltStandard", {}).get("value")
        if standard == "STUD":
            studs.add(group["identity"]["id"])
            continue
        frame = group["coordinateSystem"].get("value")
        if frame:
            axis = np.cross(frame["axisX"], frame["axisY"])
            if np.linalg.norm(axis):
                axes[group["identity"]["id"]] = axis / np.linalg.norm(axis)
    return axes, studs


def _dimension(group):
    size, tolerance = group["boltSizeMm"], group["toleranceMm"]
    if size is None or tolerance is None:
        return "孔径待核"
    diameter = size + tolerance
    if group["holeType"] == "HOLE_TYPE_SLOTTED" and any(
            group[k] for k in ("slottedHoleXmm", "slottedHoleYmm")):
        length = max(group["slottedHoleXmm"] or 0, group["slottedHoleYmm"] or 0) + diameter
        return f"基准 Ø{diameter:g}，组长圆孔 {length:g}×{diameter:g} mm（本层孔型待核）"
    if group["holeType"] == "HOLE_TYPE_OVERSIZED" and group["slottedHoleXmm"]:
        return f"基准 Ø{diameter:g} mm（组设超大孔，本层尺寸待核）"
    return f"Ø{diameter:g} mm（孔组参数）"


def _hole_lands(faces):
    lands = []
    for index, face in enumerate(faces):
        normal = np.asarray(face["normal"])
        uv = basis(normal)
        origin = np.asarray(face["loops"][0]["vertices"][0])
        rings = [Polygon((np.asarray(loop["vertices"])-origin) @ uv) for loop in face["loops"]]
        outer = max(rings, key=lambda ring: ring.area)
        region = Polygon(outer.exterior, [ring.exterior for ring in rings if ring is not outer])
        lands.append((index, origin, normal, uv, region))
    return lands


def _locate_bolt(point, axis, radius, lands):
    marks = []
    if axis is None:
        return marks
    for index, origin, normal, uv, region in lands:
        cosine = normal @ axis
        if abs(cosine) < 1e-6:
            continue
        center = point + axis * (((origin-point) @ normal) / cosine)
        if not region.covers(Point((center-origin) @ uv)):
            continue
        mark = dict(face=index, center=center.tolist())
        if radius:
            # Project the nominal cylinder rim along the bolt axis onto this face.
            radial = basis(axis) * radius
            mark["radii"] = (radial-np.outer(axis, normal @ radial)/cosine).T.tolist()
        marks.append(mark)
    return marks


def _holes(part, axes, stud_ids=frozenset()):
    sites = []
    diameters = defaultdict(set)
    for g in part["boltGroups"]:
        if g["id"] in stud_ids:
            continue
        axis = axes.get(g["id"])
        for xyz in g["positions"]:
            point = np.array(xyz)
            for index, (origin, direction, specs) in enumerate(sites):
                delta = point - origin
                same_axis = (axis is not None and direction is not None
                             and abs(axis @ direction) >= tol.PARALLEL_COS)
                if (same_axis and np.linalg.norm(np.cross(delta, axis)) <= .1
                        or (direction is None or axis is None) and np.linalg.norm(delta) <= .1):
                    specs.add(_dimension(g))
                    break
            else:
                index = len(sites)
                sites.append((point, axis, {_dimension(g)}))
            nominal = None if None in (g["boltSizeMm"], g["toleranceMm"]) else g["boltSizeMm"] + g["toleranceMm"]
            diameters[index].add(nominal)
    counts = Counter()
    paired = {}
    face_numbers = {f["id"]: i for i, f in enumerate(part["finalFaces"])}
    markers = dict(rims=[], bolts=[], unlocated=0)
    has_rim = set()
    for opening in part["openings"]:
        rims = opening["rims"]
        for rim in rims:
            fi = face_numbers[rim["face"]]
            li = next(i for i, loop in enumerate(part["finalFaces"][fi]["loops"]) if loop["id"] == rim["loop"])
            markers["rims"].append([fi, li])
        shape = rims[0]["shape"]
        size = re.search(r"Ø([\d.]+)", shape)
        rectangle = re.fullmatch(r"([\d.]+) × ([\d.]+) 矩形", shape)
        if not opening["through"] or len({r["shape"] for r in rims}) > 1:
            counts["开口（贯通性或两端尺寸待核）"] += 1
            continue
        center = np.array(rims[0]["center"])
        normal = np.array(next(f["normal"] for f in part["finalFaces"] if f["id"] == rims[0]["face"]))
        matches = [i for i, (pt, axis, _) in enumerate(sites) if axis is not None
                   and all(np.linalg.norm(np.cross(np.array(r["center"])-pt, axis)) <= .1 for r in rims)]
        has_rim.update(matches)
        if not matches and sites and any(axis is None and
                np.linalg.norm(np.cross(center-pt, normal)) <= .1 for pt, axis, _ in sites):
            counts["孔口与螺栓组归属待核"] += 1
            continue
        if len(matches) == 1 and size:
            paired.setdefault(matches[0], []).append(f"Ø{size[1]} mm（实体实测）")
        elif matches:
            counts["孔口与螺栓组归属待核"] += 1
        elif size:
            counts[f"圆孔 Ø{size[1]} mm"] += 1
        elif rectangle:
            counts[f"方孔 {rectangle[1]}×{rectangle[2]} mm"] += 1
        else:
            counts[f"其他孔（{shape}，尺寸待核）"] += 1
    lands = _hole_lands(part["finalFaces"]) if len(has_rim) < len(sites) else []
    for i, (point, axis, specs) in enumerate(sites):
        measured = paired.get(i, [])
        if len(measured) == 1:
            desc = measured[0]
        elif measured or len(specs) != 1:
            desc = "同轴孔记录，尺寸待核"
        else:
            desc = next(iter(specs))
        counts[f"螺栓孔 {desc}"] += 1
        if i not in has_rim:
            diameter = next(iter(diameters[i])) if len(diameters[i]) == 1 else None
            marks = _locate_bolt(point, axis, diameter/2 if diameter else None, lands)
            if marks:
                markers["bolts"].append(marks)
            else:
                markers["unlocated"] += 1
    text = "；".join(f"{label} × {n} 个" for label, n in sorted(counts.items())) or "无孔"
    return text, markers


def _plate_normal(part):
    native = part["native"]
    n = native.get("planeNormal")
    if n is None:
        frame = part["frame"]
        n = np.cross(frame["axisX"], frame["axisY"])
    return np.asarray(n) / np.linalg.norm(n)


def _shape(part, normal):
    # Union of projected exterior rings retains notches even when lands are split.
    uv = basis(normal)
    polygons = []
    origin = np.asarray(part["finalFaces"][0]["loops"][0]["vertices"][0])
    for face in part["finalFaces"]:
        if abs(np.dot(face["normal"], normal)) < 1e-8:
            continue
        rings = [Polygon((np.asarray(loop["vertices"])-origin) @ uv) for loop in face["loops"]]
        poly = max(rings, key=lambda p: p.area)
        if poly.area > 1e-8:
            polygons.append(poly.buffer(0))
    outline = unary_union(polygons)
    if outline.geom_type != "Polygon":
        return "外形待核"
    rectangle = outline.minimum_rotated_rectangle
    return "方块" if outline.exterior.hausdorff_distance(rectangle.exterior) <= .1 else "异形"


def _unit(vector):
    vector = np.asarray(vector, dtype=float)
    length = np.linalg.norm(vector)
    return vector / length if length > 1e-9 else None


_MM = 0.1
_ANGLE = tol.PARALLEL_SIN


def _points(face):
    return np.asarray(face["loops"][0]["vertices"], dtype=float)


def _cut_section(face, axis, levels):
    """Measure a straight cut profile perpendicular to its actual edge."""
    normal = _unit(face["normal"])
    if normal is None:
        return "待复核"
    if abs(normal @ axis) <= _ANGLE or np.ptp(_points(face) @ axis) <= _MM:
        return None
    along = _unit(np.cross(normal, axis))
    if along is None:
        return None
    cross = _unit(np.cross(axis, along))
    profile = []
    for point in _points(face):
        item = np.array([point @ cross, point @ axis])
        if not any(np.linalg.norm(item - prior) <= _MM for prior in profile):
            profile.append(item)
    if len(profile) != 2:
        return "待复核"
    profile.sort(key=lambda item: item[1])
    low_point, high_point = profile
    depth = float(high_point[1] - low_point[1])
    width = float(abs(high_point[0] - low_point[0]))
    if depth <= _MM or width <= _MM:
        return None
    low, high = levels
    gaps = (float(low_point[1] - low), float(high - high_point[1]))
    if min(gaps) < -_MM or min(abs(value) for value in gaps) > _MM:
        return "待复核"
    land = max(0.0, max(gaps))
    return f"切深 {depth:.1f}、退让 {width:.1f}、钝边 {land:.1f} mm"


def _result(hits, pending):
    if hits:
        reason = "成品实体沿局部板厚斜切：" + "；".join(f"{fid}（{measure}）" for fid, measure in hits)
        if pending:
            reason += "。另需核对：" + "、".join(pending)
        return "有剖口", reason, [fid for fid, _ in hits]
    if pending:
        return "待复核", "局部厚度截面尚未定位：" + "、".join(pending), []
    return "无剖口", "已核对成品边界，未发现局部板厚方向的斜切。", []


def _inspect(face, normal, levels, hits, pending):
    cut = _cut_section(face, normal, levels)
    if cut == "待复核":
        pending.append(face["id"])
    elif cut:
        hits.append((face["id"], cut))


def _plate_bevel(part, normal):
    faces = part["finalFaces"]
    # A beam-command plate's creation frame may differ from the finished broad faces.
    if part.get("segments"):
        ids = part["segments"][0]["parallelFacesAtControlMidstation"]
        lands = [f for f in faces if f["id"] in ids]
        if lands:
            normal = _unit(max(lands, key=lambda f: abs(normal @ _unit(f["normal"])))["normal"])
    z = np.concatenate([_points(f) @ normal for f in faces])
    levels = (min(z), max(z))
    hole_walls = {wall for opening in part["openings"] for wall in opening["walls"]}
    hits, pending = [], []
    for face in faces:
        if face["id"] not in hole_walls:
            _inspect(face, normal, levels, hits, pending)
    return _result(hits, pending)


def _folded_bevel(part):
    # Midstation faces identify the actual skins of each leg, including offset paths.
    faces = {f["id"]: f for f in part["finalFaces"]}
    path = np.asarray(part["native"].get("contourPoints", []))
    width = _unit(part["frame"]["axisY"])
    panels, skins = [], set()
    holes = {wall for opening in part["openings"] for wall in opening["walls"]}
    for segment in part.get("segments", []):
        i, j = segment["controls"]
        along = _unit(path[j] - path[i])
        axis = _unit(np.cross(along, width))
        walls = [faces[k] for k in segment["parallelFacesAtControlMidstation"]]
        lands = [f for f in walls if abs(_unit(f["normal"]) @ axis) > tol.PARALLEL_COS]
        if len(lands) != 2:
            return _result([], ["折段两侧板面"])
        axis = _unit(lands[0]["normal"])
        levels = sorted(float(np.mean(_points(f) @ axis)) for f in lands)
        panels.append((lands, along, axis, levels))
        skins.update(f["id"] for f in walls)
    if not panels:
        return _result([], ["折段"])
    hits, pending, ends = [], [], []
    for fid, face in faces.items():
        if fid in skins or fid in holes:
            continue
        points = _points(face)
        # Shared vertices link a cut to the bounded panel, even at a bend.
        adjacent = []
        for lands, along, axis, levels in panels:
            count = sum(np.any(np.linalg.norm(points[:, None] - _points(f), axis=2) <= _MM) for f in lands)
            if count:
                adjacent.append((count, lands, along, axis, levels))
        if len(adjacent) != 1:
            pending.append(fid)
            continue
        count, lands, along, axis, levels = adjacent[0]
        if count == 2 and abs(_unit(face["normal"]) @ along) > _ANGLE:
            # A single closure spans the entire width and joins both skins.
            full_width = min(np.ptp(_points(f) @ width) for f in lands)
            is_trim = any(op["kind"] == "Fitting" and fid in op["faces"]
                          for op in part.get("planarOperations", []))
            square = abs(_unit(face["normal"]) @ axis) <= _ANGLE
            if (square or is_trim) and abs(np.ptp(points @ width) - full_width) <= _MM:
                ends.append(fid)
                continue
        _inspect(face, axis, levels, hits, pending)
    state, reason, bevels = _result(hits, pending)
    if ends:
        reason += " 完整折段端面：" + "、".join(ends) + "。"
    return state, reason, bevels


def _section_polygon(face, uv, origin):
    rings = [(np.asarray(loop["vertices"]) - origin) @ uv for loop in face["loops"]]
    outer = max(range(len(rings)), key=lambda i: Polygon(rings[i]).area)
    return Polygon(rings[outer], [r for i,r in enumerate(rings) if i != outer])


def _profile_bevel(part):
    axis = _unit(part["frame"]["axisX"])
    faces = part["finalFaces"]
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
            inner = [float(_points(f)[0] @ n) for f in longitudinal
                     if np.linalg.norm(_unit(f["normal"]) + n) <= _ANGLE
                     and min(_points(f) @ run) - _MM <= station <= max(_points(f) @ run) + _MM
                     and float(_points(f)[0] @ n) < plane - _MM]
            if inner:
                measure = _cut_section(face, n, (max(inner), plane))
                if measure and measure != "待复核":
                    candidates.append(measure)
        if len(set(candidates)) == 1:
            hits.append((face["id"], candidates[0]))
        else:
            pending.append(face["id"])
    state, reason, bevels = _result(hits, pending)
    if whole:
        reason += " 整截面端切：" + "、".join(whole) + "。"
    return state, reason, bevels


def part_features(part, axes, stud_ids=frozenset()):
    family, profile = part["family"], part["native"]["profile"]
    flat = family in ("直板", "轮廓板")
    n = _plate_normal(part) if flat or family == "弧形板带" else None
    if family == "弧形板带":
        match = re.match(r"PL([\d.]+)", profile)
        flat = bool(match and abs(part["spanMm"][2]-float(match[1])) <= .1)
    if flat:
        form = "平板" + ("（弧形板带）" if family == "弧形板带" else "")
    elif family == "折板":
        form = "折板"
    elif family in ("弯圆钢", "整体 H 型钢", "直型材"):
        kind = {"弯圆钢":"圆钢", "整体 H 型钢":"H 型钢"}.get(family)
        if kind is None:
            kind = "槽钢" if profile.startswith("C") else profile
        form = f"型材（{kind} {profile}）" if kind != profile else f"型材（{profile}）"
    else:
        form = f"{family}（基本形态待核）"
    if flat:
        bevel, reason, bevels = _plate_bevel(part, n)
    elif family == "折板":
        bevel, reason, bevels = _folded_bevel(part)
    elif family in ("整体 H 型钢", "直型材"):
        bevel, reason, bevels = _profile_bevel(part)
    else:
        bevel, reason, bevels = _result([], ["该基本形态的局部材料截面"])
    holes, markers = _holes(part, axes, stud_ids)
    return dict(shape=_shape(part, n) if flat else "异形", holes=holes, holeMarkers=markers,
                form=form, bevel=bevel, bevelReason=reason,
                bevelFaceIndices=[i for i, f in enumerate(part["finalFaces"]) if f["id"] in bevels])
