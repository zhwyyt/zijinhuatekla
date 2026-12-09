"""Recognise box walls or H plates on a measured section of a known candidate body."""
from collections import defaultdict
from itertools import combinations

from ...geometry_facts.sections import flat_spine_layout, plate_layout_facts, strip_facts
from ... import tolerances as tol

import numpy as np
from shapely.geometry import shape


def trace_body_sections(frames, anchored, options):
    """Follow a web and flange, or three box walls, through a change of section."""
    def pairs(match):
        roles = match[1]
        if "腹板" not in roles.values():
            return list(combinations(sorted(roles), 3))
        web = next(pid for pid, role in roles.items() if role == "腹板")
        return [(web, pid, role) for pid, role in roles.items() if pid != web]

    # Measure continuous witnessed length, not number of densely spaced probes.
    support = {}
    previous = set()
    for frame, matches in zip(frames, anchored):
        keys = set(pairs(matches[0])) if matches else set()
        station = frame["stationMm"]
        if previous:
            for key in keys & previous:
                support[key] = support.get(key, 0.) + station - last
        previous, last = keys, station
    result = []
    for anchored_here, candidates in zip(anchored, options):
        scores = [(max((support.get(key, 0.) for key in pairs(m)), default=0.), m) for m in candidates]
        best = max((score for score, _ in scores), default=0.)
        original = anchored_here[0] if anchored_here else None
        if best <= tol.SNAP_MM or (original and max(support.get(k, 0.) for k in pairs(original)) >= best):
            result.append(anchored_here)
            continue
        selected = [m for score, m in scores if score == best]
        result.append(selected + [m for m in anchored_here if m[1] not in [s[1] for s in selected]])
    return result


def follow_shared_wall_cells(frames, samples, proposals, links, tracked, raw):
    """Keep the established box when a finite side cell shares one of its walls."""
    primary = [(f,m[0]) for f,m in zip(frames,proposals) if f["scan"] == 0 and m]
    hosts = {frozenset(m[1]) for _,m in primary}
    if len(hosts) != 1 or len(primary) < 2:
        return {}
    host, = hosts
    first = next(i for i,f in enumerate(frames) if f is primary[0][0])
    widths = {s["pid"]:s["width"] for s in samples[first][0]}
    observations = {}
    for i,(frame,matches) in enumerate(zip(frames,proposals)):
        if frame["scan"] and matches:
            cell = frozenset(matches[0][1])
            if len(cell & host) == 1:
                observations.setdefault((frame["scan"],cell),[]).append(i)
    evidence = {}
    for (scan,cell),indices in observations.items():
        extra = cell-host
        if len(indices)<2 or not any(extra.isdisjoint(f["participating"]) for f,_ in primary):
            continue
        local = [i for i,f in enumerate(frames) if f["scan"]==scan and extra.intersection(f["participating"])]
        if local != indices:
            continue
        replacements = []
        shared, = cell & host
        for i in indices:
            strips,_,up = samples[i]
            host_strips = [s for s in strips if s["pid"] in host]
            closed = match_section(plate_layout_facts(host_strips, {}, links, up, tracked=tracked), "BOX")
            if not closed:
                # Local cuts can interrupt the strip outline. Recheck the four
                # established corner pairs on the actual section polygons.
                measured = raw[i]["sections"]
                if not host.issubset(measured) or host.intersection(raw[i]["issues"]):
                    break
                geoms = {p:shape(measured[p]) for p in host}
                joints = []
                for joint in primary[0][1][2]:
                    a,b = joint["parts"]
                    gap = geoms[a].distance(geoms[b])
                    if gap > min(widths[a],widths[b])/2:
                        break
                    joints.append(dict(joint,gapMm=gap,priorGeometryPair=True))
                if len(joints)!=4:
                    break
                closed = [(0,primary[0][1][1],joints)]
            by_id = {s["pid"]:s for s in strips}
            wall = by_id[shared]
            normal = np.array([-wall["axis"][1],wall["axis"][0]])
            def offsets(ids):
                return [(np.asarray(shape(raw[i]["sections"][p]).centroid.coords[0])-wall["center"]) @ normal for p in ids]
            a,b = offsets(host-cell),offsets(extra)
            if not (max(a)<0<min(b) or max(b)<0<min(a)):
                break
            replacements.append(closed[0])
        if len(replacements) == len(indices):
            fact = dict(scan=scan,hostIds=sorted(host),sharedId=shared,sideIds=sorted(extra),
                        stations=[frames[i]["stationMm"] for i in indices])
            for i,match in zip(indices,replacements):
                proposals[i] = [match, *[m for m in proposals[i] if m[1].keys() not in (cell,host)]]
            evidence.update({p:fact for p in extra})
    return evidence


