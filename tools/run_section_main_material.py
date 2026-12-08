"""Trace plate groups and native profile bodies through frozen material sections."""
import argparse
from collections import defaultdict
from hashlib import sha256
from itertools import groupby
import json
from pathlib import Path

import numpy as np
from shapely.geometry import MultiPoint, shape

from zijinhua_tekla.frozen_io import read
from zijinhua_tekla.classifiers.section_main_material import describe_longitudinal_form, name_plate_segment, strip
from zijinhua_tekla.classifiers.body_membership import longitudinal_body
from zijinhua_tekla.classifiers.profile_body_sections import profile_body_sections, scan_group, dominant_profile
from zijinhua_tekla.geometry_facts.body_form import body_form_facts
from zijinhua_tekla.geometry_facts.profile_junctions import end_face_contact
from zijinhua_tekla.geometry_facts.sections import axial_end_pairs, longitudinal_plate, seam_limits, stable_sections, wall_gaps


def write_report(out, folder):
    name=out["assembly"]
    lines=[f"# {name} 逐实例主材清单","",
           "主材范围为本构件柱身或梁身。站位单位 mm。主轴站位和局部轴站位各自使用对应切片坐标系。",
           "", "|零件编号|实例 ID|原生规格|主体标记|截面依据|",
           "|---|---|---|---|---|"]
    form = out["bodyForm"]
    axis = form["axis"]
    bends = f"，{axis['bendCount']} 个折点" if axis["bendCount"] is not None else ""
    lines[3:3] = ["", f"主材形态：{form['form']}。沿轴截面：{form['sectionVariation']}。轴线：{axis['shape']}{bends}。"]
    if out.get("missingFacts"):
        lines[3:3] = ["", *out["missingFacts"].values()]
    for row in sorted(out["parts"],key=lambda r:(r["state"]!="MAIN",r["position"],r["partId"])):
        role=row["role"] or ("主体之外" if row["state"]=="OUTSIDE_BODY" else "待核")
        if row["hits"]:
            first=row["hits"][0]
            reason=f"共 {len(row['hits'])} 次截面命中；例：轴 {first['scan']}，站位 {first['stationMm']:.2f}"
        else:
            reason=row.get("reason","待核")
            if "attachmentEvidence" in row:
                reason+="，宿主 "+row["attachmentEvidence"]["host"]
            if "nestedEvidence" in row:
                reason+="，同站外壁 "+"/".join(row["nestedEvidence"]["outerIds"])
        lines.append(f"|{row['position']}|{row['partId']}|{row['profile']}|{role}|{reason}|")
    lines.extend(["","## 主体截面沿轴交接","",
                  "按实际采样顺序合并连续相同的实例组合，首末为采样站位。缺少主体截面见证的站位单列。",
                  "","|轴|首站|末站|站数|主体实例与角色|","|---|---:|---:|---:|---|"])
    for (scan,_),group in groupby(out["frames"],key=lambda f:(f["scan"],sorted(f["roles"].items()))):
        frames=list(group)
        roles="、".join(f"{pid} {role}" for pid,role in frames[0]["roles"].items()) or "主体截面未确认"
        lines.append(f"|{scan}|{frames[0]['stationMm']:.2f}|{frames[-1]['stationMm']:.2f}|{len(frames)}|{roles}|")
    (folder/f"{name}.md").write_text("\n".join(lines),encoding="utf8")


