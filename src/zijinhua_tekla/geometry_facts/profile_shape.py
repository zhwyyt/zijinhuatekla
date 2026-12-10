"""Shape of a single-profile body section, measured from its station slice (no profile name used)."""
import numpy as np
from shapely.geometry import LineString, Polygon, shape
from shapely.ops import unary_union

from .lug_profile import ring_arcs
from .sections import polygons
from .. import tolerances as tol


def _bounded_ends(section, notch, across, samples=9):
    """Whether some line through the notch along `across` meets material at both of its ends
    (both flanges), probing positions spread over the notch width."""
    along = np.array([across[1], -across[0]])
    reach = section.convex_hull.length
    points = np.asarray(notch.exterior.coords)
    low, high = (points @ along).min(), (points @ along).max()
    centre = np.asarray(notch.centroid.coords[0])
    for t in np.linspace(low, high, samples + 2)[1:-1]:
        base = centre + (t - centre @ along) * along
        chord = notch.intersection(LineString([base - reach * across, base + reach * across]))
        if chord.is_empty or chord.length <= tol.SNAP_MM:
            continue
        middle = np.asarray(chord.centroid.coords[0])
        hits = section.intersection(LineString([middle - reach * across, middle + reach * across]))
        sides = {np.sign((np.asarray(piece.centroid.coords[0]) - middle) @ across)
                 for piece in getattr(hits, "geoms", [hits]) if not piece.is_empty and piece.length > tol.SNAP_MM}
        if {-1.0, 1.0} <= sides:
            return True
    return False


def profile_section_facts(ledger, sections):
    """Hollows, outline shape and side notches of the main-material section at the middle station.

    Notches are the regions between the section and its convex hull. For two notches, each is
    checked for material on both of its ends along the line perpendicular to the notch-to-notch
    direction (two flanges joined by a web), whatever the flange slope or thickness.
    """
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
    notches = [p for p in polygons(filled.convex_hull.difference(filled)) if p.area > tol.AREA_PRESENT_MM2]
    offsets = [np.asarray(p.centroid.coords[0]) - centre for p in notches]
    opposed = len(notches) == 2 and float(offsets[0] @ offsets[1]) < 0
    bounded = []
    if opposed:
        between = offsets[1] - offsets[0]
        across = np.array([-between[1], between[0]]) / np.linalg.norm(between)
        bounded = [_bounded_ends(body, notch, across) for notch in notches]
    outline = np.asarray(body.exterior.coords)
    return dict(stationMm=frame["stationMm"], pieces=1,
                hollows=[float(Polygon(r).area) for r in body.interiors if Polygon(r).area > tol.AREA_PRESENT_MM2],
                outlineIsCircle=any(a["sweepDeg"] == 360.0 for a in ring_arcs(outline, closed_hole=True)),
                notchAreasMm2=[float(p.area) for p in notches], notchesOpposed=opposed, notchesBoundedBothEnds=bounded)
