"""Trace plate groups and native profile bodies through frozen material sections."""
import argparse
from collections import defaultdict
from itertools import groupby
from pathlib import Path

import numpy as np
from shapely.geometry import shape

from ..frozen_io import digest, read, write
from .l7_membership import attach_relation_issues, identify_body, overhangs_body_end, settle_nonmembers
from .l8_form import describe_body
from .judge.section_main_material import describe_longitudinal_form, strip
from ..geometry_facts.body_occupancy import occupancy_facts, side_attachment_facts
from ..interpretation.body_occupancy import local_occupancy, local_side_attachment
from ..geometry_facts.body_form import body_form_facts
from ..geometry_facts.sections import measure_body_layouts
from ..geometry_facts.sections import longitudinal_plate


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


def run(args):
    geom=read(args.geometry)
    directions=read(args.directions)
    spatial=read(args.candidates)
    section=read(args.section)
    name=section["assembly"]
    if (len({s["batchId"] for s in [geom,directions,spatial,section]})!=1 or
            section["candidateSha256"]!=digest(args.candidates) or
            directions["sourceSha256"]!=digest(args.geometry)):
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
            row.update(state="REVIEW",role=None,reason=row.get("geometryFactIssues", {}).get(
                "profileJunction", "纵向型材的主体空间分量或跨站截面尚未确定"))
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
        if fact["kind"] == "INSIDE_OPENING":
            if not all(host in frames[i]["roles"] for i in seen):
                continue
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
            bolts = [b["id"] for b in candidate.get("boltRelations", []) if set(b["parts"]) == {pid, host}]
            if bolts and overhangs_body_end(seen, frames, host):
                proof = dict(fact, boltIds=bolts, reason="板面与主体分层贴合并以螺栓连接，伸出主体端头处无主体材料，为跨构件接头板")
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
        measured = side_attachment_facts(pid, main, parts, links, section["primary"], main_frames)
        if "issue" in measured:
            row.setdefault("geometryFactIssues", {})["sideAttachment"] = measured["issue"]
            row["reason"] = measured["issue"]
        fact = local_side_attachment(measured)
        if fact:
            row.update(state="OUTSIDE_BODY",role=None,sideAttachmentEvidence=fact,
                       reason="与主体直接连接，局部搭接；板件位于已确认主体材料带侧方，未接替主体。")
    for pid,row in ledger.items():
        if (pid in unresolved or row["state"]!="REVIEW" or row["hits"] or row["alternatives"] or not main
                or section["local"] or "curvedPathId" in section["primary"]):
            continue
        measured = occupancy_facts(pid, parts[pid], main, main_frames, section["primary"], links, bool(normals[pid]))
        if "issue" in measured:
            row.setdefault("geometryFactIssues", {})["occupancy"] = measured["issue"]
            row["reason"] = "；".join(dict.fromkeys(row["geometryFactIssues"].values()))
        fact = local_occupancy(measured)
        if fact:
            row.update(state="OUTSIDE_BODY",role=None,occupancyEvidence=fact,reason=fact["reason"])
    measure_body_layouts(section["primary"], plate_groups, samples, links, frames)
    body_segments, system = describe_body(plate_groups,frames,ledger,main_ids)
    for pid in main_ids:
        roles = {h["role"] for h in ledger[pid]["hits"]}
        # "主体板" only marks stations whose section is not named; a single specific role elsewhere wins.
        specific = roles - {"主体板"}
        ledger[pid]["role"] = (next(iter(roles)) if len(roles)==1 else
                               next(iter(specific)) if len(specific)==1 else "分段主体板")
    out=dict(assembly=name,system=system,batchId=geom["batchId"],sectionsSha256=digest(args.section),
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
    write(args.output/f"{name}.json", out)
    write_report(out,args.output)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ("geometry","directions","candidates","section","output"):
        parser.add_argument(key,type=Path)
    parser.add_argument("--system", choices=["BODY"], default="BODY")
    run(parser.parse_args(argv))
