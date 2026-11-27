"""Trace plate groups and native profile bodies through frozen material sections."""
import argparse
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
from shapely.geometry import MultiPoint, Polygon, shape

from zijinhua_tekla.classifiers.section_main_material import follow_shared_wall_cells, match_section, strip, trace_body_sections
from zijinhua_tekla.classifiers.body_membership import flat_spine_roles, longitudinal_body
from zijinhua_tekla.classifiers.native_section_trial import basis
from zijinhua_tekla import tolerances as tol
from zijinhua_tekla.classifiers.profile_body_sections import profile_body_sections, end_face_contact, scan_group


def read(path):
    return json.loads(path.read_bytes())


def write_report(out, folder):
    name=out["assembly"]
    lines=[f"# {name} 逐实例主材清单","",
           "主材范围为本构件柱身或梁身。站位单位 mm。主轴站位和局部轴站位各自使用对应切片坐标系。",
           "", "|零件编号|实例 ID|原生规格|主体标记|截面依据|",
           "|---|---|---|---|---|"]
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
    from itertools import groupby
    for (scan,_),group in groupby(out["frames"],key=lambda f:(f["scan"],sorted(f["roles"].items()))):
        frames=list(group)
        roles="、".join(f"{pid} {role}" for pid,role in frames[0]["roles"].items()) or "主体截面未确认"
        lines.append(f"|{scan}|{frames[0]['stationMm']:.2f}|{frames[-1]['stationMm']:.2f}|{len(frames)}|{roles}|")
    (folder/f"{name}.md").write_text("\n".join(lines),encoding="utf8")