def local_side_attachment(pid, main, parts, links, scan, main_frames):
    """A connected local plate beside the actual material bands of a continuing body."""
    linked = {host for host in main if links.get(frozenset((pid,host)))}
    if not linked:
        return None
    axis,uv,origin = map(np.asarray,(scan["direction"],scan["basis"],scan["origin"]))
    def vertices(part_id):
        return np.asarray([v for f in parts[part_id]["finalFaces"] for loop in f["loops"] for v in loop["vertices"]])-origin
    points = vertices(pid)
    lo,hi = np.min(points@axis),np.max(points@axis)
    bounds = []
    cross_span = max(np.ptp(points@uv,axis=0))
    for host in linked:
        along = vertices(host)@axis
        overlap = min(hi,along.max())-max(lo,along.min())
        if overlap > 0 and hi-lo < np.ptp(along)/2 and (overlap >= (hi-lo)/2-.1 or hi-lo < cross_span):
            bounds.append(host)
    if not bounds:
        return None
    observed = [i for i,f in enumerate(main_frames) if set(f["roles"]).intersection(bounds)]
    near = [i for i in observed if lo-.1<=main_frames[i]["stationMm"]<=hi+.1]
    if len(near)<2:
        # A cut or connection plate at the tip can start beyond the last
        # stable sample. Only project nearby, unchanged straight profiles.
        if len(main)!=1:
            return None
        native = parts[bounds[0]]["native"]
        if native.get("kind")!="STRAIGHT_BEAM_PATH_AND_PROFILE":
            return None
        path = np.subtract(native["pathEnd"],native["pathStart"])
        if np.linalg.norm(path@uv)>.1:
            return None
        reach = max(np.ptp(vertices(bounds[0])@uv,axis=0))
        near = sorted(observed,key=lambda i:abs(main_frames[i]["stationMm"]-(lo+hi)/2))[:2]
        if len(near)<2 or any(max(lo-main_frames[i]["stationMm"],main_frames[i]["stationMm"]-hi)>reach for i in near):
            return None
        reference = [shape(scan["frames"][i]["sections"][bounds[0]]) for i in near]
        if reference[0].boundary.hausdorff_distance(reference[1].boundary)>.1:
            return None
    footprint = MultiPoint(points@uv).convex_hull
    stations = []
    for i in near:
        f,raw = main_frames[i],scan["frames"][i]
        if raw["issues"]:
            return None
        for host in f["roles"]:
            material = shape(raw["sections"][host])
            if footprint.intersects(material.buffer(-.1)):
                return None
        stations.append(f["stationMm"])
    return dict(hostIds=sorted(bounds),connectionIds=sorted({w for h in bounds for w in links[frozenset((pid,h))]},key=str),
                rangeMm=[lo,hi],witnessRangeMm=[min(stations),max(stations)])


def local_occupancy(pid, part, main, frames, scan, links, is_plate):
    """Resolve local occupancy relative to the continuing or terminal body section."""
    points = np.array([v for face in part["finalFaces"] for loop in face["loops"] for v in loop["vertices"]])
    points = points-scan["origin"]
    stations = points@scan["direction"]
    lo,hi = float(stations.min()),float(stations.max())
    transverse = MultiPoint(points@scan["basis"]).convex_hull
    width = max(transverse.bounds[2]-transverse.bounds[0],transverse.bounds[3]-transverse.bounds[1])
    if hi-lo > width+.1:
        return None
    body = [frozenset(f["roles"]) if f["roles"] and set(f["roles"])<=main else frozenset() for f in frames]
    before = [i for i,f in enumerate(frames) if f["stationMm"]<lo]
    after = [i for i,f in enumerate(frames) if f["stationMm"]>hi]
    inside = [i for i,f in enumerate(frames) if pid in f["participating"]]
    if not inside or any(scan["frames"][i]["issues"] for i in inside):
        return None
    if before and after:
        start,end = before[-1],after[0]
        if body[start] and all(body[i]==body[start] for i in range(start,end+1)):
            return dict(rangeMm=[lo,hi],hostIds=sorted(body[start]),
                        reason="该件仅在局部占位，进入前、占位期间和离开后均由相同实例连续组成主体截面。")
    if not is_plate:
        return None
    # At either extremity compare two consecutive complete body sections.
    # A short splice aligned with an existing material band must remain open.
    supported = [i for i,ids in enumerate(body) if ids]
    if len(supported)<2:
        return None
    if hi<frames[supported[0]]["stationMm"]:
        near=supported[:2]
    elif lo>frames[supported[-1]]["stationMm"]:
        near=supported[-2:]
    else:
        return None
    first,last=near
    hosts=body[first]
    if last!=first+1 or hosts!=body[last] or not any(links.get(frozenset((pid,h))) for h in hosts):
        return None
    free_tip = all(set(frames[i]["participating"])=={pid} for i in inside)
    shapes = [shape(scan["frames"][i]["sections"][pid]) for i in inside]
    changing_free_tip = free_tip and any(shapes[0].boundary.hausdorff_distance(s.boundary)>.1 for s in shapes[1:])
    for i in near:
        raw = scan["frames"][i]
        if raw["issues"]:
            return None
        bands = [shape(raw["sections"][h]) for h in hosts]
        envelope = MultiPoint([v for g in bands for v in g.convex_hull.exterior.coords]).bounds
        if max(lo-frames[i]["stationMm"],frames[i]["stationMm"]-hi,hi-lo)>max(envelope[2]-envelope[0],envelope[3]-envelope[1]):
            return None
        for band in bands:
            overlap=transverse.intersection(band).area
            if overlap>=band.area/2 or (not changing_free_tip and overlap>=transverse.area/2):
                return None
    return dict(rangeMm=[lo,hi],hostIds=sorted(hosts),stationsMm=[frames[i]["stationMm"] for i in near],
                reason="端部局部板与主体相连，截面未接替原主体材料带。")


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
    return terminal_contacts


