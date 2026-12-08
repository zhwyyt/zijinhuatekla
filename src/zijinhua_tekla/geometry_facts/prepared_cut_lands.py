"""Finite support under a cut whose inclined face ends at a retained root face."""
from collections import defaultdict

import numpy as np
from shapely.geometry import LineString, Polygon

from .. import tolerances as tol
from .material_boundary import exterior_index
from .sections import basis
from .single_part import shared_face_edges


def _root_face_edges(host):
    faces = {face["id"]: face for face in host.get("finalFaces", []) if face["loops"]}
    cut_ids = {face["faceId"] for face in host.get("geometryFeatures", {}).get(
        "thicknessCuts", {}).get("faces", [])}
    cut_ids.update(fid for op in host.get("booleanOperations", []) for fid in op.get("remainingFaces", []))
    neighbours = defaultdict(list)
    if cut_ids:
        for edge, ((a, exterior_a), (b, exterior_b)) in shared_face_edges(faces.values()):
            neighbours[a].append((b, np.asarray(edge), exterior_a))
            neighbours[b].append((a, np.asarray(edge), exterior_b))
    return faces, neighbours, cut_ids


def _continuous_land(land, base, direction, top, lo, hi):
    """Exclude intervals where the path from the supported edge to the bevel crosses a void."""
    across = np.cross(land["normal"], direction)

    def section(points):
        # edge_keys stores coordinates to five places. Project every vertex in that same frame.
        delta = np.round(points, 5) - base
        return np.column_stack((delta @ direction, delta @ across)).round(5)

    rings = [section(loop["vertices"]) for loop in land["loops"]]
    outer = exterior_index(land)
    material = Polygon(rings[outer], [r for i,r in enumerate(rings) if i != outer])
    if not material.is_valid:
        return
    upper = sorted(section(top), key=lambda point: point[0])
    heights = np.interp([lo, hi], [p[0] for p in upper], [p[1] for p in upper])
    band = Polygon([(lo,0), (hi,0), (hi,heights[1]), (lo,heights[0])])
    # Match the five decimal places used by edge_keys for incidence, not a business tolerance.
    outside = band.difference(material.buffer(1e-5, join_style=2))
    blocked = sorted((p.bounds[0], p.bounds[2]) for p in getattr(outside, "geoms", [outside])
                     if not p.is_empty and p.area > 0)
    for start, end in blocked:
        if start > lo:
            yield lo, min(start, hi)
        lo = max(lo, end)
    if hi > lo:
        yield lo, hi


def _prepared_edges(support_id, topology):
    faces, neighbours, cuts = topology
    for land_id, bottom, exterior in neighbours.get(support_id, []):
        if not exterior:
            continue
        n = -np.asarray(faces[support_id]["normal"])
        land = faces[land_id]
        wall = np.asarray(land["normal"])
        if abs(wall @ n) >= tol.PARALLEL_COS:
            continue
        base = bottom[0]
        direction = bottom[1] - base
        length = np.linalg.norm(direction)
        direction = direction / length
        for bevel_id, top, _ in neighbours[land_id]:
            if bevel_id not in cuts or bevel_id == support_id:
                continue
            slope = np.asarray(faces[bevel_id]["normal"])
            cosine = slope @ n
            if not tol.PARALLEL_SIN < cosine < tol.PARALLEL_COS:
                continue
            # Viewed across the edge, the bevel opens away from the supporting surface.
            if cosine <= wall @ n or slope @ wall >= tol.PARALLEL_COS or (slope-cosine*n) @ wall <= 0:
                continue
            upper = top[1]-top[0]
            if abs(upper @ direction) < np.linalg.norm(upper)*tol.PARALLEL_COS:
                continue
            heights = (top-base) @ n
            if min(heights) <= 0:
                continue
            ring = faces[bevel_id]["loops"][exterior_index(faces[bevel_id])]["vertices"]
            z = (np.asarray(ring)-base) @ n
            if min(z) < min(heights)-tol.COPLANAR_MM or max(z) <= max(heights):
                continue
            lo, hi = sorted((top-base) @ direction)
            start, stop = max(0,lo), min(length,hi)
            if stop > start:
                for low, high in _continuous_land(land, base, direction, top, start, stop):
                    yield land_id, bevel_id, base+low*direction, base+high*direction, heights


def backed_cut_lands(pid, plate, roots, geometry, cache):
    """Clip a witnessed support/land/bevel edge to the contacting material of the backing."""
    if plate is None:
        return []
    matches = []
    for root in roots:
        host = root["host"]
        side = int(pid > host)
        for hit in root["contacts"]:
            fid, hid = hit["faces"][side], hit["faces"][1-side]
            if (fid not in plate["broadSurfaces"] or hit.get("contactState") != "COPLANAR"
                    or not hit.get("areaMm2") or not hit.get("boundary")):
                continue
            if host not in cache:
                cache[host] = _root_face_edges(geometry[host])
            origin = np.asarray(plate["faces"][fid]["point"])
            uv = basis(plate["faces"][fid]["normal"])
            surface = plate["broadSurfaces"][fid]
            rings = [(np.asarray(v)-origin) @ uv for v in surface["rings"]]
            outer = surface["outerIndex"]
            strip = Polygon(rings[outer], [r for i,r in enumerate(rings) if i != outer])
            patch = Polygon((np.asarray(hit["boundary"])-origin) @ uv)
            if not strip.is_valid or not patch.is_valid:
                continue
            interior = strip.buffer(-tol.COPLANAR_MM)
            for land, bevel, a, b, heights in _prepared_edges(hid, cache[host]):
                line = LineString((np.asarray([a,b])-origin) @ uv)
                covered = line.intersection(interior).intersection(patch.buffer(tol.COPLANAR_MM))
                for run in getattr(covered, "geoms", [covered]):
                    if run.geom_type != "LineString" or run.length == 0:
                        continue
                    ends = np.asarray(run.coords)[[0,-1]]
                    matches.append(dict(host=host, hostFace=hid, rootFace=fid, landFace=land,
                                        bevelFace=bevel, landHeightRangeMm=sorted(heights.tolist()),
                                        rootEndpoints=(origin+ends @ uv.T).tolist(), rootLengthMm=run.length))
    return matches
