"""Recognise box walls or H plates on a measured section of a known candidate body."""
from collections import defaultdict
from itertools import combinations, product

from ..geometry_facts.sections import cross_layout, flat_spine_layout, strip_facts

import numpy as np
from shapely.geometry import MultiPoint, Point, shape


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
        if best <= .1 or (original and max(support.get(k, 0.) for k in pairs(original)) >= best):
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
            closed = match_section(host_strips,"BOX",links,None,up,tracked)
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


def match_section(strips, system, links, reference, up, tracked=()):
    # The section may be oblique at a transition. The 5-degree neighbourhood
    # is the candidate search window; distances below are measured independently.
    corners, flange_links = {}, {}
    for a,b in combinations(strips,2):
        if abs(a["axis"]@b["axis"]) > np.sin(np.radians(5)):
            continue
        key = frozenset((a["pid"],b["pid"]))
        dist = a["geometry"].distance(b["geometry"])
        if dist > .1 and ((key not in links and key not in tracked) or dist > min(a["width"],b["width"])/2):
            continue
        evidence=dict(parts=sorted(key),gapMm=dist,connectionIds=links.get(key,[]),
                      priorGeometryPair=key in tracked)
        # Centre-line intersection locates the contact relative to the two ends.
        ta,tb=np.linalg.solve(np.column_stack([a["axis"],-b["axis"]]),b["center"]-a["center"])
        ea,eb=abs(ta)-a["length"]/2,abs(tb)-b["length"]/2
        allowance_a=b["width"]+dist+.1
        allowance_b=a["width"]+dist+.1
        if abs(ea)<=allowance_a and abs(eb)<=allowance_b:
            corners[key]=evidence
        for web,flange,t,remaining,allow,other,end_tol in [
                (a,b,ta,ea,allowance_a,eb,a["width"]/2),
                (b,a,tb,eb,allowance_b,ea,b["width"]/2)]:
            if abs(remaining)<=allow and other < -end_tol:
                flange_links.setdefault(web["pid"],[[],[]])[int(t>0)].append((flange,evidence))
    options=[]
    if system=="BOX":
        # Two opposite walls and two common neighbours define a four-wall cycle.
        neighbours={s["pid"]:set() for s in strips}
        by_id={s["pid"]:s for s in strips}
        for key in corners:
            a,b=key
            neighbours[a].add(b)
            neighbours[b].add(a)
        found=set()
        for a,b in combinations(neighbours,2):
            for c,d in combinations(sorted(neighbours[a]&neighbours[b]),2):
                key=tuple(sorted((a,b,c,d)))
                if key in found:
                    continue
                found.add(key)
                env=MultiPoint([p for i in key for p in by_id[i]["ends"]]).convex_hull
                if reference is not None and not env.covers(Point(reference)):
                    continue
                pairs=[corners[frozenset((x,y))] for x,y in product((a,b),(c,d))]
                options.append((env.area,{i:"箱体外壁" for i in key},pairs))
    elif system=="H":
        for web,(left,right) in flange_links.items():
            w=next(s for s in strips if s["pid"]==web)
            for (a,ea),(b,eb) in product(left,right):
                if a["pid"]==b["pid"]:
                    continue
                envelope=MultiPoint([p for s in (w,a,b) for p in s["ends"]]).convex_hull
                if reference is not None and not envelope.covers(Point(reference)):
                    continue
                upper,lower=sorted([a,b],key=lambda s:s["center"]@up,reverse=True)
                options.append((envelope.area,{web:"腹板",upper["pid"]:"上翼缘",lower["pid"]:"下翼缘"},[ea,eb]))
    else:
        raise ValueError("Unsupported body system")
    return sorted(options,key=lambda item:-item[0])


def flat_spine_roles(polygons, links):
    layout = flat_spine_layout(polygons, links)
    if layout is None:
        return {}
    spine, ribs = layout
    return {spine: "主体宽板", **dict.fromkeys(ribs, "主体纵向条板")}


def name_plate_segment(members, stations, links):
    """Name a fixed set using only its own measured stations."""
    if len(members) == 1:
        return "单板", dict.fromkeys(members, "主体板")
    spans = defaultdict(float)
    witnessed_roles = {}
    previous = {}
    start = last = None
    for station, strips, polygons, up in stations:
        if start is None:
            start = station
        current = {}
        for kind in ("BOX","H"):
            for _, roles, _ in match_section(strips,kind,links,None,up):
                if roles.keys() == members:
                    current[kind] = roles
                    break
        if not current and {s["pid"] for s in strips} == members:
            layout = cross_layout(strips)
            if layout:
                core, caps = layout
                kind = "带翼缘十字" if caps else "十字形"
                current[kind] = {**dict.fromkeys(core,"十字芯板"), **dict.fromkeys(caps,"臂端翼缘")}
        if not current and all(g.geom_type=="Polygon" for g in polygons.values()):
            roles = flat_spine_roles(polygons,links)
            if roles and roles.keys() == members:
                current["一字形（带纵向条板）"] = roles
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
    return "拼板（截面类型待定）", dict.fromkeys(members, "主体板")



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
    else:
        variation, reason = "未知", "站位覆盖、区段命名或跨方向截面对照不足"
    count = facts["axis"]["bendCount"]
    form = "多个折弯" if count and count>1 else "折弯" if count==1 else variation
    return dict(form=form,sectionVariation=variation,reason=reason,**facts)


def unresolved_body_form(reason):
    return dict(form="未知",sectionVariation="未知",reason=reason,scans=[],mainIds=[],
                axis=dict(shape="未知",bendCount=None,source=reason))
