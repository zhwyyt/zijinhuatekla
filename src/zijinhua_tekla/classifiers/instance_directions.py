"""Unranked directional support of one accepted final-geometry instance."""
import numpy as np
from shapely.geometry import LineString, Polygon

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


def face_footprint(face, origin, basis, normal):
    rings = [np.asarray(loop["vertices"])-origin for loop in face["loops"]]
    polygon = Polygon(rings[0] @ basis, [ring @ basis for ring in rings[1:]])
    return polygon, np.median(rings[0] @ normal)


def plate_normal(points, axis, faces, thickness, width=None, midpoint=None):
    # Choose the material thickness from a physical span, independent of panel length.
    options = []
    for face in faces:
        normal = unit(face["normal"])
        normal = normal-axis*(axis@normal)
        if np.linalg.norm(normal) < .001:
            continue
        normal = unit(normal)
        delta = abs(float(np.ptp((points-points[0])@normal))-thickness)
        options.append((delta, normal, face))
    if not options:
        raise ValueError("Missing plate-plane support")
    error, normal, _ = min(options, key=lambda x:x[0])
    if error <= .1:
        return normal, error

    # One original broad face can still span the stock width at this station
    # when the opposite skin has been tapered or cut away.
    full_width = []
    if width is not None and width > thickness and midpoint is not None:
        for deviation, normal, face in options:
            if np.ptp((points-points[0]) @ normal) >= width-.1:
                continue
            basis = np.stack([axis, np.cross(normal, axis)], axis=1)
            polygon, _ = face_footprint(face, midpoint, basis, normal)
            if not polygon.is_valid or polygon.is_empty:
                continue
            _, low, _, high = polygon.bounds
            cross_line = LineString([(0,low-1), (0,high+1)])
            if abs(polygon.intersection(cross_line).length-width) <= .1:
                full_width.append((deviation, normal))
    if full_width and all(abs(n @ full_width[0][1]) >= COS for _,n in full_width):
        error, normal = min(full_width, key=lambda item:item[0])
        return normal, error

    # A trimmed corner can enlarge the envelope. Find the broad opposing
    # skins with the greatest shared footprint in this longitudinal segment.
    supported = []
    for i, (deviation, first, face) in enumerate(options):
        for other_deviation, other_normal, other in options[i+1:]:
            if first @ other_normal > -COS:
                continue
            normal = unit(first-other_normal)
            basis = np.stack([axis, np.cross(normal, axis)], axis=1)
            a, offset = face_footprint(face, points[0], basis, normal)
            b, opposite = face_footprint(other, points[0], basis, normal)
            if not (a.is_valid and b.is_valid):
                continue
            shared = a.intersection(b)
            if shared.area > 0 and 0 < abs(opposite-offset) < shared.bounds[3]-shared.bounds[1]:
                supported.append((shared.area, first if deviation <= other_deviation else other_normal))
    if not supported:
        raise ValueError("Local material thickness is unsupported")
    area, normal = max(supported, key=lambda item:item[0])
    if any(np.isclose(size, area) and abs(n @ normal) < COS for size,n in supported):
        raise ValueError("Ambiguous plate thickness direction")
    return normal, abs(float(np.ptp((points-points[0]) @ normal))-thickness)


def region(row, number, points, ids, axes, normal=None):
    origin = np.array(row["frame"]["origin"])
    return dict(regionId=f"{row['id']}/{number}", finalFaceIds=ids,
                center=np.unique(points,axis=0).mean(axis=0).tolist(),
                plateNormal=normal.tolist() if normal is not None else None,
                candidates=[candidate(axis, points, origin, source) for source, axis in axes])


def contour_region(row, pts):
    native = row["native"]
    controls = native["contourFeatures"]
    normal = unit(native["planeNormal"])
    faces = row["finalFaces"]
    edges = []
    for f in faces:
        for loop in f["loops"][:1]:
            p = np.array(loop["vertices"])
            for edge in np.roll(p,-1,axis=0)-p:
                if np.linalg.norm(edge)>.1:
                    edges.append(unit(edge))
    actual = np.array(edges)
    axes = []
    for control, following in zip(controls, controls[1:]+controls[:1]):
        if "CHAMFER_ARC_POINT" in (control["chamferType"], following["chamferType"]):
            continue
        vector = np.subtract(following["point"], control["point"])
        if np.linalg.norm(vector)<=.1:
            continue
        axis = unit(vector-normal*(vector@normal))
        if np.max(abs(actual@axis)) >= COS and all(abs(axis@other)<COS for _,other in axes):
            axes.append(("轮廓直边", axis))
    return region(row, 1, pts, [f["id"] for f in faces], axes, normal)


def instance_directions(row):
    native, faces = row["native"], row["finalFaces"]
    pts = face_points(faces)
    ids = [f["id"] for f in faces]
    family = row["family"]
    regions, curves = [], []
    if family=="轮廓板":
        regions.append(contour_region(row, pts))
    elif family=="弧形板带":
        path = native["contourPoints"]
        for seg in row["segments"]:
            curves.append(dict(seg, points=[path[i] for i in seg["controls"]]))
    elif family=="弯圆钢":
        path = np.array(native["contourPoints"])
        for i, segment in enumerate(row["segments"]):
            local_ids = segment["parallelFacesAtControlMidstation"]
            local = face_points([f for f in faces if f["id"] in local_ids])
            direction = path[i+1]-path[i]
            regions.append(region(row,i+1,local,local_ids,[("直杆段", direction)]))
        curves.extend(c for c in native["contourFeatures"] if c["chamferType"]=="CHAMFER_ROUNDING")
    elif family in ("直板", "折板", "弯折箱型材", "折线型材"):
        profile_path = family in ("弯折箱型材", "折线型材")
        if profile_path and any(c["chamferType"] != "CHAMFER_NONE" for c in native["contourFeatures"]):
            raise ValueError("型材路径含非直线过渡，待解释")
        if native.get("contourPoints"):
            path = np.array(native["contourPoints"])
        else:
            path = np.array([native["pathStart"], native["pathEnd"]])
        directions = [unit(v) for v in np.diff(path,axis=0)]
        if not profile_path and all(v@directions[0]>=COS for v in directions):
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
            if profile_path:
                reg = region(row,i+1,local,local_ids,[("型材路径直段",axis)])
                regions.append(dict(reg,sectionPlanes=planes))
                continue
            dims = native["profile"][2:].split("*")
            thickness = float(dims[0])
            width = float(dims[1]) if len(dims)==2 else None
            support = row["segments"][i]["parallelFacesAtControlMidstation"] if limits else local_ids
            skins = [f for f in faces if f["id"] in support and abs(unit(f["normal"])@axis)<.001]
            normal,error = plate_normal(local,axis,skins,thickness,width,(path[i]+path[i+1])/2)
            reg = region(row,i+1,local,local_ids,[("路径",axis),("面内横向",np.cross(normal,axis))],normal)
            reg.update(thicknessExtentDeviationMm=error,
                       sectionPlanes=planes)
            regions.append(reg)
    elif native["kind"]=="STRAIGHT_BEAM_PATH_AND_PROFILE":
        axis=np.subtract(native["pathEnd"],native["pathStart"])
        regions.append(region(row,1,pts,ids,[("型材延伸",axis)]))
    else:
        raise ValueError(f"Unsupported base form in instance {row['id']}")
    return dict(partId=row["id"],partPosition=row["part"],assembly=row["assembly"],
                family=family, origin=row["frame"]["origin"], regions=regions,curves=curves)
