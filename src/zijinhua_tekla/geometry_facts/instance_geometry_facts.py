"""Unranked directional support of one accepted final-geometry instance."""
import numpy as np
from shapely.geometry import LineString, Polygon, mapping, shape

from .material_boundary import exterior_index, material_support, panel_boundaries
from .sections import basis, slice_part
from .. import tolerances as tol


COS = tol.PARALLEL_COS


def unit(vector):
    vector = np.asarray(vector, float)
    return vector / np.linalg.norm(vector)


def candidate(axis, points, origin, source):
    axis = unit(axis)
    if axis[np.argmax(abs(axis))] < 0:
        axis = -axis
    values = (points-origin) @ axis
    lo, hi = int(values.argmin()), int(values.argmax())
    return dict(axis=axis.tolist(), source=source,
                intervalMm=[float(values[lo]), float(values[hi])],
                spanMm=float(values[hi]-values[lo]),
                limitPoints=[points[lo].tolist(), points[hi].tolist()])


def face_points(faces):
    return np.array([v for f in faces for loop in f["loops"] for v in loop["vertices"]])


def clip_ring(points, anchor, normal):
    result = []
    for p, q in zip(points, np.roll(points, -1, axis=0)):
        s, t = (p-anchor)@normal, (q-anchor)@normal
        if s >= 0:
            result.append(p)
        if (s < 0 < t) or (t < 0 < s):
            result.append(p+(q-p)*(s/(s-t)))
    return np.asarray(result)


def segment_region(faces, limits):
    points, ids = [], []
    for face in faces:
        # Linear projection extrema lie on the outside boundary of each face.
        ring = np.asarray(face["loops"][0]["vertices"])
        for anchor, normal in limits:
            if len(ring):
                ring = clip_ring(ring, anchor, normal)
        if len(ring):
            points.extend(ring)
            ids.append(face["id"])
    return np.asarray(points), ids


def footprint(face, origin, axes):
    rings = [(np.asarray(loop["vertices"]) - origin) @ axes for loop in face["loops"]]
    outer = exterior_index(face)
    return Polygon(rings[outer], [r for i, r in enumerate(rings) if i != outer])


def panel_surfaces(faces, points, along, midpoint, nominal, width, plane_hint=None):
    """Measure opposing finite lands at a point inside their common footprint."""
    options = []
    for f in sorted(faces, key=lambda item: item["id"]):
        n = unit(f["normal"])
        if plane_hint is not None and abs(n @ plane_hint) < COS:
            continue
        if along is not None and abs(n @ along) > tol.PARALLEL_SIN:
            continue
        options.append((f, n))
    pairs = []
    for i, (a, na) in enumerate(options):
        for b, nb in options[i+1:]:
            if na @ nb > -COS:
                continue
            normal = unit(na - nb)
            if normal[np.argmax(abs(normal))] < 0:
                normal = -normal
            if along is None:
                uv = basis(normal)
            else:
                tangent = unit(along - normal*(normal @ along))
                uv = np.stack([tangent, np.cross(normal, tangent)], axis=1)
            pa, pb = footprint(a, midpoint, uv), footprint(b, midpoint, uv)
            if not (pa.is_valid and pb.is_valid):
                continue
            shared = pa.intersection(pb)
            if shared.area <= 1e-8:
                continue
            if along is not None:
                _, low, _, high = shared.bounds
                station = shared.intersection(LineString([(0,low-1), (0,high+1)]))
                if station.length <= 1e-8:
                    continue
                sample = station.interpolate(0.5, normalized=True)
            else:
                sample = shared.representative_point()
            witness = midpoint + uv @ np.array(sample.coords[0])
            levels = []
            for face, face_normal in ((a, na), (b, nb)):
                anchor = np.asarray(face["loops"][0]["vertices"][0])
                offset = float((anchor-witness) @ face_normal / (normal @ face_normal))
                levels.append(float(witness @ normal) + offset)
            distance = abs(levels[0] - levels[1])
            if distance <= 1e-8:
                continue
            if along is not None and station.length <= distance:
                continue
            score = shared.area if along is None else station.length
            pairs.append((score, normal, a["id"], b["id"], sorted(levels), witness, shared.area))
    if pairs:
        score, n, a, b, levels, witness, area = max(pairs, key=lambda item: item[0])
        if any(np.isclose(size, score) and abs(n @ other) < COS for size, other, *_ in pairs):
            return dict(status="UNRESOLVED", reason="不同厚度方向有等量宽面证据")
        t = levels[1] - levels[0]
        result = dict(status="CONFIRMED", broadFaceIds=[a, b], plateNormal=n.tolist(),
                      thicknessMm=t, thicknessLevelsMm=levels, witnessPoint=witness.tolist(),
                      overlapAreaMm2=float(area))
        if nominal is not None:
            result.update(nominalThicknessMm=nominal, thicknessDeviationMm=t-nominal,
                          thicknessToleranceMm=tol.thickness_match_mm(nominal))
        return result

    # A tapered end can retain only one full-width skin. It proves orientation
    # at the station. Its opposite surface and measured thickness remain open.
    singles = []
    if along is not None and width is not None and nominal is not None and width > nominal:
        for face, n in options:
            cross = unit(np.cross(n, along))
            uv = np.stack([along, cross], axis=1)
            polygon = footprint(face, midpoint, uv)
            if polygon.is_empty or not polygon.is_valid:
                continue
            _, lo, _, hi = polygon.bounds
            trace = polygon.intersection(LineString([(0, lo-1), (0, hi+1)]))
            if trace.length and abs(trace.length-width) <= tol.COPLANAR_MM and np.ptp(points @ n) < width-tol.COPLANAR_MM:
                singles.append((face["id"], n))
    if singles and all(abs(n @ singles[0][1]) >= COS for _, n in singles):
        fid, n = singles[0]
        if n[np.argmax(abs(n))] < 0:
            n = -n
        return dict(status="PARTIAL", reason="仅一侧宽面有实材支持，对侧及实测厚度待核",
                    broadFaceIds=[fid], plateNormal=n.tolist(), nominalThicknessMm=nominal)
    return dict(status="UNRESOLVED", reason="无相对宽面的有限重合证据")


