"""L7: fix each instance as MAIN, OUTSIDE_BODY or REVIEW from station continuity and direct end contacts."""
from collections import defaultdict
from itertools import groupby

import numpy as np
from shapely.geometry import shape

from .judge.body_membership import longitudinal_body
from .judge.profile_body_sections import profile_body_sections, scan_group, dominant_profile
from ..geometry_facts.profile_junctions import end_face_contact
from ..geometry_facts.sections import axial_end_pairs, seam_limits, stable_sections, wall_gaps
from .. import tolerances as tol


def identify_body(section,candidate,parts,normals,links,lands,frames,ledger):
    """Trace plate and native profile continuity before fixing the instance IDs."""
    pending_profiles=set()
    scan = section["primary"]
    group = scan_group(candidate["groups"],scan)
    # Competing independent paths within the existing 0.1 mm support tolerance
    # must yield the same review decision whichever candidate is tried first.
    support = group["components"][0]["prioritySupportMm"]
    if any(g is not group and ("curvedPathId" in g or "curvedPathId" in group)
           and g["components"][0]["prioritySupportMm"] >= support - tol.MAIN_SUPPORT_TIE_MM for g in candidate["groups"]):
        return frozenset(), (), set()
    if "curvedPathId" in group:
        pid = group["curvedPathId"]
        if (scan.get("curvedPathId") != pid or len(frames) < 2
                or any(pid not in f["sections"] or f["issues"] for f in scan["frames"])):
            return frozenset(), (), {pid}
        for frame in frames:
            frame["roles"][pid] = "整体型材段"
            ledger[pid]["hits"].append(dict(scan=0,stationMm=frame["stationMm"],role="整体型材段"))
        ledger[pid]["reason"] = "沿有序路径的最终实体共边连通，相邻实材截面连续占位"
        return frozenset([pid]), (), set()
    end_pairs = axial_end_pairs(scan,parts,candidate["endLandCandidates"]) if "endLandCandidates" in candidate else {}
    membership = longitudinal_body(scan,group,normals,links,end_pairs)
    plate_groups = []
    for members,items in groupby(enumerate(membership),key=lambda item:item[1]):
        indices = [i for i,_ in items]
        if not members or len(indices)<2:
            continue
        plate_groups.append((frozenset(members),tuple(indices)))
        for i in indices:
            frames[i]["roles"] = dict.fromkeys(sorted(members),"主体板")
            for pid in members:
                ledger[pid]["hits"].append(dict(scan=0,stationMm=frames[i]["stationMm"],role="主体板"))
                ledger[pid]["reason"]="按零件实例沿主体轴连续追踪，实材在多个相邻站位组成主体"
    # Local scans may only follow the same measured seams of the fixed set.
    wall_sets = {members for members,_ in plate_groups}
    if len(wall_sets)==1 and section["local"]:
        walls=next(iter(wall_sets))
        corners={}
        for i in plate_groups[0][1]:
            material = {p:shape(scan["frames"][i]["sections"][p]) for p in sorted(walls)}
            corners = seam_limits(material)
            if corners and {pid for pair in corners for pid in pair}==walls:
                break
            corners={}
        raw_local=[f for scan in section["local"] for f in scan["frames"]]
        for frame,raw in zip(frames[len(section["primary"]["frames"]):],raw_local):
            if not corners or raw["issues"] or not walls<=raw["sections"].keys():
                continue
            material={p:shape(raw["sections"][p]) for p in walls}
            gaps=wall_gaps(material,corners)
            if any(gaps[pair]>limit for pair,limit in corners.items()):
                continue
            frame["joints"]=[dict(parts=list(pair),gapMm=gap,connectionIds=links.get(frozenset(pair),[]),
                                  priorGeometryPair=True) for pair,gap in gaps.items()]
            for p in sorted(walls):
                frame["roles"][p]="主体板"
                ledger[p]["hits"].append(dict(scan=frame["scan"],stationMm=frame["stationMm"],role="主体板"))
    for i,scan in enumerate([section["primary"],*section["local"]]):
        scan_frames=[f for f in frames if f["scan"]==i]
        group=scan_group(candidate["groups"],scan)
        if i==0 and not plate_groups:
            ids = {m["partId"] for m in group["members"].values() if m["source"]=="型材延伸"}
            top = group["components"][0]
            ids &= set(top["partIds"])
            ranges = {pid:[] for pid in ids}
            for pid in ids:
                stable_sections(pid,parts[pid],scan,intervals=ranges[pid])
            leader = dominant_profile(ranges)
            if leader and leader[0] in top["partIds"] and sum(
                    top["prioritySupportMm"]-c["prioritySupportMm"]<=tol.MAIN_SUPPORT_TIE_MM for c in group["components"])==1:
                group = dict(group,components=[dict(top,partIds=[leader[0]])])
        junction_issues = {}
        profiles,pending=profile_body_sections(scan,group,parts,scan_frames,links,False,
                                               primary=i==0,lands=lands,issues=junction_issues,established={p for p,row in ledger.items() if row["hits"]})
        pending_profiles.update(pending)
        for pid in pending & junction_issues.keys():
            ledger[pid].setdefault("geometryFactIssues", {})["profileJunction"] = "；".join(sorted(junction_issues[pid]))
        for pid,evidence in profiles.items():
            row=ledger[pid]
            row.setdefault("profileEvidence",[]).append(dict(scan=i,**evidence))
            reason=evidence["source"]+"，原生规格 "+row["profile"]
            if evidence.get("bodyPartIds"):
                reason+="，相邻主体截面成员 "+"、".join(parts[k]["part"] for k in evidence["bodyPartIds"])
            row["reason"]=reason
            for index in evidence["stations"]:
                f=scan_frames[index]
                f["roles"][pid]="整体型材段"
                row["hits"].append(dict(scan=i,stationMm=f["stationMm"],role="整体型材段"))

    main_ids = frozenset(pid for pid,row in ledger.items() if row.get("profileEvidence") or
                         len({h["stationMm"] for h in row["hits"] if h["scan"]==0})>=2)
    return main_ids, tuple(plate_groups), pending_profiles


