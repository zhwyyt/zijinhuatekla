"""Measure the plate and bolt layout of one splice candidate: two outer covers and the ears between them."""
import numpy as np
from shapely.geometry import MultiPoint, Point

from .. import tolerances as tol
from .sections import basis


def splice_layout(covers, ends, plates, axis):
    """Layer ranges along the bolt normal, bolt containment, bolt zones and ear spans along `axis`.

    `ends` maps each ear to its bolt stacks `(bolt id, normal, points)`; `axis` is the measured
    axis of one ear. Only measured values are returned; the splice decision reads them.
    """
    ears = sorted(ends)
    normal = ends[ears[0]][0][1]
    layers = [np.sort(plates[i] @ normal)[[0, -1]] for i in covers]
    lower, upper = sorted(layers, key=lambda r: r[0])
    bolt_points = [np.concatenate([p for _, _, p in ends[i]]) for i in ears]
    uv = basis(normal)
    origin = bolt_points[0][0]

    def holds(pid, points):
        outline = MultiPoint((plates[pid] - origin) @ uv).convex_hull.buffer(tol.SNAP_MM)
        return all(outline.covers(Point(q)) for q in (points - origin) @ uv)

    spans = []
    for index, ear in enumerate(ears):
        if ear in plates:
            extent = plates[ear] @ axis
            spans.append(dict(ear=ear, extentMm=[float(min(extent)), float(max(extent))],
                              oppositeBoltMeanMm=float(np.mean(bolt_points[1 - index] @ axis))))
    return dict(
        normalAlignmentMin=float(min(abs(n @ normal) for group in ends.values() for _, n, _ in group)),
        coverLayersMm=[[float(v) for v in lower], [float(v) for v in upper]],
        earLayersMm={i: [float(v) for v in np.sort(plates[i] @ normal)[[0, -1]]] for i in ears if i in plates},
        coversHoldBolts=all(holds(i, np.vstack(bolt_points)) for i in covers),
        earsHoldOwnBolts=all(holds(i, p) for i, p in zip(ears, bolt_points) if i in plates),
        boltZonesMm=sorted((float(min(p @ axis)), float(max(p @ axis))) for p in bolt_points),
        axisNormalCos=float(axis @ normal),
        earSpans=spans,
    )