def panel_region(row, number, points, ids, axes, surfaces, planes):
    n = np.array(surfaces["plateNormal"]) if "plateNormal" in surfaces else None
    if n is not None and axes and axes[0][0] == "路径":
        axes = [*axes, ("面内横向", np.cross(n, axes[0][1]))]
    result = region(row, number, points, ids, axes, n)
    result.update(surfaces, sectionPlanes=planes)
    if n is not None and "nominalThicknessMm" in surfaces:
        result["thicknessExtentDeviationMm"] = abs(float(np.ptp(points @ n))-surfaces["nominalThicknessMm"])
    return result


def profile_section(faces, axis, origin):
    """Material cut in a plane through the local run. Keep the contour and its frame."""
    used, prepared = [], []
    for face in faces:
        loops = [np.asarray(loop["vertices"], dtype=float) for loop in face["loops"]]
        heights = np.concatenate([(ring-origin) @ axis for ring in loops])
        if min(heights) > 1e-6 or max(heights) < -1e-6:
            continue
        n = unit(face["normal"])
        anchor = loops[0][0]
        uv = basis(n)
        region = footprint(face, anchor, uv)
        if not region.is_valid:
            return dict(status="UNRESOLVED", reason="截面经过无效面环", faceIds=[face["id"]])
        used.append(face["id"])
        prepared.append(dict(normal=n, origin=anchor, uv=uv, loops=loops, region=region))
    cut = slice_part(dict(faces=prepared), origin, axis, 0.)
    result = dict(status=cut["state"], faceIds=used, origin=origin.tolist(),
                  normal=axis.tolist(), axes=basis(axis).T.tolist())
    if cut["state"] == "SECTION_READY":
        result.update(material=mapping(cut["geometry"]), areaMm2=cut["geometry"].area)
    return result


def profile_end_faces(faces, points, section):
    """A whole terminal face projects to the measured section and bounds all material."""
    if section["status"] != "SECTION_READY":
        return []
    material = shape(section["material"])
    axis = np.asarray(section["normal"])
    origin = np.asarray(section["origin"])
    axes = np.asarray(section["axes"]).T
    ends = []
    for face in faces:
        normal = unit(face["normal"])
        if abs(normal @ axis) < tol.ALIGNED_COS_26:
            continue
        anchor = np.asarray(face["loops"][0]["vertices"][0])
        if np.max((points-anchor) @ normal) > 1e-5:
            continue
        projected = footprint(face, origin, axes)
        if (projected.is_valid and material.is_valid and
                projected.symmetric_difference(material).area <= 1e-6 * material.area):
            ends.append(face["id"])
    return ends


def region(row, number, points, ids, axes, normal=None):
    origin = np.array(row["frame"]["origin"])
    vertices = np.unique(points,axis=0)
    return dict(regionId=f"{row['id']}/{number}", finalFaceIds=ids, supportVertices=vertices.tolist(),
                center=vertices.mean(axis=0).tolist(),
                plateNormal=normal.tolist() if normal is not None else None,
                candidates=[candidate(axis, points, origin, source) for source, axis in axes])


