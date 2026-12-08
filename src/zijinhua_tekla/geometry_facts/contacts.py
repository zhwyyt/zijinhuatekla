"""Finite face and edge witnesses measured on final material."""
import numpy as np
from shapely.geometry import LineString, Point, Polygon

from .. import tolerances as tol
from .sections import basis


def face_cache(row):
    faces=[]
    for f in row["finalFaces"]:
        rings=[np.asarray(r["vertices"]) for r in f["loops"]]
        pts=np.concatenate(rings)
        faces.append((f["id"],np.asarray(f["normal"]),rings,pts.min(0),pts.max(0)))
    return faces


def _region(rings, origin, uv):
    material = Polygon()
    for ring in rings:
        polygon = Polygon((ring-origin) @ uv)
        if not polygon.is_valid:
            raise ValueError("成品面环投影无效")
        material = material.symmetric_difference(polygon)
    return material


def offset_evidence(low, high):
    """One L3 engineering decision for the full finite witness, in mm."""
    peak = max(abs(low), abs(high))
    if peak <= tol.COPLANAR_MM:
        state, rule, limit = "COPLANAR", "COPLANAR_MM", tol.COPLANAR_MM
    elif low < -tol.COPLANAR_MM:
        state, rule, limit = "INTERFERENCE", "COPLANAR_MM", tol.COPLANAR_MM
    else:
        state = "CLEARANCE" if high <= tol.CONTACT_GAP_MM else "DISTANT"
        rule, limit = "CONTACT_GAP_MM", tol.CONTACT_GAP_MM
    facts = dict(contactState=state, signedOffsetsMm=[low,high], maxPlaneOffsetMm=peak)
    if peak > tol.MEASURE_MM:
        # Face IDs and the actual signed range are recorded on the same witness.
        facts["deviationNote"] = dict(tolerance=rule, limitMm=limit)
    return facts


def measured_kind(low, high, area):
    if low < -1e-6:
        return "NEGATIVE_OFFSET" if high <= 1e-6 else "CROSSING_PLANES"
    if high > 1e-6:
        return "FACE_GAP" if area else "EDGE_GAP"
    return "FACE_CONTACT" if area else "EDGE_CONTACT"


def finite_contacts(left, right, gap_mm=tol.CONTACT_GAP_MM):
    """Opposing finite surfaces, with signed offsets measured over common material."""
    hits = []
    low = np.asarray([f[3] for f in right])
    high = np.asarray([f[4] for f in right])
    normals = np.asarray([f[1] for f in right])
    for aid, n, rings, al, ah in left:
        candidates = ((normals @ n <= -tol.PARALLEL_COS)
                      & np.all(low <= ah+gap_mm, axis=1) & np.all(high >= al-gap_mm, axis=1))
        if not candidates.any():
            continue
        origin = rings[0][0]
        uv = basis(n)
        land = _region(rings, origin, uv)
        for j in np.flatnonzero(candidates):
            bid, m, other, _, _ = right[j]
            common = land.intersection(_region(other, origin, uv))
            for patch in getattr(common, "geoms", [common]):
                if patch.is_empty:
                    continue
                if patch.geom_type == "Polygon" and patch.area > 1e-8:
                    coords = patch.exterior.coords
                elif patch.geom_type == "LineString" and patch.length > 1e-6:
                    coords = patch.coords
                else:
                    continue
                xyz = origin + np.asarray(coords) @ uv.T
                offsets = ((other[0][0]-xyz) @ m) / (n@m)
                gmin, gmax = float(min(offsets)), float(max(offsets))
                if max(abs(gmin),abs(gmax)) > gap_mm+1e-6:
                    continue
                kind = measured_kind(gmin, gmax, patch.area)
                point = origin + uv @ np.array(patch.representative_point().coords[0])
                boundary = xyz.tolist()
                hits.append(dict(kind=kind,boundary=boundary, faces=[aid,bid],areaMm2=patch.area,
                                 lengthMm=patch.length if not patch.area else None,
                                 **offset_evidence(gmin, gmax),
                                 point=point.tolist()))
    return hits


def edge_bearings(left, right):
    """A finite edge lying in an inclined neighbour's land, including holes."""
    result = []
    for side, land in ((left,right),(right,left)):
        for fid,n,rings,lo,hi in side:
            for hid,m,other,low,high in land:
                if abs(n@m)>=tol.PARALLEL_COS or np.any(lo>high+tol.COPLANAR_MM) or np.any(low>hi+tol.COPLANAR_MM):
                    continue
                origin = other[0][0]
                uv = basis(m)
                polygon = None
                for ring in rings:
                    offsets = (ring-origin)@m
                    following = np.roll(offsets,-1)
                    lengths = np.linalg.norm(np.roll(ring,-1,axis=0)-ring,axis=1)
                    parallel = abs(following-offsets) <= tol.PARALLEL_SIN*lengths
                    for i in np.flatnonzero(parallel & (np.maximum(abs(offsets),abs(following)) <= tol.COPLANAR_MM)):
                        ends = ring[[i,(i+1)%len(ring)]]
                        if polygon is None:
                            polygon = _region(other,origin,uv)
                        path = LineString((ends-origin)@uv)
                        trace = path.intersection(polygon)
                        for line in getattr(trace,"geoms",[trace]):
                            if line.geom_type!="LineString" or line.length<=1e-6:
                                continue
                            segment = origin+np.array(line.coords)@uv.T
                            t = [path.project(pt, normalized=True) for pt in (Point(line.coords[0]), Point(line.coords[-1]))]
                            measured = offsets[i] + np.asarray(t)*(following[i]-offsets[i])
                            low_mm, high_mm = float(min(measured)), float(max(measured))
                            result.append(dict(kind=measured_kind(low_mm,high_mm,False),faces=[fid,hid] if side is left else [hid,fid],
                                               lengthMm=line.length,areaMm2=0.,**offset_evidence(low_mm,high_mm),
                                               boundary=segment.tolist(),
                                               point=segment.mean(axis=0).tolist()))
    return result