def overhangs_body_end(seen, frames, host):
    """A lapped plate held by `host` at every body station it occupies, then running past the body's end.

    `seen` are the frame indices the plate occupies. Within one scan they must start (or end) where the
    host is present, including the station before entering, and continue into stations with no body
    material at all up to the end of that scan.
    """
    for scan_id, occupied in groupby(seen, key=lambda i: frames[i]["scan"]):
        run = list(occupied)
        same = [i for i, f in enumerate(frames) if f["scan"] == scan_id]
        for order in (run, run[::-1]):
            inside = [i for i in order if frames[i]["roles"]]
            if not inside or len(inside) == len(order) or order[:len(inside)] != inside:
                continue
            step = 1 if order is run else -1
            before, tail = order[0] - step, order[-1]
            beyond = [i for i in same if (i - tail) * step > 0]
            if (before in same and host in frames[before]["roles"]
                    and all(host in frames[i]["roles"] for i in inside)
                    and all(not frames[i]["roles"] for i in order[len(inside):] + beyond)):
                break
        else:
            return False
    return True


def settle_nonmembers(ledger, frames, section, candidate, parts, pending_profiles):
    """Resolve nonmembers against the body actually present throughout their observations."""
    main={pid for pid,row in ledger.items() if row["state"]=="MAIN"}
    if not main:
        for row in ledger.values():
            row.update(state="REVIEW",role=None,reason="构件缺少已确认的主体区段")
        return []
    if not any(row["state"]=="REVIEW" for row in ledger.values()):
        return []
    profiles={m["partId"] for g in candidate["groups"] for m in g["members"].values()
              if m["source"]=="型材延伸"}
    coverage={}
    terminal_contacts=[]
    for i,scan in enumerate([section["primary"],*section["local"]]):
        local=[f for f in frames if f["scan"]==i]
        groups={frozenset(f["roles"]) for f in local if f["roles"] and set(f["roles"])<=main}
        axis=np.asarray(scan["direction"])
        aligned=scan_group(candidate["groups"],scan)
        transverse=profiles-{m["partId"] for m in aligned["members"].values() if m["source"]=="型材延伸"}
        contacts={}
        for f,raw in zip(local,scan["frames"]):
            present=set(f["participating"])
            if raw["issues"] or present & pending_profiles:
                continue
            key=(i,f["stationMm"])
            support=next((g & present for g in sorted(groups,key=lambda g: (-len(g & present),sorted(g)))
                          if len(g & present)>=max(1,len(g)-1)),None)
            if support:
                coverage[key]=support
                continue
            # An oblique terminal block can occupy stations beyond the last
            # main member. Require a measured end-face interface to that body.
            for host in sorted((transverse & present) - main):
                for pid in sorted(main & profiles):
                    samples=[s for a,s in ledger[pid]["observations"] if a==i]
                    if not samples or min(samples)<=f["stationMm"]<=max(samples):
                        continue
                    sign=1 if f["stationMm"]>max(samples) else -1
                    contact_key=(pid,host,sign)
                    if contact_key not in contacts:
                        fact=end_face_contact(parts[pid],parts[host],axis*sign,full_face=True)
                        contacts[contact_key]=fact
                        if fact:
                            terminal_contacts.append(dict(scan=i,body=pid,host=host,**fact))
                    if contacts[contact_key]:
                        coverage[key]={pid,host}
                        break
                if key in coverage:
                    break
    for pid,row in ledger.items():
        if row["state"]!="REVIEW" or row["hits"] or pid in pending_profiles:
            continue
        stations=[tuple(s) for s in row["observations"]]
        if stations and all(s in coverage for s in stations):
            witnesses=set().union(*(coverage[s] for s in stations))
            row.update(state="OUTSIDE_BODY",role=None,
                       reason=f"核对 {len(stations)} 个实材站位。主体已有跨站接续，该件未组成或接替主体截面。",
                       bodyWitnessIds=sorted(witnesses))
    # A curved body is the one profile proven continuous along its whole path. A part lying wholly
    # between the first and last path stations cannot compose it, even when no station plane cuts it.
    body=section["primary"].get("curvedPathId")
    for pid in section["primary"].get("containedPartIds",[]) if body in main else []:
        row=ledger[pid]
        if row["state"]=="REVIEW" and not row["hits"] and not row["observations"] and pid not in pending_profiles:
            row.update(state="OUTSIDE_BODY",role=None,bodyWitnessIds=[body],
                       reason="位于已连续核实的整体型材路径首末站位之间，主材由该型材单独构成。")
    return terminal_contacts


def attach_relation_issues(ledger, issues):
    if not issues:
        return
    ledger["relationIssues"] = issues
    by_id = defaultdict(list)
    for issue in issues:
        ids = issue.get("parts") or [issue["part"]]
        location = "/".join(ids)
        if issue.get("face"):
            location += "/" + issue["face"]
        for pid in ids:
            by_id[pid].append(f"{location} {issue['reason']}")
    for row in ledger["parts"]:
        if row["partId"] in by_id:
            row["reason"] = "；".join(filter(None, [row.get("reason"), *by_id[row["partId"]]]))