def contour_region(row, pts):
    native = row["native"]
    controls = native["contourFeatures"]
    normal = unit(native["planeNormal"])
    faces = row["finalFaces"]
    ids = [f["id"] for f in faces]
    surfaces = panel_surfaces(faces, pts, None, pts[0], native.get("nominalThicknessMm"), None, normal)
    if "plateNormal" not in surfaces:
        return panel_region(row, 1, pts, ids, [], surfaces, [])
    normal = np.asarray(surfaces["plateNormal"])
    edges = []
    for f in faces:
        for loop in f["loops"][:1]:
            p = np.array(loop["vertices"])
            for edge in np.roll(p,-1,axis=0)-p:
                if np.linalg.norm(edge)>tol.SNAP_MM:
                    edges.append(unit(edge))
    actual = np.array(edges)
    axes = []
    for control, following in zip(controls, controls[1:]+controls[:1]):
        if "CHAMFER_ARC_POINT" in (control["chamferType"], following["chamferType"]):
            continue
        vector = np.subtract(following["point"], control["point"])
        if np.linalg.norm(vector)<=tol.SNAP_MM:
            continue
        axis = unit(vector-normal*(vector@normal))
        if np.max(abs(actual@axis)) >= COS and all(abs(axis@other)<COS for _,other in axes):
            axes.append(("轮廓直边", axis))
    return panel_region(row, 1, pts, ids, axes, surfaces, [])


def opposing_edge_faces(panel, faces):
    """Pairs of outward, opposed edge faces on the same finite plate segment."""
    if panel.get("plateNormal") is None or not panel.get("broadFaceIds") or not panel.get("thicknessMm"):
        return None
    ids = set(panel["finalFaceIds"]).difference(panel["broadFaceIds"])
    edges = [(f["id"], unit(f["normal"])) for f in faces if f["id"] in ids]
    edges = [(fid,n) for fid,n in edges if abs(n @ panel["plateNormal"]) <= tol.PARALLEL_SIN]
    return [[a,b] for i,(a,n) in enumerate(edges) for b,m in edges[i+1:] if n @ m <= -tol.PARALLEL_COS]


