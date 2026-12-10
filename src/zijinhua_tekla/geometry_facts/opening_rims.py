"""Openings in a host plate and the concave arcs of a plate lying on it, in one frame.

A host opening is a closed circular ring of its broad face, or a hole-only bolt group with a
declared hole diameter (openings are often modelled that way). No size is assumed.
"""
import numpy as np

from .lug_profile import ring_arcs
from .material_boundary import plate_data
from .sections import basis
from .. import tolerances as tol


def _openings(host, plate, origin, uv):
    found = []
    surface = plate["broadSurfaces"][sorted(plate["broadSurfaces"])[0]]
    for index, ring in enumerate(surface["rings"]):
        if index != surface["outerIndex"]:
            for arc in ring_arcs((np.asarray(ring, float) - origin) @ uv, closed_hole=True):
                found.append(dict(source="实体圆孔", centerMm=arc["centerMm"], radiusMm=arc["radiusMm"]))
    for group in host.get("boltGroups", []):
        targets = group.get("targets") or {}
        diameter = (group.get("declaredHole") or {}).get("baseDiameterMm")
        if group.get("boltObject") or targets.get("otherParts") or not diameter or \
                str(targets.get("partToBoltTo")) != str(targets.get("partToBeBolted")):
            continue
        for point in group["positions"]:
            found.append(dict(source="孔组开孔", boltGroup=group["id"],
                              centerMm=[float(v) for v in (np.asarray(point, float) - origin) @ uv],
                              radiusMm=diameter / 2))
    return found


def opening_rim_facts(plate, contacts, geometry):
    """Concave arcs of `plate` against the openings of each host it lies on with a broad face.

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
    hosts = sorted({host for host, face, _, hit in contacts
                    if face in plate["broadSurfaces"] and hit.get("areaMm2", 0) > 0})
    for host in hosts:
        host_plate = plate_data(geometry[host]) if host in geometry else None
        if host_plate is None or abs(host_plate["normal"] @ plate["normal"]) < tol.PARALLEL_COS:
            continue
        for opening in _openings(geometry[host], host_plate, origin, uv):
            for arc in arcs:
                facts.append(dict(host=host, opening=opening, arc=arc, centerOffsetMm=float(
                    np.linalg.norm(np.subtract(arc["centerMm"], opening["centerMm"])))))
    return facts