def identify_body(section,candidate,parts,normals,links,lands,frames,ledger):
    """Trace plate and native profile continuity before fixing the instance IDs."""
    pending_profiles=set()
    scan = section["primary"]
    group = scan_group(candidate["groups"],scan)
    # Competing independent paths within the existing 0.1 mm support tolerance
    # must yield the same review decision whichever candidate is tried first.
    support = group["components"][0]["prioritySupportMm"]
    if any(g is not group and ("curvedPathId" in g or "curvedPathId" in group)
           and g["components"][0]["prioritySupportMm"] >= support - .1 for g in candidate["groups"]):
        return frozenset(), (), set()
    if "curvedPathId" in group:
        pid = group["curvedPathId"]
        if (scan.get("curvedPathId") != pid or len(frames) < 2
                or any(set(f["sections"]) != {pid} or f["issues"] for f in scan["frames"])):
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
            frames[i]["roles"] = dict.fromkeys(members,"主体板")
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
                    top["prioritySupportMm"]-c["prioritySupportMm"]<=.1 for c in group["components"])==1:
                group = dict(group,components=[dict(top,partIds=[leader[0]])])
        profiles,pending=profile_body_sections(scan,group,parts,scan_frames,links,False,
                                               primary=i==0,lands=lands,established={p for p,row in ledger.items() if row["hits"]})
        pending_profiles.update(pending)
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



def describe_body(section, plate_groups, samples, links, frames, ledger, main_ids):
    """Attach names to existing hits. Segment membership comes directly from the trace."""
    segments = []
    primary = section["primary"]["frames"]
    local_roles = None
    for members, indices in plate_groups:
        stations = (
            (primary[i]["stationMm"], [s for s in samples[i][0] if s["pid"] in members],
             {p:shape(primary[i]["sections"][p]) for p in members}, samples[i][1])
            for i in indices
        )
        kind, roles = name_plate_segment(members, stations, links)
        segments.append(dict(startMm=primary[indices[0]]["stationMm"],endMm=primary[indices[-1]]["stationMm"],
                             partIds=sorted(members),sectionType=kind))
        for i in indices:
            for pid in members:
                frames[i]["roles"][pid] = roles[pid]
        local_roles = roles
    names = {s["sectionType"] for s in segments}
    if len(names)==1 and len({members for members,_ in plate_groups})==1:
        for frame in frames:
            if frame["scan"]:
                for pid in frame["roles"].keys() & local_roles.keys():
                    frame["roles"][pid] = local_roles[pid]
    by_station = {(f["scan"],f["stationMm"]):f["roles"] for f in frames}
    for pid in main_ids:
        for hit in ledger[pid]["hits"]:
            hit["role"] = by_station[hit["scan"],hit["stationMm"]][pid]
    if not segments:
        return segments, "PROFILE" if main_ids else "主体待核"
    return segments, next(iter(names)) if len(names)==1 else "分段拼板"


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


