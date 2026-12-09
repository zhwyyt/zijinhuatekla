"""Run the candidate/section trial against a frozen R1 selection."""
import argparse
import gzip
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace


from zijinhua_tekla.t3.l1_source import unpack
from run_candidate_sections import sections
from zijinhua_tekla.frozen_io import digest, read, write
from zijinhua_tekla.classifiers.section_main_material import unresolved_body_form
from run_section_main_material import attach_relation_issues, run as identify_material
from zijinhua_tekla.geometry_facts.part_relations import relation_issues
from zijinhua_tekla.geometry_facts.planar_shell import assembly_shell
from zijinhua_tekla.geometry_facts.sections import end_lands_by_part


def primary_members(ledger):
    return {p["partId"] for p in ledger["parts"] if p["state"] == "MAIN"}


def membership_trial(folder, section, candidate, dirs):
    path = folder / "membership"
    write(path / "axis.json", dict(batchId=section["batchId"], assemblies=[candidate]))
    write(path / "slice.json", dict(section, candidateSha256=digest(path / "axis.json")))
    identify_material(SimpleNamespace(geometry=folder/"geo.json", directions=dirs, candidates=path/"axis.json",
                                      section=path/"slice.json", output=path))
    return read(path / (section["assembly"] + ".json"))


def evaluate(folder, section, candidate, dirs):
    body = membership_trial(folder, section, candidate, dirs)
    members = primary_members(body)
    span = sum(s["endMm"] - s["startMm"] for s in body["bodySegments"])
    if members and "curvedPathId" in section["primary"]:
        span = next(g["components"][0]["prioritySupportMm"] for g in candidate["groups"]
                    if g["groupId"] == section["primary"]["group"])
    trace = [dict(system=body["system"], method="membership", length=round(span, 2),
                  members=sorted(members))]
    return (body if members else None), trace


