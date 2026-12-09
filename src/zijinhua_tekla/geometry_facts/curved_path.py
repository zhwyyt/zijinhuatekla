"""Witness material on normal planes along a native line/circular-arc path."""
from collections import defaultdict

import numpy as np
from shapely.geometry import box, mapping
from shapely.affinity import affine_transform

from .sections import NUM, basis, slice_part
from .. import tolerances as tol


def connected_skin(faces):
    # A single instance ID can contain two disjoint solids, even across a tiny gap.
    faces_by_edge = defaultdict(list)
    for i, face in enumerate(faces):
        for ring in face["loops"]:
            keys = [tuple(np.rint(p/NUM).astype(np.int64)) for p in ring]
            for a,b in zip(keys, keys[1:]+keys[:1]):
                if a != b:
                    faces_by_edge[tuple(sorted((a,b)))].append(i)
    neighbours = [set() for _ in faces]
    for owners in faces_by_edge.values():
        if len(owners) != 2:
            return False
        a,b = owners
        neighbours[a].add(b)
        neighbours[b].add(a)
    seen, stack = set(), [0] if faces else []
    while stack:
        face = stack.pop()
        if face not in seen:
            seen.add(face)
            stack.extend(neighbours[face]-seen)
    return bool(seen) and len(seen) == len(faces)


def path_leg(points):
    """Return length, point/tangent evaluator, vertex projection and optional circle centre."""
    start, end = points[0], points[-1]
    if len(points) == 2:
        vec = end-start
        length = np.linalg.norm(vec)
        if length <= NUM:
            raise ValueError("路径直段长度为零")
        tangent = vec/length
        return length, lambda s: (start+s*tangent, tangent), lambda pts: (pts-start)@tangent, None
    a,b = points[1]-start,end-start
    normal = np.cross(a,b)
    square = normal@normal
    if square <= NUM**2:
        raise ValueError("三点圆弧控制点共线")
    centre = start+((a@a)*np.cross(b,normal)+(b@b)*np.cross(normal,a))/(2*square)
    radial = start-centre
    radius = np.linalg.norm(radial)
    u = radial/radius
    v = np.cross(normal/np.sqrt(square),u)
    def station(pts):
        delta = pts-centre
        return np.mod(np.arctan2(delta@v,delta@u),2*np.pi)*radius
    def at(s):
        c,t = np.cos(s/radius),np.sin(s/radius)
        return centre+radius*(c*u+t*v), -t*u+c*v
    return float(station(end)), at, station, centre


def bend_count(legs, angles):
    """An arc meeting a straight leg is a bend point (user definition); like legs need a real turn."""
    return sum(a["kind"] != b["kind"] or angle > tol.AXIS_BEND_DEG+1e-9 for a, b, angle in zip(legs, legs[1:], angles))


