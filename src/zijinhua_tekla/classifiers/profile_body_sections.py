"""Track straight native profiles through the measured sections of one body axis."""
import numpy as np
from collections import Counter
from shapely.affinity import translate
from shapely.geometry import Polygon, shape
from shapely.ops import unary_union

from .native_section_trial import basis
from .direction_groups import _interval_union
from .. import tolerances as tol


def stable_sections(pid, part, scan, *, intervals=None):
    axis = np.asarray(scan["direction"])
    segment = scan.get("profileSegment", {})
    if segment.get("partId") == pid:
        path = np.subtract(segment["end"],segment["start"])
    else:
        path = np.subtract(part["native"]["pathEnd"], part["native"]["pathStart"])
    # The upstream direction group may include slightly inclined profiles.
    # Their cross-section moves sideways as the scan advances.
    drift = (path @ scan["basis"]) / (path @ axis)
    stable = {}
    previous = None
    for index, frame in enumerate(scan["frames"]):
        raw = frame["sections"].get(pid)
        if raw is None or pid in frame["issues"]:
            previous = None
            continue
        section = shape(raw)
        if section.geom_type != "Polygon" or section.is_empty:
            previous = None
            continue
        station = frame["stationMm"]
        if previous is not None:
            start, lo, anchor = previous
            if station - lo <= .1:
                continue
            delta = drift * (station - lo)
            moved = translate(anchor, *delta)
            if (len(moved.interiors) == len(section.interiors)
                    and moved.boundary.hausdorff_distance(section.boundary) <= .1):
                stable[start] = anchor
                stable[index] = section
                if intervals is not None:
                    if intervals and intervals[-1][0] == lo:
                        intervals[-1][1] = station
                    else:
                        intervals.append([lo,station])
                continue
        previous = index, station, section
    return stable


def angle_dimensions(section):
    """Two square-ended perpendicular legs with one common wall thickness."""
    if section.interiors:
        return None
    corners = np.asarray(section.simplify(.1).exterior.coords)[:-1]
    if len(corners) != 6:
        return None
    edges = np.roll(corners, -1, axis=0) - corners
    lengths = np.linalg.norm(edges, axis=1)
    if min(lengths) <= .1:
        return None
    unit = edges / lengths[:,None]
    before = np.roll(unit, 1, axis=0)
    if max(abs(np.sum(before * unit, axis=1))) > tol.PARALLEL_SIN:
        return None
    turns = before[:,0]*unit[:,1] - before[:,1]*unit[:,0]
    inner = np.flatnonzero(turns * np.sign(sum(turns)) < 0)
    if len(inner) != 1:
        return None
    _, t1, width, depth, t2, _ = np.roll(lengths, -inner[0])
    if abs(t1-t2) > .1 or min(width, depth) <= max(t1, t2):
        return None
    return tuple(round(float(x),1) for x in (max(width,depth),min(width,depth),(t1+t2)/2))


def dominant_profile(ranges):
    """Find one continuous run with a majority of its length free of companions."""
    intervals = {pid:max(runs,key=lambda r:r[1]-r[0]) for pid,runs in ranges.items() if runs}
    if not intervals:
        return None
    pid = max(intervals,key=lambda p:intervals[p][1]-intervals[p][0])
    lo,hi = intervals[pid]
    overlaps = []
    for other,runs in ranges.items():
        if other == pid:
            continue
        for a,b in runs:
            left,right = max(a,lo),min(b,hi)
            if right-left <= (b-a)/2:
                return None
            overlaps.append([left,right])
    if sum(b-a for a,b in _interval_union(overlaps)) >= (hi-lo)/2:
        return None
    return pid, [lo,hi]


def scan_group(groups, scan):
    if "group" in scan:
        return next(g for g in groups if g["groupId"] == scan["group"])
    return next(g for g in groups if np.allclose(g["direction"],scan["direction"]))