def run(root, destination, stride, offset, only, analysis=None):
    analysis = analysis or root
    geo_path = root/"geometry/实例几何证据.json"
    dir_path = analysis/"directions/方向候选与实际跨度.json"
    geo, directions = read(geo_path), read(dir_path)
    axes_file = analysis/"candidates.json"
    cached_axes = root/"candidates.json"
    axes_digest = digest(cached_axes)
    current_axes_digest = digest(axes_file)
    axes = read(axes_file)
    relation_path = analysis/"interfaces/relations.json"
    if (axes.get("geometrySha256") != digest(geo_path) or axes.get("relationsSha256") != digest(relation_path)
            or axes.get("groupsSha256") != digest(analysis/"groups/构件方向分组.json")):
        raise ValueError("主轴依据已更新，请用同批跨件关系重跑主轴")
    graph = read(relation_path)
    lands = None
    grouped = read(analysis/"groups/构件方向分组.json")
    manifest = read(root/"batch/manifest.json")
    digests = {f["path"]:f["sha256"] for f in manifest["files"]}
    assert axes["batchId"] == grouped["batchId"] == directions["batchId"] == geo["batchId"] == manifest["batchId"]
    assert directions["sourceSha256"] == digest(geo_path) and grouped["directionReportSha256"] == digest(dir_path)
    group_data = {r["assembly"]:r["groups"] for r in grouped["assemblies"]}
    by_name = {a["assembly"]:a for a in axes["assemblies"]}
    previous = by_name if analysis==root else {a["assembly"]:a for a in read(cached_axes)["assemblies"]}
    names = read(root/"names.json")
    records = {names[str(r["identity"]["id"])]: r for r in unpack(read(root/"batch/assemblies.json"))}
    for index, (name, record) in enumerate(sorted(records.items())):
        if index % stride != offset or only and name not in only:
            continue
        parts = {p["id"]:p for p in geo["parts"] if p["assembly"] == name}
        dir_rows = [r for r in directions["parts"] if r["assembly"] == name]
        folder = destination/"work"/str(offset)
        write(folder/"geo.json",dict(geo,parts=list(parts.values())))
        write(folder/"dir.json",dict(directions,sourceSha256=digest(folder/"geo.json"),parts=dir_rows))
        audit = []
        ledger = None
        reason = ""
        ids = {str(p["id"]) for p in [record["mainPart"], *record["secondaries"]]}
        issues = relation_issues(graph, ids)
        shell_issues = {pid:p["sectionShell"]["reason"] for pid,p in parts.items()
                        if p.get("sectionShell", {}).get("state") == "UNRESOLVED"}
        if record["subAssemblies"]:
            reason = "嵌套装配需单独解释主材边界"
        elif any(row["assembly"] == name for row in geo.get("unavailableParts", [])):
            reason = "目标实例缺少可测实体：" + "、".join(
                f"{row['part']} [{row['id']}] {row['reason']}"
                for row in geo["unavailableParts"] if row["assembly"] == name)
        elif name not in by_name:
            reason = "；".join(i["reason"] for i in grouped.get("groupIssues", []) if i["assembly"] == name) or "方向资料不完整或缺少实材方向候选：" + name
        else:
            spatial = by_name[name]
            shell = None
            order = [spatial["trialGroupOrder"][0], *[g["groupId"] for g in group_data[name][:2]]]
            for group_id in dict.fromkeys(order):
                group = next(g for g in spatial["groups"] if g["groupId"]==group_id)
                candidate = dict(spatial, relationIssues=issues, nextSectionDirection=group["direction"],
                                 trialGroupOrder=[group_id, *[k for k in spatial["trialGroupOrder"] if k!=group_id]])
                cached = root/"sections"/(name+".json")
                section = None
                has_profile_path = "curvedPathId" in group or any(m["source"] == "型材路径直段" for m in group["members"].values())
                if cached.exists() and not shell_issues and not has_profile_path and group_id == order[0] and previous.get(name)==spatial:
                    cached_section = read(cached)
                    if (cached_section["batchId"] == geo["batchId"] and cached_section["candidateSha256"] == axes_digest
                            and set(cached_section["positions"]) == parts.keys()):
                        section = cached_section
                if section is None:
                    if shell is None:
                        members = [str(p["id"]) for p in [record["mainPart"], *record["secondaries"]]]
                        shell = assembly_shell(members, parts, manifest, digests)
                    section = dict(assembly=name,batchId=geo["batchId"],**sections(shell,candidate,parts))
                if "endLandCandidates" not in candidate:
                    if lands is None:
                        lands = end_lands_by_part(graph["relations"])
                    candidate["endLandCandidates"] = [land for pid in sorted(parts) for land in lands[pid]
                                                      if land["parts"][1] in parts]
                result, evidence = evaluate(folder, section, candidate, folder/"dir.json")
                audit.append(dict(group=group_id, direction=group["direction"], trials=evidence))
                if result:
                    axis_support = next(g["components"][0]["prioritySupportMm"] for g in spatial["groups"] if g["groupId"]==order[0])
                    if group_id != order[0] and group["components"][0]["prioritySupportMm"] < axis_support:
                        reason = "其他方向出现截面，尚需区分主体与局部附件"
                        continue
                    ledger = result
                    ledger["axisGroup"] = group_id
                    for entry in evidence:
                        if entry["system"] != ledger["system"] or not entry["members"]:
                            continue
                        trial_dir = folder/entry["method"]
                        if digest(trial_dir/"slice.json") == ledger["sectionsSha256"]:
                            target = destination/"evidence"/name
                            target.mkdir(parents=True, exist_ok=True)
                            for filename in ("slice.json", "axis.json"):
                                (target/(filename+".gz")).write_bytes(gzip.compress((trial_dir/filename).read_bytes(), compresslevel=1, mtime=0))
                            break
                    else:
                        raise ValueError("Cannot trace accepted section " + name)
                    break
            if ledger is None and not reason:
                reason = "候选方向已切片，沿轴连续占位及直接接续证据不足，主体成员待核"
        if ledger is None:
            ledger = dict(assembly=name,batchId=geo["batchId"],system="主体待核",bodyForm=unresolved_body_form(reason),frames=[],parts=[
                dict(partId=pid,position=p["part"],profile=p["native"]["profile"],state="REVIEW",role=None,hits=[],reason=reason)
                for pid,p in parts.items()])
            if shell_issues:
                ledger["shellIssues"] = shell_issues
                for row in ledger["parts"]:
                    if row["partId"] in shell_issues:
                        row["reason"] = shell_issues[row["partId"]]
            attach_relation_issues(ledger, issues)
        path_issues = by_name.get(name, {}).get("pathIssues", [])
        if path_issues:
            ledger["pathIssues"] = path_issues
            by_part = defaultdict(list)
            for issue in path_issues:
                by_part[issue["partId"]].append(f"第{issue['segmentIndex']}段 {issue['reason']}")
            for row in ledger["parts"]:
                if row["partId"] in by_part and row["state"] == "REVIEW":
                    row["reason"] = "；".join([*by_part[row["partId"]], row.get("reason", "")]).rstrip("；")
        ledger["candidateSha256"] = current_axes_digest
        write(destination/"ledgers"/(name+".json"),ledger)
        write(destination/"audit"/(name+".json"),dict(reason=reason,axes=audit,relationIssues=issues))
        print(name,ledger["system"],len(primary_members(ledger)),flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("root",type=Path)
    parser.add_argument("destination",type=Path)
    parser.add_argument("--stride",type=int,default=1)
    parser.add_argument("--offset",type=int,default=0)
    parser.add_argument("--only",nargs="*")
    parser.add_argument("--analysis",type=Path)
    args = parser.parse_args()
    run(args.root,args.destination,args.stride,args.offset,args.only,args.analysis)


if __name__ == "__main__":
    main()
