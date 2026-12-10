"""Identify a pair of site splice covers and the separate ear held at either end."""
from collections import defaultdict
from itertools import combinations

import numpy as np

from ... import tolerances as tol


def bolt_stack(record, size=3):
    """A measured bolt group through exactly `size` parts: three for cover-ear-cover, two for two covers."""
    if record.get("state") != "MEASURED":
        return None
    members = frozenset(record["members"])
    if len(members) != size:
        return None
    if not record["points"]:
        return None
    return members, np.asarray(record["normal"]), np.asarray(record["points"])


OPEN_END = ""   # key of a bolt zone through the two covers only: the far member is not in the batch


def splice_candidates(stacks, plate_ids, axis_ids, main_ids, open_stacks=None):
    """Pair three-part bolt stacks by their two outer covers; keep pairs with a measured ear at each end.

    A site splice shipped with one member has covers bolted to that member's ear at one end and only
    to each other at the far end (`open_stacks`, two-part groups): that far zone stands in for the
    missing ear.
    """
    by_pair = defaultdict(dict)
    for bolt, (members, normal, points) in stacks.items():
        for covers in combinations(sorted(members), 2):
            ear, = members - set(covers)
            by_pair[covers].setdefault(ear, []).append((bolt, normal, points))
    for bolt, (members, normal, points) in (open_stacks or {}).items():
        covers = tuple(sorted(members))
        if len(by_pair.get(covers, {})) == 1:
            by_pair[covers].setdefault(OPEN_END, []).append((bolt, normal, points))
    candidates = []
    for covers, ends in by_pair.items():
        if len(ends) != 2 or any(i not in plate_ids for i in covers):
            continue
        ears = sorted(ear for ear in ends if ear != OPEN_END)
        # Covers are never main material; what they clamp may be (beam webs joined end to end).
        if main_ids & set(covers):
            continue
        # The axis comes from a clamped part; a measured plate is preferred, a rolled profile will do.
        known = [i for i in ears if i in axis_ids and i in plate_ids] or [i for i in ears if i in axis_ids]
        if not known:
            continue
        candidates.append(dict(covers=list(covers), ears=ears, ends=ends, axisPart=known[0],
                               verifiedEarSolids=[i for i in ears if i in plate_ids]))
    return candidates


def splice_joints(candidates, layouts):
    """Require two distinct bolt zones sharing both outer plates, with the ears between them."""
    results = []
    for candidate, fact in zip(candidates, layouts):
        if fact["normalAlignmentMin"] < tol.ALIGNED_COS_2_6:
            continue
        lower, upper = fact["coverLayersMm"]
        if upper[0] <= lower[1]:
            continue
        between = np.array([lower[1], upper[0]])
        # Finite solids constrain both surfaces of every available ear, flush within the coplanar
        # tolerance (contract §1.2; a 0.12 mm modelled gap on T2-5GL-26 failed the old 0.1 mm).
        if any(max(abs(np.array(layer) - between)) > tol.COPLANAR_MM for layer in fact["earLayersMm"].values()):
            continue
        if not fact["coversHoldBolts"] or not fact["earsHoldOwnBolts"]:
            continue
        zones = fact["boltZonesMm"]
        if zones[0][1] >= zones[1][0] - tol.SNAP_MM:
            continue
        if abs(fact["axisNormalCos"]) > tol.PERP_COS_12:
            continue
        # A splice lug must terminate before the opposite bolt zone. A continuous
        # host wall/web traversing both zones is not an ear.
        if any(span["extentMm"][0]-tol.SNAP_MM <= span["oppositeBoltMeanMm"] <= span["extentMm"][1]+tol.SNAP_MM
               for span in fact["earSpans"]):
            continue
        results.append(dict(ears=candidate["ears"], covers=candidate["covers"],
                            boltGroups=sorted(b for group in candidate["ends"].values() for b, _, _ in group),
                            verifiedEarSolids=candidate["verifiedEarSolids"]))
    return results