def attachment_evidence(part, main, normals, links):
    vertices=np.array([v for face in part["finalFaces"] for loop in face["loops"] for v in loop["vertices"]])
    for opening in main["openings"]:
        if not opening["through"] or not links.get(frozenset([part["id"],main["id"]])):
            continue
        rims=opening["rims"]
        face=next(f for f in main["finalFaces"] if f["id"]==rims[0]["face"])
        normal=np.array(face["normal"])
        origin=np.array(rims[0]["center"])
        uv=basis(normal)
        footprint=MultiPoint((vertices-origin)@uv).convex_hull
        depth=sorted([0.,(np.array(rims[1]["center"])-origin)@normal])
        material=(vertices-origin)@normal
        # Test depth overlap independently of face flushness, retaining any
        # protrusion as a measured fact about the insert.
        if not depth[0] < (material.min()+material.max())/2 < depth[1]:
            continue
        for rim in rims:
            f=next(f for f in main["finalFaces"] if f["id"]==rim["face"])
            l=next(l for l in f["loops"] if l["id"]==rim["loop"])
            if not Polygon((np.array(l["vertices"])-origin)@uv).covers(footprint):
                break
        else:
            return dict(reason="独立零件投影完全落在外壁两侧孔口内，厚度中心位于孔深范围内", host=main["id"], rims=rims,
                        depthRangeMm=depth,partDepthRangeMm=[float(material.min()),float(material.max())],
                        protrusionMm=float(max(0,depth[0]-material.min(),material.max()-depth[1])),
                        connectionIds=links[frozenset([part["id"],main["id"]])])
    # A secondary plate stacked against a flange face occupies a different
    # thickness layer. Require actual finite face overlap on the source solids.
    if len(normals[part["id"]])!=1 or len(normals[main["id"]])!=1:
        return None
    n=np.asarray(normals[part["id"]][0])
    if abs(n@normals[main["id"]][0])<tol.PARALLEL_COS:
        return None
    uv=basis(n)
    for f in part["finalFaces"]:
        if abs(n@f["normal"])<tol.PARALLEL_COS:
            continue
        a=np.array(f["loops"][0]["vertices"])
        for g in main["finalFaces"]:
            if np.dot(f["normal"],g["normal"])>-tol.PARALLEL_COS:
                continue
            b=np.array(g["loops"][0]["vertices"])
            if max(abs((b-a[0])@n))>.1 or len(f["loops"])!=1 or len(g["loops"])!=1:
                continue
            overlap=Polygon((a-a[0])@uv).intersection(Polygon((b-a[0])@uv)).area
            if overlap>.01:
                return dict(reason="板面贴合已确认翼缘，厚度位于翼缘另一层",host=main["id"],
                            faceIds=[f["id"],g["id"]],overlapAreaMm2=overlap)
    return None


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
    return dict(hostIds=sorted(bounds),connectionIds=sorted({w for h in bounds for w in links[frozenset((pid,h))]}),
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
    links=defaultdict(list)
    for w in candidate["modelWelds"]+candidate["boltRelations"]:
        links[frozenset(w["parts"])].append(w["id"])
    ledger={pid:dict(partId=pid,position=p["part"],profile=p["native"]["profile"],observations=[], hits=[], alternatives=[]) for pid,p in parts.items()}
    frames=[]
    samples=[]
    for i,scan in enumerate([section["primary"],*section["local"]]):
        axis=np.array(scan["direction"])
        basis=np.array(scan["basis"])
        group=scan_group(candidate["groups"],scan)
        reference=(np.array(group["components"][0]["referencePointAtZero"])-scan["origin"])@basis
        for frame in scan["frames"]:
            options=[]
            station=frame["stationMm"]
            ref=[i,station]
            for pid,section_geo in frame["sections"].items():
                ledger[pid]["observations"].append(ref)
                if not any(abs(np.dot(n,axis))<=np.sin(np.radians(20)) for n in normals[pid]):
                    continue
                s=strip(pid,shape(section_geo))
                if s:
                    options.append(s)
            result=dict(scan=i,stationMm=station,participating=list(frame["sections"]),
                        stripIds=[s["pid"] for s in options],roles={},joints=[])
            samples.append((options,reference,basis[2]))
            frames.append(result)
    tracked=set()
    independent = args.system == "BODY"
    plate_samples=samples if args.system in ("H","BOX") else []
    for strips,ref,up in plate_samples:
        matches=match_section(strips,args.system,links,ref,up)
        if matches:
            tracked.update(frozenset(j["parts"]) for j in matches[0][2])
    proposals=[match_section(strips,args.system,links,ref,up,tracked) if plate_samples else []
               for strips,ref,up in samples]
    if plate_samples:
        offset=0
        for scan in [section["primary"],*section["local"]]:
            window=slice(offset,offset+len(scan["frames"]))
            unrestricted=[match_section(strips,args.system,links,None,up,tracked) for strips,_,up in samples[window]]
            proposals[window]=trace_body_sections(frames[window],proposals[window],unrestricted)
            offset=window.stop
    # If a short frame sits just inside another quartet made of the same
    # continuing outer wall instances, its projection past their end does
    # not turn that inner frame into a new body segment.
    nested={}
    for frame,(strips,_,_),matches in zip(frames,samples,proposals):
        if args.system!="BOX" or not matches:
            continue
        by_id={s["pid"]:s for s in strips}
        scan=frame["scan"]
        area,outer,_=matches[0]
        for _,inner,_ in matches[1:]:
            if set(inner)&set(outer):
                continue
            outer_strips=[by_id[p] for p in outer]
            hull=MultiPoint([x for s in outer_strips for x in s["geometry"].convex_hull.exterior.coords]).convex_hull
            if not all(hull.covers(by_id[p]["geometry"]) for p in inner):
                continue
            def observed_span(pid):
                stations=[x for i,x in ledger[pid]["observations"] if i==scan]
                return max(stations)-min(stations)
            if min(map(observed_span,outer))<=max(map(observed_span,inner)):
                continue
            for pid in inner:
                nested[pid]=dict(outerIds=sorted(outer),scan=scan,stationMm=frame["stationMm"])
    proposals=[[m for m in matches if not (set(m[1]) & nested.keys())] for matches in proposals]
    side_cells = {}
    if args.system=="BOX" and section["local"]:
        raw = [f for scan in [section["primary"],*section["local"]] for f in scan["frames"]]
        side_cells = follow_shared_wall_cells(frames,samples,proposals,links,tracked,raw)
    for f,matches in zip(frames,proposals):
        f["alternativeCount"]=max(0,len(matches)-1)
        if matches:
            _,roles,joints=matches[0]
            f.update(roles=roles,joints=joints)
            for pid,role in roles.items():
                ledger[pid]["hits"].append(dict(scan=f["scan"],stationMm=f["stationMm"],role=role))
            for _,alt,_ in matches[1:]:
                for pid in set(alt)-set(roles):
                    ledger[pid]["alternatives"].append([f["scan"],f["stationMm"]])
    pending_profiles=set()
    body_segments = []
    system = args.system
    if independent:
        scan = section["primary"]
        group = scan_group(candidate["groups"],scan)
        membership = longitudinal_body(scan,group,normals,links)
        # Naming consumes fixed members. A template cannot add or remove a plate.
        from itertools import groupby
        for members, items in groupby(enumerate(membership),key=lambda item:item[1]):
            indices = [i for i,_ in items]
            if not members or len(indices)<2:
                continue
            names = defaultdict(float)
            named = {}
            last_names = set()
            for i in (indices if len(members)>1 else ()):
                strips,_,up = samples[i]
                selected = [s for s in strips if s["pid"] in members]
                here = {}
                for kind in ("BOX","H"):
                    for _,roles,_ in match_section(selected,kind,links,None,up):
                        if roles.keys()==members:
                            here[kind]=roles
                            break
                if not here:
                    material = scan["frames"][i]["sections"]
                    roles = flat_spine_roles({p:shape(material[p]) for p in members},links)
                    if roles:
                        here["一字形（带纵向条板）"]=roles
                for kind in last_names & here.keys():
                    names[kind] += frames[i]["stationMm"]-frames[i-1]["stationMm"]
                    named[kind] = here[kind]
                last_names=set(here)
            length = frames[indices[-1]]["stationMm"]-frames[indices[0]]["stationMm"]
            sustained = [name for name,span in names.items() if span > length/2]
            kind = sustained[0] if len(sustained)==1 else "拼板（截面类型待定）"
            if len(members)==1:
                kind = "单板"
            roles = named.get(kind,{p:"主体板" for p in members})
            body_segments.append(dict(startMm=frames[indices[0]]["stationMm"],endMm=frames[indices[-1]]["stationMm"],
                                      partIds=sorted(members),sectionType=kind))
            for i in indices:
                frames[i]["roles"]=roles
                for pid in members:
                    role = roles[pid]
                    ledger[pid]["hits"].append(dict(scan=0,stationMm=frames[i]["stationMm"],role=role))
                    ledger[pid]["reason"]="按零件实例沿主体轴连续追踪，实材在多个相邻站位组成主体"
        segment_names = {s["sectionType"] for s in body_segments}
        system = next(iter(segment_names)) if len(segment_names)==1 else "分段拼板" if segment_names else "主体待核"
        # Carry the primary box into local scans only where the four original
        # walls still meet at the same four corners on the measured section.
        wall_sets = {tuple(s["partIds"]) for s in body_segments}
        if system=="BOX" and len(wall_sets)==1 and section["local"]:
            walls=set(next(iter(wall_sets)))
            corners={}
            for (strips,_,up),frame in zip(samples,frames):
                if frame["scan"] or frame["roles"].keys()!=walls:
                    continue
                hosts=[s for s in strips if s["pid"] in walls]
                matches=match_section(hosts,"BOX",links,None,up)
                if matches:
                    widths={s["pid"]:s["width"] for s in hosts}
                    corners={tuple(j["parts"]):min(widths[p] for p in j["parts"])/2 for j in matches[0][2]}
                    break
            raw_local=[f for scan in section["local"] for f in scan["frames"]]
            for frame,raw in zip(frames[len(section["primary"]["frames"]):],raw_local):
                if not corners or raw["issues"] or not walls<=raw["sections"].keys():
                    continue
                material={p:shape(raw["sections"][p]) for p in walls}
                gaps={pair:material[pair[0]].distance(material[pair[1]]) for pair in corners}
                if any(gaps[pair]>limit for pair,limit in corners.items()):
                    continue
                frame["joints"]=[dict(parts=list(pair),gapMm=gap,connectionIds=links.get(frozenset(pair),[]),
                                      priorGeometryPair=True) for pair,gap in gaps.items()]
                for p in sorted(walls):
                    frame["roles"][p]="箱体外壁"
                    ledger[p]["hits"].append(dict(scan=frame["scan"],stationMm=frame["stationMm"],role="箱体外壁"))
    for i,scan in enumerate([section["primary"],*section["local"]]):
        if independent and not body_segments:
            break
        scan_frames=[f for f in frames if f["scan"]==i]
        group=scan_group(candidate["groups"],scan)
        profiles,pending=profile_body_sections(scan,group,parts,scan_frames,links,args.system=="PROFILE",
                                               primary=i==0,established={p for p,row in ledger.items() if row["hits"]})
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
    for pid,row in ledger.items():
        roles=sorted({h["role"] for h in row["hits"]})
        if not row["observations"]:
            row.update(state="REVIEW",role=None,reason="采样站位未取得该实例的实材截面")
        elif pid in nested:
            row.update(state="OUTSIDE_BODY",role=None,reason="短板框位于跨站延续的四壁内部",nestedEvidence=nested[pid])
        elif roles and (row.get("profileEvidence") or len({h["stationMm"] for h in row["hits"] if h["scan"]==0})>=2):
            row.update(state="MAIN",role=roles[0] if len(roles)==1 else "分段主体板")
        elif roles or row["alternatives"]:
            row.update(state="REVIEW",role=None)
        elif pid in side_cells:
            row.update(state="OUTSIDE_BODY",role=None,sideCellEvidence=side_cells[pid],
                       reason="原柱身四壁在该段持续闭合；此板在共用壁外侧组成局部箱格。")
        elif pid in pending_profiles:
            row.update(state="REVIEW",role=None,reason="纵向型材的主体空间分量或跨站截面尚未确定")
        elif not normals[pid]:
            row.update(state="OUTSIDE_BODY",role=None,reason="未参与已识别的主体方向和截面接续")
        else:
            witnessed=[f for f in frames if pid in f["participating"]]
            if all(pid not in f["stripIds"] for f in witnessed):
                row.update(state="OUTSIDE_BODY",role=None,reason="截面或板面方向与主体纵向板带不符")
            elif any(any(role!="整体型材段" for role in f["roles"].values()) for f in witnessed):
                row.update(state="OUTSIDE_BODY",role=None,reason="与已辨认主体板组同站，位于该组之外")
            else:
                reason=("与整体型材同站，纵向板是否参与组合截面待核" if any(f["roles"] for f in witnessed)
                        else "所在站位缺少完整主体板组")
                row.update(state="REVIEW",role=None,reason=reason)
    for pid,row in ledger.items():
        if row["state"]!="REVIEW" or row["hits"] or row["alternatives"]:
            continue
        for host,body in ledger.items():
            if body["state"]!="MAIN" or not (body["role"]=="箱体外壁" or body["role"].endswith("翼缘")):
                continue
            fact=attachment_evidence(parts[pid],parts[host],normals,links)
            if fact and ("overlapAreaMm2" not in fact or body["role"].endswith("翼缘")):
                row.update(state="OUTSIDE_BODY",attachmentEvidence=fact,reason=fact["reason"])
                break
    terminals=settle_nonmembers(ledger,frames,section,candidate,parts,pending_profiles)
    main = {p for p,row in ledger.items() if row["state"]=="MAIN"}
    main_frames = [f for f in frames if f["scan"]==0]
    for pid,row in ledger.items():
        if (row["state"]!="REVIEW" or row["hits"] or row["alternatives"] or not normals[pid]
                or any(i for i,_ in row["observations"]) or not main):
            continue
        fact = local_side_attachment(pid,main,parts,links,section["primary"],main_frames)
        if fact:
            row.update(state="OUTSIDE_BODY",role=None,sideAttachmentEvidence=fact,
                       reason="与主体直接连接，局部搭接；板件位于已确认主体材料带侧方，未接替主体。")
    for pid,row in ledger.items():
        if (row["state"]!="REVIEW" or row["hits"] or row["alternatives"] or not main
                or section["local"]):
            continue
        fact=local_occupancy(pid,parts[pid],main,main_frames,section["primary"],links,bool(normals[pid]))
        if fact:
            row.update(state="OUTSIDE_BODY",role=None,occupancyEvidence=fact,reason=fact["reason"])
    out=dict(assembly=name,system=system,batchId=geom["batchId"],sectionsSha256=sha256(args.section.read_bytes()).hexdigest(),
             terminalContacts=terminals or [],
             referencePlaneToleranceDeg=20,parts=list(ledger.values()),frames=frames)
    if independent:
        out["bodySegments"] = body_segments
    args.output.mkdir(parents=True,exist_ok=True)
    (args.output/f"{name}.json").write_text(json.dumps(out,ensure_ascii=False,allow_nan=False),encoding="utf8")
    write_report(out,args.output)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ("geometry","directions","candidates","section","output"):
        parser.add_argument(key,type=Path)
    parser.add_argument("--system",choices=["BODY","BOX","H","PROFILE"],required=True)
    run(parser.parse_args())