def local_geometry(row):
    native, faces = row["native"], row["finalFaces"]
    pts = face_points(faces)
    support = material_support(pts)
    by_id = {f["id"]: f for f in faces}
    ids = list(by_id)
    support["facePlanes"] = {fid: dict(normal=f["normal"], point=f["loops"][0]["vertices"][0])
                            for fid, f in by_id.items()}
    family = row["family"]
    regions, curves, issues = [], [], []
    if family=="轮廓板":
        regions.append(contour_region(row, pts))
    elif family in ("弧形板带", "带弧段型材路径"):
        path = np.asarray(native["contourPoints"])
        if family == "弧形板带":
            normal = unit(np.cross(row["frame"]["axisX"], row["frame"]["axisY"]))
            nominal = float(native["profile"][2:].split("*")[0])
            surfaces = panel_surfaces(faces, pts, None, pts[0], nominal, None, normal)
            regions.append(panel_region(row, 1, pts, ids, [], surfaces, []))
        for index, segment in enumerate(row["segments"], 1):
            controls = segment["controls"]
            if segment["kind"] != "控制直段":
                curves.append(dict(segment, points=path[controls].tolist(), segmentIndex=index))
                continue
            start, end = path[controls]
            axis = unit(end-start)
            middle = (start+end)/2
            ids_at_station = segment["parallelFacesAtControlMidstation"]
            section = profile_section(faces, axis, middle)
            if not ids_at_station or section["status"] != "SECTION_READY":
                issues.append(f"{row['id']}/{index} 直段缺少可核实的成品截面")
                continue
            limits = [(start, axis), (end, -axis)]
            local, face_ids = segment_region([by_id[k] for k in ids_at_station], limits)
            if not len(local):
                issues.append(f"{row['id']}/{index} 直段缺少有限材料范围")
                continue
            planes = [dict(point=p.tolist(), inward=n.tolist()) for p,n in limits]
            if family == "弧形板带":
                # The full plate region keeps its surface evidence. The path leg
                # has its own clipped material and an independent region ID.
                reg = panel_region(row, index+1, local, face_ids, [("路径", axis)], surfaces, planes)
            else:
                reg = region(row, index, local, face_ids, [("型材局部直段", axis)])
                reg.update(section=section, sectionPlanes=planes)
            reg["pathSegmentIndices"] = [index]
            regions.append(reg)
    elif family=="弯圆钢":
        path = np.array(native["contourPoints"])
        for i, segment in enumerate(row["segments"]):
            local_ids = segment["parallelFacesAtControlMidstation"]
            if not local_ids:
                issues.append(f"段 {i+1} 缺少实材范围")
                continue
            local = face_points([f for f in faces if f["id"] in local_ids])
            direction = path[i+1]-path[i]
            reg = region(row, i+1, local, local_ids, [("直杆段", direction)])
            reg["pathSegmentIndices"] = [i+1]
            reg["section"] = profile_section([f for f in faces if f["id"] in local_ids],
                                             unit(direction), (path[i]+path[i+1])/2)
            regions.append(reg)
        curves.extend(c for c in native["contourFeatures"] if c["chamferType"]=="CHAMFER_ROUNDING")
    elif family in ("直板", "折板", "弯折箱型材", "折线型材"):
        profile_path = family in ("弯折箱型材", "折线型材")
        if profile_path and any(c["chamferType"] != "CHAMFER_NONE" for c in native["contourFeatures"]):
            return dict(partId=row["id"], partPosition=row["part"], assembly=row["assembly"], family=family,
                        origin=row["frame"]["origin"], **support,
                        regions=[], curves=[], reason="型材路径含非直线过渡，待解释")
        if native.get("contourPoints"):
            path = np.array(native["contourPoints"])
        else:
            path = np.array([native["pathStart"], native["pathEnd"]])
        directions = [unit(v) for v in np.diff(path,axis=0)]
        if family == "直板" and all(v@directions[0]>=COS for v in directions):
            path = np.array([path[0],path[-1]])
            directions = [unit(path[-1]-path[0])]
        for i, axis in enumerate(directions):
            limits = []
            if i:
                limits.append((path[i],unit(directions[i-1]+axis)))
            if i+1<len(directions):
                limits.append((path[i+1],-unit(axis+directions[i+1])))
            local, local_ids = segment_region(faces,limits) if limits else (pts,ids)
            planes = [dict(point=p.tolist(), inward=n.tolist()) for p,n in limits]
            if not len(local):
                regions.append(dict(regionId=f"{row['id']}/{i+1}", finalFaceIds=[], plateNormal=None,
                                    candidates=[], sectionPlanes=planes, status="UNRESOLVED",
                                    reason="局部段没有最终实体材料"))
                continue
            station_point = (path[i]+path[i+1])/2
            run = (local-station_point) @ axis
            if min(run) > 0 or max(run) < 0:
                # A cut can remove the modelling midpoint. Sample surviving material.
                station_point = station_point + axis * ((min(run)+max(run))/2)
            local_faces = [f for f in faces if f["id"] in local_ids]
            if profile_path:
                reg = region(row, i+1, local, local_ids, [("型材路径直段",axis)])
                reg.update(pathSegmentIndices=[i+1], sectionPlanes=planes, section=profile_section(local_faces, axis, station_point))
                regions.append(reg)
                continue
            dims = native["profile"][2:].split("*")
            thickness = float(dims[0])
            width = float(dims[1]) if len(dims)==2 else None
            surfaces = panel_surfaces(local_faces, local, axis, station_point, thickness, width)
            reg = panel_region(row, i+1, local, local_ids, [("路径",axis)], surfaces, planes)
            reg["pathSegmentIndices"] = (list(range(1, len(row.get("segments", []))+1))
                                         if len(path) == 2 else [i+1])
            regions.append(reg)
    elif native.get("kind")=="STRAIGHT_BEAM_PATH_AND_PROFILE":
        axis=np.subtract(native["pathEnd"],native["pathStart"])
        reg = region(row, 1, pts, ids, [("型材延伸",axis)])
        direction = unit(axis)
        start = np.asarray(native["pathStart"])
        t = (pts-start) @ direction
        reg["section"] = profile_section(faces, direction, start+direction*((min(t)+max(t))/2))
        reg["wholeEndFaceIds"] = profile_end_faces(faces,pts,reg["section"])
        regions.append(reg)
    else:
        issues.append("该基本形态的局部方向待核")
    for panel in regions:
        panel["opposedEdgeFaceIds"] = opposing_edge_faces(panel, faces)
        if panel.get("broadFaceIds"):
            panel["broadSurfaces"] = panel_boundaries(panel, by_id)
    return dict(partId=row["id"],partPosition=row["part"],assembly=row["assembly"],
                family=family, **support, origin=row["frame"]["origin"], regions=regions,curves=curves, issues=issues)