def measure_curved_path(part, faces):
    segments = part["segments"]
    points = np.asarray(part["native"]["contourPoints"], dtype=float)
    vertices = np.asarray(part["localGeometry"]["materialVertices"])
    if not connected_skin(faces):
        return dict(state="REVIEW", reason="最终实体表面缺少贯通的共边连接")
    normal_hint = None
    for seg in segments:
        if seg["kind"] == "三点圆弧":
            a,b,c = points[seg["controls"]]
            normal_hint = np.cross(b-a,c-a)
            break
    if normal_hint is None or np.linalg.norm(normal_hint) <= NUM:
        return dict(state="REVIEW",reason="圆弧控制点缺少有效平面")
    normal_hint /= np.linalg.norm(normal_hint)
    stations, legs, spans = [], [], []
    distance = 0.
    previous = None
    for index, seg in enumerate(segments, 1):
        controls = seg["controls"]
        if (len(controls) not in (2,3) or (previous is not None and previous != controls[0])):
            return dict(state="REVIEW",reason="原生路径段未按控制点接续")
        previous = controls[-1]
        try:
            length, at, project, centre = path_leg(points[controls])
        except ValueError as error:
            return dict(state="REVIEW",reason=str(error))
        # Within each open interval no source vertex crosses the rotating plane.
        # Opposite radial half-planes are discarded below. The regular stations
        # keep long vertex-free sections comparable with straight-axis sampling.
        events = [0.,length,*np.arange(100.,length,100.)]
        events.extend(x for x in project(vertices) if NUM < x < length-NUM)
        limits = sorted(set(round(float(x),6) for x in events))
        leg = dict(index=index,kind=seg["kind"],lengthMm=float(length),controls=controls,
                   startTangent=at(0)[1].tolist(),endTangent=at(length)[1].tolist())
        if "radiusMm" in seg:
            leg["radiusMm"] = seg["radiusMm"]
        legs.append(leg)
        for lo, hi in zip(limits,limits[1:]):
            if hi-lo <= NUM:
                continue
            loc = (lo+hi)/2
            origin,tangent = at(loc)
            # Keep radial sections in the same material frame across the join.
            vertical = normal_hint-tangent*(tangent@normal_hint)
            if np.linalg.norm(vertical) <= NUM:
                return dict(state="REVIEW",reason="路径转出可比较的截面坐标系")
            vertical /= np.linalg.norm(vertical)
            lateral = np.cross(vertical,tangent)
            if centre is not None:
                # An infinite radial plane also cuts the opposite half of a major arc.
                radial = origin-centre
                radial /= np.linalg.norm(radial)
                lateral = radial
                vertical = np.cross(tangent,lateral)
                if vertical@normal_hint < 0:
                    vertical = -vertical
            cut = slice_part({"faces":faces}, origin, tangent, 0.)
            state = cut["state"]
            geo = cut["geometry"]
            if state == "SECTION_READY":
                transform = np.stack((lateral,vertical)) @ basis(tangent)
                geo = affine_transform(geo,[*transform.ravel(),0,0])
                if centre is not None:
                    xmin,ymin,xmax,ymax = geo.bounds
                    radius = np.linalg.norm(origin-centre)
                    if xmin <= -radius:
                        geo = geo.intersection(box(-radius,ymin-1,max(xmax,-radius)+1,ymax+1))
                    if lateral@np.cross(vertical,tangent) < 0:
                        geo = affine_transform(geo,[-1,0,0,1,0,0])
                        lateral = -lateral
                if geo.is_empty:
                    state = "NO_INTERSECTION"
                elif geo.geom_type not in ("Polygon","MultiPolygon"):
                    state = "MULTIPLE_MATERIAL_REGIONS"
            stations.append(dict(segmentIndex=index,stationMm=distance+loc,origin=origin.tolist(),
                                 direction=tangent.tolist(),basis=np.column_stack((lateral,vertical)).tolist(),state=state))
            spans.append((distance+lo,distance+hi,geo))
        distance += length
    occupied = [i for i,frame in enumerate(stations) if frame["state"] == "SECTION_READY"]
    if not occupied:
        return dict(state="REVIEW",reason="沿路径未取得有效材料截面", segments=legs)
    first,last = occupied[0],occupied[-1]
    for i,row in enumerate(stations):
        if row["state"] != "SECTION_READY" and (first <= i <= last or row["state"] != "NO_INTERSECTION"):
            return dict(state="REVIEW",reason="路径站位缺少连续实材截面",failedStation=row,segments=legs)
    selected = stations[first:last+1]
    if {s["segmentIndex"] for s in selected} != set(range(1,len(legs)+1)) or len(selected)<2:
        return dict(state="REVIEW",reason="实材未覆盖全部路径段",segments=legs)
    for i,frame in enumerate(selected,first):
        polygon = spans[i][2]
        if i>first and polygon.intersection(spans[i-1][2]).area <= NUM**2:
            return dict(state="REVIEW",reason="相邻局部截面没有连续占位",failedStation=frame,segments=legs)
        frame["material"] = mapping(polygon)
    angles = [float(np.degrees(np.arccos(np.clip(np.dot(a["endTangent"],b["startTangent"]),-1,1))))
              for a,b in zip(legs,legs[1:])]
    axis = dict(shape="圆弧与直段组合" if any(s["kind"]=="控制直段" for s in legs) else "圆弧",
                bendCount=bend_count(legs,angles),turnAnglesDeg=angles,
                source="有序路径切线及最终实体沿弧截面")
    return dict(state="CONTINUOUS",segments=legs,stations=selected,axis=axis,
                materialStartMm=spans[first][0],materialEndMm=spans[last][1],
                supportMm=spans[last][1]-spans[first][0])
