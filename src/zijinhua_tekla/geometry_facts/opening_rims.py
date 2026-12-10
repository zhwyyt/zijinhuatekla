"""Openings in the host layer a plate rests on, and how the plate's rim or root runs along them.

Openings come from the contacted host face itself (its inner loops: circles or straight sides)
and from hole-only bolt groups of the host with a declared diameter whose centre projects onto
that face (openings are often modelled that way). Everything is measured in the plane of the
contacted host face; no size is assumed.
"""
import numpy as np
from shapely.geometry import LineString, MultiPoint, Point, Polygon

from .lug_profile import ring_arcs
from .sections import basis
from .. import tolerances as tol


def _sides(ring):
    """Straight edges that make up most of the opening's extent along their own direction."""
    sides = []
    for a, b in zip(ring, np.roll(ring, -1, axis=0)):
        length = float(np.linalg.norm(b - a))
        if length <= tol.SNAP_MM:
            continue
        direction = (b - a) / length
        if length >= np.ptp(ring @ direction) / 2:
            sides.append(dict(start=[float(v) for v in a], end=[float(v) for v in b], lengthMm=length))
    return sides


def host_openings(host, face_id, origin, uv):
    """Openings of the host layer under `face_id`, in the plane frame (`origin`, `uv`)."""
    face = next((f for f in host.get("finalFaces", []) if f["id"] == face_id), None)
    if face is None:
        return []
    found = []
    for loop in face["loops"][1:]:
        ring = (np.asarray(loop["vertices"], float) - origin) @ uv
        circles = [a for a in ring_arcs(ring, closed_hole=True) if a["sweepDeg"] == 360.0]
        found.append(dict(source="实体开孔", outline=[[float(v) for v in q] for q in ring],
                          circle=dict(centerMm=circles[0]["centerMm"], radiusMm=circles[0]["radiusMm"]) if circles else None,
                          sides=[] if circles else _sides(ring)))
    # A hole-only group fastening the host to itself is cut through the host; it belongs to
    # this face when its centre projects inside the face's outer boundary.
    boundary = Polygon((np.asarray(face["loops"][0]["vertices"], float) - origin) @ uv).buffer(-tol.SNAP_MM)
    for group in host.get("boltGroups", []):
        targets = group.get("targets") or {}
        diameter = (group.get("declaredHole") or {}).get("baseDiameterMm")
        if (group.get("boltObject") or targets.get("otherParts") or not diameter
                or {str(targets.get("partToBoltTo")), str(targets.get("partToBeBolted"))} != {str(host["id"])}):
            continue
        for point in group["positions"]:
            center = (np.asarray(point, float) - origin) @ uv
            if boundary.contains(Point(center)):
                found.append(dict(source="孔组开孔", boltGroup=group["id"], sides=[], circle=dict(
                    centerMm=[float(v) for v in center], radiusMm=diameter / 2)))
    return found


def opening_rim_facts(plate, contacts, geometry):
    """Concave arcs of a plate lying flat on its host, against the openings of that host layer.

    `contacts` are `(host, own face, host face, hit)` tuples.
    """
    if plate is None:
        return []
    uv = basis(plate["normal"])
    origin = plate["outline"].mean(axis=0)
    arcs = [a for a in ring_arcs((plate["outline"] - origin) @ uv) if a["kind"] == "CONCAVE"]
    surface = plate["broadSurfaces"][sorted(plate["broadSurfaces"])[0]]
    for index, ring in enumerate(surface["rings"]):
        if index != surface["outerIndex"]:
            arcs += ring_arcs((np.asarray(ring, float) - origin) @ uv, closed_hole=True)
    facts = []
    for host, face, host_face, hit in contacts:
        if face not in plate["broadSurfaces"] or hit.get("areaMm2", 0) <= 0 or host not in geometry:
            continue
        for opening in host_openings(geometry[host], host_face, origin, uv):
            if opening["circle"] is None:
                continue
            for arc in arcs:
                facts.append(dict(host=host, opening=dict(source=opening["source"], **opening["circle"]), arc=arc,
                                  centerOffsetMm=float(np.linalg.norm(np.subtract(arc["centerMm"], opening["circle"]["centerMm"])))))
    return facts


def opening_side_facts(plate, contacts, geometry):
    """A plate standing on its edge: how its root runs along each straight side of a host opening.

    For every side: alignment of the root with the side, the side length the root covers, the
    gap from the side to the root, whether the root stays outside the opening, and the height
    the plate stands above the host face.
    """
    if plate is None:
        return []
    facts = []
    for host, face, host_face, hit in contacts:
        if face in plate["broadSurfaces"] or hit.get("areaMm2", 0) <= 0 or not hit.get("boundary") or host not in geometry:
            continue
        host_face_data = next((f for f in geometry[host].get("finalFaces", []) if f["id"] == host_face), None)
        if host_face_data is None:
            continue
        normal = np.asarray(host_face_data["normal"], float)
        uv = basis(normal)
        origin = np.asarray(host_face_data["loops"][0]["vertices"][0], float)
        root = MultiPoint([tuple(q) for q in (np.asarray(hit["boundary"], float) - origin) @ uv]).convex_hull
        height = float(np.ptp(plate["points"] @ normal))
        # The root runs along the line where the plate plane meets the host face.
        line = np.cross(plate["normal"], normal) @ uv
        if np.linalg.norm(line) <= tol.PARALLEL_SIN:
            continue
        line /= np.linalg.norm(line)
        for opening in host_openings(geometry[host], host_face, origin, uv):
            if not opening["sides"]:
                continue
            hole = Polygon(opening["outline"])
            for side in opening["sides"]:
                a, b = np.asarray(side["start"]), np.asarray(side["end"])
                along = (b - a) / side["lengthMm"]
                corners = np.asarray(root.exterior.coords if root.geom_type == "Polygon" else root.coords)
                extent = (corners - a) @ along
                covered = min(float(extent.max()), side["lengthMm"]) - max(float(extent.min()), 0.0)
                facts.append(dict(host=host, source=opening["source"], sideLengthMm=side["lengthMm"],
                                  coveredMm=max(covered, 0.0),
                                  gapMm=float(LineString([a, b]).distance(root)),
                                  outside=not root.buffer(-tol.SNAP_MM).intersects(hole) if root.area > 0 else not root.intersects(hole),
                                  rootAlignment=float(abs(along @ line)),
                                  standingHeightMm=height))
    return facts
