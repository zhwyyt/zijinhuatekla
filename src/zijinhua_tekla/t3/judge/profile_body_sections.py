"""Track straight native profiles through the measured sections of one body axis."""
import numpy as np
from collections import Counter

from ...geometry_facts.directions import _interval_union
from ...geometry_facts.sections import angle_section_dimensions, stable_sections
from ...geometry_facts.profile_junctions import junction_facts
from ... import tolerances as tol


def angle_dimensions(section):
    return angle_section_dimensions(section)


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


def _junction(pid, stable, anchor_indices, anchor_ids, scan, links, parts, lands, issues):
    """Test the nearest witnessed end, keeping the measured interface evidence."""
    first, last = min(stable), max(stable)
    if max(anchor_indices) < first:
        near, tip = max(anchor_indices), first
    elif min(anchor_indices) > last:
        near, tip = min(anchor_indices), last
    else:
        return None
    members = anchor_ids[near]
    facts = junction_facts(pid, members, scan, near, tip, parts, lands)
    if facts.get("issues"):
        issues.setdefault(pid, set()).update(facts["issues"])
    if "direct" not in facts:
        return None
    required = min(2, len(members))
    bridge = None
    if len(facts["direct"]) < required:
        bridge = next((b for b in facts["bridges"] if len(b["bodySideFaces"]) >= required), None)
        if bridge is None:
            return None
    joined = members | {pid}
    if bridge:
        joined.add(bridge["partId"])
    if any(station["issues"] or joined.isdisjoint(station["material"]) for station in facts["stations"]):
        return None
    linked = {p: links[frozenset((pid, p))] for p in facts["direct"] if links.get(frozenset((pid, p)))}
    frames = scan["frames"]
    return dict(bodyPartIds=sorted(members), connections=linked, endContacts={}, intermediateLand=bridge,
                bodyStationMm=frames[near]["stationMm"], profileStationMm=frames[tip]["stationMm"])



def profile_body_sections(scan, group, parts, plate_frames, links, profile_system, *, primary=True, established=(), lands=None, issues=None):
    """Return confirmed profile stations and unresolved longitudinal candidates."""
    if issues is None:
        issues = {}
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
        top = [c for c in group["components"] if best-c["prioritySupportMm"] <= tol.MAIN_SUPPORT_TIE_MM]
        segment_id = scan.get("profileSegment", {}).get("partId")
        if segment_id and any(segment_id not in c["partIds"] for c in top):
            return {}, {segment_id}
        leaders = {p for c in top for p in c["partIds"] if p in ids}
        # Equal supports on consecutive segments can describe the same body.
        ordered = sorted((p for p in leaders if stable[p]), key=lambda p: (min(stable[p]), p))
        same_run = len(ordered) == len(leaders) and all(
            _junction(b, stable[b], stable[a], {i: {a} for i in stable[a]}, scan, links, parts, lands, issues)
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
                    joint = _junction(pid, sections, side, anchors, scan, links, parts, lands, issues)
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
                joint = _junction(pid, stable[pid], stations, {i: {host} for i in stations}, scan, links, parts, lands, issues)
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
    return confirmed, (pending | issues.keys()) - confirmed.keys()