def strip(pid, geometry):
    return strip_facts(pid, geometry)


def match_section(facts, system):
    """Map published strip layouts to roles without changing the candidate members."""
    if system == "BOX":
        options = [(loop["envelopeAreaMm2"], dict.fromkeys(loop["members"], "箱型柱壁"), loop["joints"])
                   for loop in facts["fourWallLoops"]]
    elif system == "H":
        options = [(item["envelopeAreaMm2"], {item["center"]: "腹板", item["upper"]: "上翼缘",
                    item["lower"]: "下翼缘"}, item["joints"]) for item in facts["opposedStrips"]]
    else:
        raise ValueError("Unsupported body system")
    return sorted(options, key=lambda option: -option[0])


def flat_spine_roles(polygons, links):
    layout = flat_spine_layout(polygons, links)
    if layout is None:
        return {}
    spine, ribs = layout
    return {spine: "主体宽板", **dict.fromkeys(ribs, "主体纵向条板")}


def name_plate_segment(members, stations):
    """Name a fixed set using only its own measured stations."""
    if len(members) == 1:
        return "单板", dict.fromkeys(members, "主体板")
    spans = defaultdict(float)
    witnessed_roles = {}
    previous = {}
    start = last = None
    incomplete = False
    for station, layout in stations:
        if start is None:
            start = station
        current = {}
        if layout is None or not {"fourWallLoops", "opposedStrips", "crossing", "spine"} <= layout.keys():
            incomplete = True
            previous, last = {}, station
            continue
        for kind in ("BOX","H"):
            for _, roles, _ in match_section(layout,kind):
                if roles.keys() == members:
                    current[kind] = roles
                    break
        if not current and layout["crossing"]:
            core, caps = layout["crossing"]
            if set(core) | set(caps) == members:
                kind = "带翼缘十字" if caps else "十字形"
                current[kind] = {**dict.fromkeys(core, "十字柱柱身"), **dict.fromkeys(caps, "十字柱端部翼缘")}
        if not current and layout["spine"]:
            core, ribs = layout["spine"]
            if {core, *ribs} == members:
                current["一字形（带纵向条板）"] = {core: "主体宽板", **dict.fromkeys(ribs, "主体纵向条板")}
        for kind in previous.keys() & current.keys():
            if kind in ("十字形","带翼缘十字") and current[kind] != previous[kind]:
                continue
            # A different assignment of cores and caps is a different witness.
            witness = (kind,frozenset(current[kind].items()) if kind in ("十字形","带翼缘十字") else None)
            spans[witness] += station-last
            witnessed_roles[witness] = current[kind]
        previous, last = current, station
    sustained = [witness for witness,span in spans.items() if span > (last-start)/2]
    if len(sustained) == 1:
        witness = sustained[0]
        return witness[0], witnessed_roles[witness]
    name = "拼板（截面事实缺项，需重建）" if incomplete else "拼板（截面类型待定）"
    return name, dict.fromkeys(members, "主体板")



def describe_longitudinal_form(segments, facts):
    """Keep section variation visible even when the body also changes direction."""
    names = {s["sectionType"] for s in segments}
    known = {name for name in names if "待定" not in name}
    measured = facts["scans"]
    if not facts.get("mainIds"):
        return unresolved_body_form("主体成员待核")
    if len(known)>1:
        variation, reason = "变截面", "沿轴已确认的截面类型发生变化"
    elif any(row.get("sizeVaries") for row in measured):
        variation, reason = "变截面", "主材实测截面外包尺寸发生变化"
    elif (len(measured)==1 and measured[0].get("complete") and known==names
          and set(measured[0].get("partIds",[]))==set(facts["mainIds"]) and "sizeVaries" in measured[0]):
        variation, reason = "同截面", "已核对主材站位的类型和外包尺寸一致"
    elif len(facts["mainIds"])==1 and facts.get("prismaticProfile"):
        variation, reason = "同截面", "主材为单根整体型材，原生规格沿长度不变"
    else:
        variation, reason = "未知", "站位覆盖、区段命名或跨方向截面对照不足"
    # The main-material form is its section variation; bends are reported on the axis.
    return dict(form=variation,sectionVariation=variation,reason=reason,**facts)


def unresolved_body_form(reason):
    return dict(form="未知",sectionVariation="未知",reason=reason,scans=[],mainIds=[],
                axis=dict(shape="未知",bendCount=None,source=reason))
