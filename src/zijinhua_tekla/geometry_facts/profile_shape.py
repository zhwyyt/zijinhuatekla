"""Shape of a single-profile body section, measured from its station slice (no profile name used)."""
import numpy as np
from shapely.geometry import Polygon, shape
from shapely.ops import unary_union

from .sections import polygons
from .. import tolerances as tol


def _fill(polygon):
    rectangle = polygon.minimum_rotated_rectangle
    return float(polygon.area / rectangle.area) if rectangle.area > 0 else 0.0


def profile_section_facts(ledger, sections):
    """Hollows, outline fill and side notches of the main-material section at the middle station."""
    main = {p["partId"] for p in ledger["parts"] if p["state"] == "MAIN"}
    frames = [f for f in ledger["frames"] if f["scan"] == 0 and f["roles"] and set(f["roles"]) <= main]
    if not main or not frames:
        return None
    frame = frames[len(frames) // 2]
    cuts = next(f for f in sections["primary"]["frames"] if f["stationMm"] == frame["stationMm"])["sections"]
    section = unary_union([shape(cuts[i]) for i in frame["roles"]]).buffer(tol.SNAP_MM).buffer(-tol.SNAP_MM)
    pieces = polygons(section)
    if len(pieces) != 1:
        return dict(stationMm=frame["stationMm"], pieces=len(pieces))
    body = pieces[0]
    filled = Polygon(body.exterior)
    centre = np.asarray(filled.centroid.coords[0])
    notches = [dict(areaMm2=float(p.area), fill=_fill(p), offset=[float(v) for v in np.asarray(p.centroid.coords[0]) - centre])
               for p in polygons(filled.convex_hull.difference(filled)) if p.area > tol.AREA_PRESENT_MM2]
    opposed = len(notches) == 2 and float(np.dot(notches[0]["offset"], notches[1]["offset"])) < 0
    return dict(stationMm=frame["stationMm"], pieces=1,
                hollows=[float(Polygon(r).area) for r in body.interiors if Polygon(r).area > tol.AREA_PRESENT_MM2],
                outlineFill=_fill(filled), notches=notches, notchesOpposed=opposed)
