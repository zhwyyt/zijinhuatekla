"""Locate finite contact and edge support on the L2 material segments."""
from collections import defaultdict

import numpy as np
from shapely.geometry import LineString

from .. import tolerances as tol
from .contacts import _region, offset_evidence
from .instance_geometry_facts import clip_ring
from .sections import basis


def face_regions(part):
    by_face = defaultdict(list)
    regions = part.get("localGeometry", {}).get("regions", [])
    for r in regions:
        # A shared final face alone cannot localize a witness on a multi-segment path.
        if len(regions) > 1 and not r.get("sectionPlanes"):
            continue
        for fid in r["finalFaceIds"]:
            by_face[fid].append(r)
    return by_face


def patch_regions(regions, points, area):
    ids = []
    for r in regions:
        clipped = points
        for plane in r.get("sectionPlanes", []):
            if not len(clipped):
                break
            clipped = clip_ring(clipped, np.asarray(plane["point"]), np.asarray(plane["inward"]))
        if len(clipped) < 2 or np.max(np.ptp(clipped, axis=0)) <= 1e-7:
            continue
        if area and not any(np.linalg.norm(np.cross(b-clipped[0], c-clipped[0])) > 1e-8
                            for b,c in zip(clipped[1:],clipped[2:])):
            continue
        ids.append(r["regionId"])
    return ids


def clip_interval(ends, planes):
    low, high = 0., 1.
    for plane in planes:
        a,b = (ends-plane["point"]) @ plane["inward"]
        if max(a,b) < -1e-8:
            return None
        if min(a,b) < -1e-8:
            crossing = a/(a-b)
            if a < b:
                low = max(low,crossing)
            else:
                high = min(high,crossing)
    return (low,high) if high-low > 1e-9 else None


def segment_surfaces(faces, index):
    """Index the declared broad lands and the longitudinal faces of measured profile sections."""
    surfaces = []
    for fid, normal, rings, lo, hi in faces:
        for r in index.get(fid, []):
            broad = fid in r.get("broadFaceIds", []) and r.get("plateNormal") is not None
            section = r.get("section", {})
            longitudinal = (section.get("status") == "SECTION_READY" and fid in section["faceIds"]
                            and abs(normal @ section["normal"]) <= tol.PARALLEL_SIN)
            if broad or longitudinal:
                surfaces.append(dict(face=fid, normal=normal, rings=rings, low=lo, high=hi,
                                     region=r))
    return surfaces


def land_geometry(surface):
    if "polygon" not in surface:
        origin = surface["rings"][0][0]
        axes = basis(surface["normal"])
        polygon = _region(surface["rings"], origin, axes)
        surface.update(origin=origin, axes=axes, polygon=polygon)
    return surface["origin"], surface["axes"], surface["polygon"]


def directed_bearings(left, right, side):
    hits = []
    for src in left:
        for dst in right:
            if (np.any(src["low"] > dst["high"]+tol.CONTACT_GAP_MM)
                    or np.any(dst["low"] > src["high"]+tol.CONTACT_GAP_MM)
                    or abs(src["normal"] @ dst["normal"]) >= tol.PARALLEL_COS):
                continue
            o,uv,land = land_geometry(dst)
            origin,axes,polygon = land_geometry(src)
            for shell in getattr(polygon,"geoms",[polygon]):
                ring = origin + np.asarray(shell.exterior.coords) @ axes.T
                heights = (ring-o) @ dst["normal"]
                # A bearing edge runs along the land; a transverse crossing only meets it at a point.
                for j in np.flatnonzero((np.maximum(abs(heights[:-1]), abs(heights[1:]))
                                         <= tol.CONTACT_GAP_MM+1e-7)):
                    edge = ring[j:j+2]
                    delta = edge[1]-edge[0]
                    offsets = heights[j:j+2]
                    if abs(offsets[1]-offsets[0]) > tol.PARALLEL_SIN*np.linalg.norm(delta)+1e-7:
                        continue
                    projected = edge - offsets[:,None]*dst["normal"]
                    src_t = clip_interval(edge,src["region"].get("sectionPlanes",[]))
                    dst_t = clip_interval(projected,dst["region"].get("sectionPlanes",[]))
                    if not src_t or not dst_t:
                        continue
                    lo,hi = max(src_t[0],dst_t[0]), min(src_t[1],dst_t[1])
                    if hi <= lo:
                        continue
                    path = LineString((projected-o) @ uv)
                    window = LineString([path.interpolate(t, normalized=True) for t in (lo,hi)])
                    run = window.intersection(land)
                    for line in getattr(run,"geoms",[run]):
                        if line.geom_type != "LineString" or line.length <= 1e-6:
                            continue
                        ends = o + np.asarray(line.coords)[[0,-1]] @ uv.T
                        t = (ends-projected[0]) @ (projected[1]-projected[0]) / path.length**2
                        signed = offsets[0] + t*(offsets[1]-offsets[0])
                        faces = [src["face"],dst["face"]]
                        regions = [src["region"]["regionId"],dst["region"]["regionId"]]
                        hits.append(dict(edgeSide=side,faces=faces if side==0 else faces[::-1],
                                         regionIds=regions if side==0 else regions[::-1],
                                         boundary=ends.tolist(),lengthMm=line.length,
                                         edgeEndpointOffsetsMm=signed.tolist(),
                                         **offset_evidence(float(min(signed)),float(max(signed)))))
    return hits

