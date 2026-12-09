"""Identify a pair of site splice covers and the separate ear held at either end."""
from collections import defaultdict
from itertools import combinations

import numpy as np
from shapely.geometry import MultiPoint, Point

from ...geometry_facts.sections import basis
from ... import tolerances as tol


def bolt_stack(record):
    if record.get("state") != "MEASURED":
        return None
    members = frozenset(record["members"])
    if len(members) != 3:
        return None
    if not record["points"]:
        return None
    return members, np.asarray(record["normal"]), np.asarray(record["points"])


def splice_joints(stacks, plates, axes, main_ids):
    """Require two distinct bolt zones sharing both outer plates, with the ears between them."""
    by_pair = defaultdict(dict)
    for bolt, (members, normal, points) in stacks.items():
        for covers in combinations(sorted(members), 2):
            ear, = members.difference(covers)
            by_pair[covers].setdefault(ear, []).append((bolt, normal, points))
    results = []
    for covers, ends in by_pair.items():
        if len(ends) != 2 or any(i not in plates for i in covers):
            continue
        ears = sorted(ends)
        if main_ids.intersection((*ears, *covers)):
            continue
        known = [i for i in ears if i in axes and i in plates]
        if not known:
            continue
        normal = ends[ears[0]][0][1]
        if any(abs(n @ normal) < tol.ALIGNED_COS_2_6 for group in ends.values() for _, n, _ in group):
            continue
        ranges = [np.sort(plates[i] @ normal)[[0,-1]] for i in covers]
        lower, upper = sorted(ranges, key=lambda r:r[0])
        if upper[0] <= lower[1]:
            continue
        between = np.array([lower[1], upper[0]])
        # Finite solids constrain both surfaces of every available ear.
        if any(max(abs(np.sort(plates[i] @ normal)[[0,-1]] - between)) > tol.SNAP_MM
               for i in ears if i in plates):
            continue
        bolt_points = [np.concatenate([p for _, _, p in ends[i]]) for i in ears]
        uv = basis(normal)
        origin = bolt_points[0][0]
        def contains_axes(pid, points):
            outline = MultiPoint((plates[pid]-origin) @ uv).convex_hull.buffer(tol.SNAP_MM)
            return all(outline.covers(Point(q)) for q in (points-origin) @ uv)
        if any(not contains_axes(i, np.vstack(bolt_points)) for i in covers):
            continue
        if any(not contains_axes(i, p) for i,p in zip(ears,bolt_points) if i in plates):
            continue
        axis = axes[known[0]]
        zones = sorted((float(min(p @ axis)), float(max(p @ axis))) for p in bolt_points)
        if zones[0][1] >= zones[1][0] - tol.SNAP_MM:
            continue
        if abs(axis @ normal) > tol.PERP_COS_12:
            continue
        # A splice lug must terminate before the opposite bolt zone. A continuous
        # host wall/web traversing both zones is not an ear.
        for index, ear in enumerate(ears):
            if ear in plates:
                extent = plates[ear] @ axis
                opposite = bolt_points[1-index] @ axis
                if min(extent)-tol.SNAP_MM <= np.mean(opposite) <= max(extent)+tol.SNAP_MM:
                    break
        else:
            results.append(dict(ears=ears, covers=list(covers),
                                boltGroups=sorted(b for group in ends.values() for b,_,_ in group),
                                verifiedEarSolids=[i for i in ears if i in plates]))
    return results