def end_face_contact(profile, host, forward, *, full_face=False):
    """Opposing axial faces with finite material overlap on the actual solids."""
    for a in profile["finalFaces"]:
        n = np.asarray(a["normal"])
        if n @ forward < np.cos(np.radians(45)):
            continue
        origin = np.asarray(a["loops"][0]["vertices"][0])
        uv = basis(n)

        def material(face):
            rings = [(np.asarray(l["vertices"])-origin) @ uv for l in face["loops"]]
            return Polygon(rings[0], rings[1:])

        first = material(a)
        if not first.is_valid:
            continue
        if full_face and any(np.max((np.asarray(loop["vertices"])-origin) @ n) > .1
                             for face in profile["finalFaces"] for loop in face["loops"]):
            continue
        overlaps, faces = [], []
        for b in host["finalFaces"]:
            if n @ b["normal"] > -tol.PARALLEL_COS:
                continue
            if max(abs((np.asarray(b["loops"][0]["vertices"])-origin) @ n)) > .1:
                continue
            second = material(b)
            if not second.is_valid:
                continue
            overlap = first.intersection(second)
            if overlap.area > .01:
                if not full_face:
                    return dict(faces=[a["id"], b["id"]], overlapMm2=overlap.area)
                overlaps.append(overlap)
                faces.append(b["id"])
        if overlaps:
            covered = unary_union(overlaps)
            if covered.buffer(.1).covers(first):
                return dict(faces=[a["id"], *faces], overlapMm2=covered.area)
    return None


def _junction(pid, stable, anchor_indices, anchor_ids, scan, links, parts):
    """Test the nearest witnessed end, keeping the measured interface evidence."""
    first, last = min(stable), max(stable)
    if max(anchor_indices) < first:
        near, tip = max(anchor_indices), first
    elif min(anchor_indices) > last:
        near, tip = min(anchor_indices), last
    else:
        return None
    members = anchor_ids[near]
    linked = {p: links[frozenset((pid, p))] for p in members if links.get(frozenset((pid, p)))}
    frames = scan["frames"]
    footprint = unary_union([shape(frames[near]["sections"][p]) for p in members]).convex_hull
    corridor = footprint.intersection(stable[tip].convex_hull)
    if corridor.area <= .01:
        return None
    towards_host = np.sign(near-tip) * np.asarray(scan["direction"])
    contacts = {}
    if len(linked) < min(2, len(members)):
        for member in sorted(members - linked.keys()):
            contact = end_face_contact(parts[pid], parts[member], towards_host)
            if contact:
                contacts[member] = contact
        if len(linked) + len(contacts) < min(2, len(members)):
            return None
    # A model connection by itself must not jump an observed empty space.
    for frame in frames[min(near, tip)+1:max(near, tip)]:
        if frame["issues"] or not any(shape(s).intersects(corridor) for s in frame["sections"].values()):
            return None
    return dict(bodyPartIds=sorted(members), connections=linked, endContacts=contacts,
                bodyStationMm=frames[near]["stationMm"], profileStationMm=frames[tip]["stationMm"])


