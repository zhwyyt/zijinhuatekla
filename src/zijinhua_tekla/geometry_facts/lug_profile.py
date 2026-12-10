"""Measure the circular arcs of a plate standing on its edge, in the frame of its root edge.

The frame is x along the root edge and y height above the host face. Arcs are fitted to runs
of outline vertices; no size or thickness is assumed.
"""
import numpy as np
from shapely.geometry import Polygon

from .. import tolerances as tol


def _circle(points):
    centered = points - points.mean(axis=0)
    matrix = np.column_stack((2 * centered, np.ones(len(points))))
    solution, _, rank, _ = np.linalg.lstsq(matrix, (centered ** 2).sum(axis=1), rcond=None)
    if rank < 3:
        return None
    center = solution[:2]
    return center + points.mean(axis=0), float(np.sqrt(solution[2] + center @ center))


def _arc(points, limit):
    """Center, radius and signed sweep when the points run monotonically along one circle."""
    fit = _circle(points)
    if fit is None:
        return None
    center, radius = fit
    if not radius < limit or np.max(np.abs(np.linalg.norm(points - center, axis=1) - radius)) > tol.radius_fit_mm(radius):
        return None
    radial = points - center
    turns = np.diff(np.unwrap(np.arctan2(radial[:, 1], radial[:, 0])))
    if not (np.all(turns > 0) or np.all(turns < 0)) or np.max(np.abs(turns)) >= np.pi / 2 or abs(turns.sum()) >= 2 * np.pi:
        return None
    return center, radius, float(turns.sum())


def ring_arcs(xy, closed_hole=False):
    """Maximal vertex runs (at least four vertices) lying on one circle, around a closed ring.

    An arc turning with the ring is CONVEX material; against it, CONCAVE. Every arc of a hole
    ring bounds empty space and is CONCAVE.
    """
    ring = np.asarray(xy, float)
    if np.allclose(ring[0], ring[-1]):
        ring = ring[:-1]
    n = len(ring)
    if n < 4:
        return []
    limit = float(np.ptp(ring, axis=0).max())
    orientation = 1 if Polygon(ring).exterior.is_ccw else -1
    if closed_hole:
        fit = _circle(ring)
        # A circle is sampled densely (at least eight steps round it); a cyclic polygon such as a
        # square or trapezoid hole is not.
        steps = np.diff(np.unwrap(np.arctan2(*(np.vstack([ring, ring[:1]]) - fit[0]).T[::-1]))) if fit else None
        if (fit and np.max(np.abs(np.linalg.norm(ring - fit[0], axis=1) - fit[1])) <= tol.radius_fit_mm(fit[1])
                and np.max(np.abs(steps)) <= np.pi / 4 + 1e-9):
            return [dict(kind="CONCAVE", centerMm=[float(v) for v in fit[0]], radiusMm=fit[1], sweepDeg=360.0)]
    doubled = np.vstack([ring, ring])
    runs = []
    for start in range(n):
        end, best = start + 3, None
        while end - start < n:
            fit = _arc(doubled[start:end + 1], limit)
            if fit is None:
                break
            best, end = (end, fit), end + 1
        if best:
            runs.append((best[0] - start, start, best[0], best[1]))
    used, arcs = set(), []
    for _, start, end, (center, radius, sweep) in sorted(runs, key=lambda r: (-r[0], r[1])):
        members = {i % n for i in range(start, end + 1)}
        if members & used:
            continue
        used |= members
        kind = "CONCAVE" if closed_hole or np.sign(sweep) != orientation else "CONVEX"
        arcs.append(dict(kind=kind, centerMm=[float(v) for v in center], radiusMm=radius,
                         sweepDeg=float(np.degrees(abs(sweep)))))
    return arcs


def standing_plate_arcs(plate, contacts, axis=None):
    """Arcs of a plate that rests on one host face only through its edge faces.

    `contacts` are `(host, own face, host face, hit)` tuples. Returns None when the plate also
    touches through a broad face, touches several hosts or host faces, or the feet do not share
    one level.
    """
    if plate is None or not contacts:
        return None
    if {(host, host_face) for host, _, host_face, _ in contacts} != {contacts[0][::2]}:
        return None
    feet = {face for _, face, _, hit in contacts if hit.get("areaMm2", 0) > 0}
    if not feet or feet & plate["broadSurfaces"].keys() or not feet <= plate["faces"].keys():
        return None
    up = -np.asarray(plate["faces"][sorted(feet)[0]]["normal"], float)
    if any(np.dot(plate["faces"][f]["normal"], up) > -tol.OPPOSED_COS_0_8 for f in feet) or abs(up @ plate["normal"]) > tol.PERP_COS_0_06:
        return None
    levels = [float(np.asarray(hit["boundary"]) @ up @ np.ones(len(hit["boundary"])) / len(hit["boundary"]))
              for _, face, _, hit in contacts if face in feet and hit.get("boundary")]
    if not levels or np.ptp(levels) > tol.COPLANAR_MM:
        return None
    across = np.cross(up, plate["normal"])
    frame = np.column_stack([across / np.linalg.norm(across), up])
    base = np.array([0.0, min(levels)])

    def local(points):
        return np.asarray(points, float) @ frame - base

    surface = plate["broadSurfaces"][sorted(plate["broadSurfaces"])[0]]
    arcs = []
    for index, ring in enumerate(surface["rings"]):
        arcs += [dict(arc, ring="OUTER" if index == surface["outerIndex"] else "INNER")
                 for arc in ring_arcs(local(ring), closed_hole=index != surface["outerIndex"])]
    pairs = [dict(concave=i, convex=j, centerOffsetMm=float(np.linalg.norm(np.subtract(a["centerMm"], b["centerMm"]))))
             for i, a in enumerate(arcs) if a["kind"] == "CONCAVE"
             for j, b in enumerate(arcs) if b["kind"] == "CONVEX"]
    facts = dict(host=contacts[0][0], hostFace=contacts[0][2], feet=sorted(feet), arcs=arcs, arcPairs=pairs)
    if axis is not None:
        facts["axisNormalCos"] = float(abs(np.asarray(axis, float) @ plate["normal"]))
    return facts