def run(args):
    geom=read(args.geometry)
    directions=read(args.directions)
    spatial=read(args.candidates)
    section=read(args.section)
    name=section["assembly"]
    if (len({s["batchId"] for s in [geom,directions,spatial,section]})!=1 or
            section["candidateSha256"]!=sha256(args.candidates.read_bytes()).hexdigest() or
            directions["sourceSha256"]!=sha256(args.geometry.read_bytes()).hexdigest()):
        raise ValueError("Inconsistent frozen sources")
    parts={r["id"]:r for r in geom["parts"] if r["assembly"]==name}
    if set(parts)!=set(section["positions"]):
        raise ValueError("Assembly membership differs")
    candidate=next(a for a in spatial["assemblies"] if a["assembly"]==name)
    normals={r["partId"]:[reg["plateNormal"] for reg in r["regions"] if reg["plateNormal"] is not None]
             for r in directions["parts"] if r["assembly"]==name}
    if "geometryRelations" not in candidate:
        raise ValueError("主轴缺少同批跨件关系，请重跑关系和主轴")
    lands=defaultdict(list)
    for rel in candidate["geometryRelations"]:
        a,b=rel["parts"]
        for fa,fb in rel.get("facePairs", []):
            lands[a,b].append(fa)
            lands[b,a].append(fb)
    links=defaultdict(list)
    for w in candidate.get("geometryRelations", [])+candidate["boltRelations"]:
        links[frozenset(w["parts"])].append(w["id"])
    ledger={pid:dict(partId=pid,position=p["part"],profile=p["native"]["profile"],observations=[], hits=[], alternatives=[]) for pid,p in parts.items()}
    frames=[]
    samples=[]
    for i,scan in enumerate([section["primary"],*section["local"]]):
        for frame in scan["frames"]:
            axis=np.asarray(frame.get("direction",scan["direction"]))
            basis=np.asarray(frame.get("basis",scan["basis"]))
            options=[]
            station=frame["stationMm"]
            ref=[i,station]
            for pid,section_geo in frame["sections"].items():
                ledger[pid]["observations"].append(ref)
                if not longitudinal_plate(axis,normals[pid]):
                    continue
                s=strip(pid,shape(section_geo))
                if s:
                    options.append(s)
            result=dict(scan=i,stationMm=station,participating=list(frame["sections"]),
                        stripIds=[s["pid"] for s in options],roles={},joints=[])
            if frame["issues"]:
                result["issues"] = frame["issues"]
            samples.append((options,basis[2]))
            frames.append(result)
    main_ids, plate_groups, pending_profiles = identify_body(section,candidate,parts,normals,links,lands,frames,ledger)
    shell_issues = section.get("shellIssues", {})
    affected = set(shell_issues)
    for frame in frames:
        if shell_issues.keys() & frame.get("issues", {}).keys():
            affected.update(frame["participating"])
    unresolved = affected - main_ids
    plate_ids = {pid for members, _ in plate_groups for pid in members}
    for pid,row in ledger.items():
        if pid in unresolved:
            row.update(state="REVIEW",role=None,reason=shell_issues.get(pid, "占位站有未测零件，无法排除参与主体"))
        elif not row["observations"]:
            row.update(state="REVIEW",role=None,reason="采样站位未取得该实例的实材截面")
        elif pid in main_ids:
            row.update(state="MAIN",role=None)
        elif row["hits"] or row["alternatives"]:
            row.update(state="REVIEW",role=None)
        elif pid in pending_profiles:
            row.update(state="REVIEW",role=None,reason="纵向型材的主体空间分量或跨站截面尚未确定")
        elif not normals[pid]:
            row.update(state="OUTSIDE_BODY",role=None,reason="未参与已识别的主体方向和截面接续")
        else:
            witnessed=[f for f in frames if pid in f["participating"]]
            if all(pid not in f["stripIds"] for f in witnessed):
                row.update(state="OUTSIDE_BODY",role=None,reason="截面或板面方向与主体纵向板带不符")
            elif any(plate_ids & f["roles"].keys() for f in witnessed):
                row.update(state="OUTSIDE_BODY",role=None,reason="与已辨认主体板组同站，位于该组之外")
            else:
                reason=("与整体型材同站，纵向板是否参与组合截面待核" if any(f["roles"] for f in witnessed)
                        else "所在站位缺少完整主体板组")
                row.update(state="REVIEW",role=None,reason=reason)
    for fact in candidate.get("platePairFacts", []):
        pid, host = fact["part"], fact["host"]
        row, body = ledger[pid], ledger[host]
        if row["state"] != "REVIEW" or row["hits"] or row["alternatives"] or body["state"] != "MAIN":
            continue
        if pid in pending_profiles or pid in unresolved or not row["observations"]:
            continue
        # A paired measurement identifies the layer or opening. L7 supplies
        # the host at the occupied stations, before L8 assigns any names.
        seen = [i for i,f in enumerate(frames) if pid in f["participating"]]
        if not all(host in frames[i]["roles"] for i in seen):
            continue
        if fact["kind"] == "INSIDE_OPENING":
            connections = links.get(frozenset((pid, host)))
            if not connections:
                continue
            proof = dict(fact, connectionIds=connections, reason="独立零件投影完全落在主体两侧孔口内，厚度中心位于孔深范围内")
        elif fact["kind"] == "STACKED_FACES":
            for scan_id, occupied in groupby(seen, key=lambda i: frames[i]["scan"]):
                indices = list(occupied)
                first, last = indices[0]-1, indices[-1]+1
                if (first < 0 or last >= len(frames) or
                        any(f["scan"] != scan_id or host not in f["roles"]
                            for f in frames[first:last+1])):
                    break
            else:
                proof = dict(fact, reason="板面与主体分层贴合，进入前、占位期间和离开后均由同一宿主连续占位")
                row.update(state="OUTSIDE_BODY", attachmentEvidence=proof, reason=proof["reason"])
            continue
        else:
            continue
        row.update(state="OUTSIDE_BODY", attachmentEvidence=proof, reason=proof["reason"])
    terminals=settle_nonmembers(ledger,frames,section,candidate,parts,pending_profiles | unresolved)
    main = {p for p,row in ledger.items() if row["state"]=="MAIN"}
    main_frames = [f for f in frames if f["scan"]==0]
    for pid,row in ledger.items():
        if (pid in unresolved or row["state"]!="REVIEW" or row["hits"] or row["alternatives"] or not normals[pid]
                or any(i for i,_ in row["observations"]) or not main or "curvedPathId" in section["primary"]):
            continue
        fact = local_side_attachment(pid,main,parts,links,section["primary"],main_frames)
        if fact:
            row.update(state="OUTSIDE_BODY",role=None,sideAttachmentEvidence=fact,
                       reason="与主体直接连接，局部搭接；板件位于已确认主体材料带侧方，未接替主体。")
    for pid,row in ledger.items():
        if (pid in unresolved or row["state"]!="REVIEW" or row["hits"] or row["alternatives"] or not main
                or section["local"] or "curvedPathId" in section["primary"]):
            continue
        fact=local_occupancy(pid,parts[pid],main,main_frames,section["primary"],links,bool(normals[pid]))
        if fact:
            row.update(state="OUTSIDE_BODY",role=None,occupancyEvidence=fact,reason=fact["reason"])
    body_segments, system = describe_body(section,plate_groups,samples,links,frames,ledger,main_ids)
    for pid in main_ids:
        roles = {h["role"] for h in ledger[pid]["hits"]}
        ledger[pid]["role"] = next(iter(roles)) if len(roles)==1 else "分段主体板"
    out=dict(assembly=name,system=system,batchId=geom["batchId"],sectionsSha256=sha256(args.section.read_bytes()).hexdigest(),
             terminalContacts=terminals or [],
             parts=list(ledger.values()),frames=frames)
    if shell_issues:
        out["shellIssues"] = shell_issues
        for pid, reason in shell_issues.items():
            ledger[pid]["reason"] = reason
    attach_relation_issues(out, candidate.get("relationIssues", []))
    out["bodySegments"] = body_segments
    facts = body_form_facts(section,frames,main_ids,parts)
    out["bodyForm"] = describe_longitudinal_form(body_segments,facts)
    published_main = {p["partId"] for p in out["parts"] if p["state"] == "MAIN"}
    if (published_main != main_ids
            or [frozenset(s["partIds"]) for s in body_segments] != [ids for ids,_ in plate_groups]):
        raise ValueError(f"{name} L8 命名与 L7 已确认的成员或分段不一致")
    if "endLandCandidates" not in candidate:
        out["missingFacts"] = {"endLandCandidates":"旧主轴资料缺少端面接续候选。跨件换板待核，可用同批关系重新生成主轴资料。"}
    if "platePairFacts" not in candidate and any(row["state"] == "REVIEW" for row in ledger.values()):
        out.setdefault("missingFacts", {})["platePairFacts"] = "旧资料缺少孔内包容及板面搭接见证，待核实例需从同批几何重建关系和主轴。"
    args.output.mkdir(parents=True,exist_ok=True)
    (args.output/f"{name}.json").write_text(json.dumps(out,ensure_ascii=False,allow_nan=False),encoding="utf8")
    write_report(out,args.output)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ("geometry","directions","candidates","section","output"):
        parser.add_argument(key,type=Path)
    parser.add_argument("--system", choices=["BODY"], default="BODY")
    run(parser.parse_args())