def profile_body_sections(scan, group, parts, plate_frames, links, profile_system, *, primary=True, established=()):
    """Return confirmed profile stations and unresolved longitudinal candidates."""
    ids = {m["partId"] for m in group["members"].values() if m["source"] == "型材延伸"}
    if "profileSegment" in scan:
        ids.add(scan["profileSegment"]["partId"])
    anchors = {i: set(frame["roles"]) for i, frame in enumerate(plate_frames) if frame["roles"]}
    if not anchors and not primary:
        # A secondary scan can follow the same physical profile along its native
        # path. It cannot nominate an unrelated local component as a new body.
        ids.intersection_update({scan.get("profileSegment",{}).get("partId")} & set(established))
    if anchors:
        ids = {pid for pid in ids if any(i not in anchors and pid in f["sections"]
                                         for i,f in enumerate(scan["frames"]))}
    if not ids:
        return {}, set()
    stable = {pid: stable_sections(pid, parts[pid], scan) for pid in sorted(ids)}
    confirmed, pending = {}, set()
    # Pure profile bodies use the spatially selected component. Equal leading
    # supports on independent profiles keep the body choice open.
    if not anchors and group["components"]:
        best = group["components"][0]["prioritySupportMm"]
        top = [c for c in group["components"] if best-c["prioritySupportMm"] <= .1]
        segment_id = scan.get("profileSegment", {}).get("partId")
        if segment_id and any(segment_id not in c["partIds"] for c in top):
            return {}, {segment_id}
        leaders = {p for c in top for p in c["partIds"] if p in ids}
        # Equal supports on consecutive segments can describe the same body.
        ordered = sorted((p for p in leaders if stable[p]), key=lambda p: (min(stable[p]), p))
        same_run = len(ordered) == len(leaders) and all(
            _junction(b, stable[b], stable[a], {i: {a} for i in stable[a]}, scan, links, parts)
            for a, b in zip(ordered, ordered[1:]))
        supported = profile_system or all(set(c["partIds"]) <= ids for c in top)
        if supported and ordered and same_run and best > 0:
            pid = ordered[0]
            confirmed[pid] = dict(stations=sorted(stable[pid]), source="主体方向空间分量及跨站实材截面")
        if supported and best > 0 and not confirmed:
            pending.update(ordered)
    if anchors:
        for pid, sections in stable.items():
            if not sections:
                continue
            # Look on either side of this profile. A built-up body continuing
            # alongside the profile is not replaced by that profile.
            if any(i in anchors for i in sections):
                continue
            for side in ([i for i in anchors if i < min(sections)], [i for i in anchors if i > max(sections)]):
                if side:
                    joint = _junction(pid, sections, side, anchors, scan, links, parts)
                    if joint:
                        confirmed[pid] = dict(stations=sorted(sections), source="接续拼板主体", **joint)
                        break
    # If two competing extensions share stations and an anchor, retain the
    # ambiguity instead of accepting both branches as a single body.
    def conflicts(options):
        ambiguous = set()
        for pid, item in options.items():
            for other, peer in options.items():
                if (pid != other and set(item.get("bodyPartIds", ())) & set(peer.get("bodyPartIds", ()))
                        and stable[pid].keys() & stable[other].keys()):
                    ambiguous.update((pid, other))
        return ambiguous

    for pid in conflicts(confirmed):
        pending.add(pid)
        del confirmed[pid]
    # Extend an established body through connected, end-to-end profile pieces.
    while True:
        additions = {}
        for pid in sorted(ids - confirmed.keys() - pending):
            if not stable[pid]:
                continue
            if anchors.keys() & stable[pid].keys():
                continue
            for host in confirmed:
                stations = stable[host]
                joint = _junction(pid, stable[pid], stations, {i: {host} for i in stations}, scan, links, parts)
                if joint:
                    additions[pid] = dict(stations=sorted(stable[pid]), source="接续整体型材主体", **joint)
                    break
        for pid in conflicts(additions):
            pending.add(pid)
            del additions[pid]
        if not additions:
            break
        confirmed.update(additions)
    for pid, evidence in confirmed.items():
        measured = {i: angle_dimensions(stable[pid][i]) for i in evidence["stations"]}
        repeated = Counter(d for i,d in measured.items() if d and measured.get(i-1) == d)
        if repeated:
            dims, count = repeated.most_common(1)[0]
            if sum(n == count for n in repeated.values()) == 1:
                evidence["angleSectionMm"] = dict(legs=list(dims[:2]),thickness=dims[2],
                    stations=[i for i,d in measured.items() if d == dims])
                evidence["source"] += "，实测角钢截面 %g×%g×%g mm" % dims
    return confirmed, pending - confirmed.keys()
