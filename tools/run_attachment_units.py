"""Trace T3 attachment groups from accepted body instances and finite section evidence."""
import argparse
from collections import defaultdict
from hashlib import sha256
from itertools import combinations
import json
from pathlib import Path

import numpy as np

from zijinhua_tekla.classifiers.attachment_regions import (
    attachment_clusters, face_cache, finite_contacts, group_branches, positions, profile_branch, spatial_state,
)


def read(path):
    return json.loads(path.read_bytes())


def relation_index(connections):
    relations=defaultdict(list)
    for w in connections["welds"]:
        pair=tuple(sorted(str(w[k]["value"]["id"]) for k in ("mainObject","secondaryObject")))
        relations[pair].append(dict(kind="模型焊缝",id=w["identity"]["id"]))
    for b in connections["boltGroups"]:
        if b["properties"]["Bolt"]["value"] is not True:
            continue
        objects=[b[k]["value"] for k in ("partToBoltTo","partToBeBolted")]+b["otherParts"]["value"]
        for pair in combinations(sorted({str(obj["id"]) for obj in objects}),2):
            relations[pair].append(dict(kind="模型螺栓",id=b["identity"]["id"],points=b["positions"]["value"]))
    return relations


def evidence(parts,body,relations):
    caches={pid:face_cache(p) for pid,p in parts.items()}
    bounds={p:(np.min([f[3] for f in fs],axis=0),np.max([f[4] for f in fs],axis=0)) for p,fs in caches.items()}
    contacts={}
    for p,q in combinations(sorted(parts),2):
        if p in body and q in body:
            continue
        lp,hp=bounds[p]
        lq,hq=bounds[q]
        if np.any(lp>hq+.1) or np.any(lq>hp+.1):
            continue
        hits=finite_contacts(caches[p],caches[q])
        if hits:
            contacts[p,q]=hits
    roots=defaultdict(list)
    external=defaultdict(list)
    for p,q in sorted(set(contacts)|set(relations)):
        for a,b in ((p,q),(q,p)):
            if a not in parts or a in body:
                continue
            if b in body:
                roots[a].append(dict(host=b,relations=relations.get((p,q),[]),contacts=contacts.get((p,q),[])))
            elif b not in parts:
                external[a].append(dict(other=b,relations=relations[p,q]))
    return contacts,roots,external


def describe_component(component, rows):
    members = component["members"]
    states = {rows[p]["spatialState"] for p in members}
    if states == {"主体包络内"}:
        return "包络内附件"
    if states == {"无完整主体同站"}:
        return "相对位置待核"
    if len(members) > 1 and all(rows[p]["family"] in ("直板", "轮廓板") for p in members):
        return "外侧或跨界板组，功能待核"
    return "外侧或跨界附件，功能待核"


def source_labels(batch, manifest, ids):
    """Read model-authored descriptions after predicting groups, for independent comparison."""
    hashes = {f["path"]: f["sha256"] for f in manifest["files"]}
    labels = {}
    for pid in ids:
        key = f"parts/{pid}.json"
        if key not in hashes:
            continue
        raw = (batch/key).read_bytes()
        if sha256(raw).hexdigest() != hashes[key]:
            raise ValueError(f"Source label file mismatch: {key}")
        value = json.loads(raw)["evidence"]["value"]
        labels[pid] = dict(name=value["name"]["value"], position=value["reports"]["PART_POS"]["value"],
                           assemblyId=value["assembly"]["value"]["id"])
    return labels


def unit_report(out, directory):
    rows = out["parts"]
    def labels(ids):
        return "、".join(rows[i]["part"] + "/" + i for i in ids) or "—"
    lines = [f"# {out['assembly']} 附属单元试跑", "",
             f"主体 {len(out['bodyIds'])} 件，附件 {len(rows)} 件。下表按实例计件，共用板在逐件表中只占一行。", "",
             "## 外伸型材分支", "",
             "|型材实例|成品轴向跨度 mm|根部依据|本支成员（含型材）|共用板|有外部连接的成员|仅贴合邻件|",
             "|---|---:|---|---|---|---|---|"]
    for core, b in out["profileBranches"].items():
        root = b["rootState"]
        if b["endWitnesses"]:
            w = b["endWitnesses"][0]
            low, high = w["signedOffsetsMm"]
            root += f"，对 {w['host']} 的端面法向偏移 {low:.3f} 至 {high:.3f} mm"
        lines.append(f"|{labels([core])}|{b['projectedLengthMm']:.1f}|{root}|{labels(b['members'])}|"
                     f"{labels(b['shared'])}|{labels(b['interfaceMembers'])}|{labels(b['contactNeighbors'])}|")
    lines += ["", "## 外侧或跨界多板连接组", "",
              "|组内实例|模型焊缝或螺栓连接的主材 ID|有成品贴面的主材 ID|有外部连接的成员|",
              "|---|---|---|---|"]
    for c in out["modelComponents"]:
        if c["description"].startswith("外侧或跨界板组"):
            roots = [r for p in c["members"] for r in rows[p]["roots"]]
            fields = ["、".join(sorted({r["host"] for r in roots if r[key]})) or "—" for key in ("relations","contacts")]
            lines.append(f"|{labels(c['members'])}|{fields[0]}|{fields[1]}|{labels(c['interfaceMembers'])}|")
    lines += ["", "## 接口对照", "",
              "以下名称来自 Tekla 的实例属性，用于核对用途。分组计算只使用几何与实例连接。", "",
              "|本构件零件（模型名称）|对侧实例（模型名称）|对侧构件 ID|关系|", "|---|---|---|---|"]
    for p, row in rows.items():
        for edge in row["externalRelations"]:
            other = edge["other"]
            label = out["sourceLabels"].get(other, {})
            origin = out["sourceLabels"].get(p, {})
            kinds = "、".join(sorted({r["kind"] for r in edge["relations"]}))
            lines.append(f"|{labels([p])}（{origin.get('name') or '未提供'}）|"
                         f"{label.get('position') or '未知编号'}/{other}（{label.get('name') or '未提供'}）|"
                         f"{label.get('assemblyId') or '未知'}|{kinds}|")
    lines += ["", "## 逐件清单", "",
              "模型连接组仅沿附件间显式焊缝或实际螺栓分组。几何邻件、主体根部和外部实例分别保留。包络位置来自有完整主体截面的采样站。", "",
              "|编号 / 实例|同站位置|模型连接组（首件 ID）|候选归属|直接关联主材 ID|外部关联实例 ID|贴合附件 ID|",
              "|---|---|---|---|---|---|---|"]
    for pid, r in rows.items():
        fields = [labels([pid]), r["spatialState"], r["componentId"].split("/")[-1],
                  "、".join(r["branchIds"]) or r["componentDescription"],
                  "、".join(x["host"] for x in r["roots"]) or "—",
                  "、".join(x["other"] for x in r["externalRelations"]) or "—",
                  "、".join(r["contactNeighbors"]) or "—"]
        lines.append("|" + "|".join(fields) + "|")
    (directory/f"{out['assembly']}.md").write_text("\n".join(lines)+"\n", encoding="utf8")


def run(args):
    geom=read(args.geometry)
    confile=args.batch/"connections.json"
    manifest=read(args.batch/"manifest.json")
    if geom["batchId"]!=manifest["batchId"] or sha256(confile.read_bytes()).hexdigest()!=next(
            f["sha256"] for f in manifest["files"] if f["path"]=="connections.json"):
        raise ValueError("Frozen source mismatch")
    relations=relation_index(read(confile))
    args.output.mkdir(parents=True,exist_ok=True)
    for name in sorted({p["assembly"] for p in geom["parts"]}):
        source=args.ledgers/f"{name}.json"
        ledger=read(source)
        section_file=args.sections/f"{name}.json"
        sections=read(section_file)
        if ledger["batchId"]!=geom["batchId"] or sha256(section_file.read_bytes()).hexdigest()!=ledger["sectionsSha256"]:
            raise ValueError("Section ledger mismatch")
        parts={p["id"]:p for p in geom["parts"] if p["assembly"]==name}
        records={r["partId"]:r for r in ledger["parts"]}
        if set(parts)!=set(records) or any(r["state"] not in ("MAIN","OUTSIDE_BODY") for r in records.values()):
            raise ValueError("Incomplete accepted main-material inventory")
        body={pid for pid,r in records.items() if r["state"]=="MAIN"}
        other=set(parts)-body
        for scan in [sections["primary"],*sections["local"]]:
            scan["framesByStation"]={f["stationMm"]:f for f in scan["frames"]}
        sampled=positions(ledger,sections)
        contacts,roots,external=evidence(parts,body,relations)
        # Model joints establish a provisional component. Keep face proximity
        # separate so an incidental touch cannot join otherwise separate units.
        clusters=attachment_clusters(other,relations.keys())
        rows={}
        for pid in sorted(other):
            rows[pid]=dict(part=parts[pid]["part"],family=parts[pid]["family"],profile=parts[pid]["native"]["profile"],
                           spatialState=spatial_state(sampled[pid]),samples=sampled[pid],roots=roots[pid],
                           externalRelations=external[pid])
        units=[]
        for c in clusters:
            units.append(dict(id=f"{name}/{c[0]}",members=c,rootIds=sorted({root["host"] for p in c for root in roots[p]}),
                              internalRelations=[dict(parts=pair,relations=rel) for pair,rel in relations.items()
                                                 if pair[0] in c and pair[1] in c]))
        hosts = {p: face_cache(parts[p]) for p in body}
        primary = sections["primary"]
        branches = {}
        for pid, row in rows.items():
            branch = profile_branch(parts[pid], np.asarray(primary["origin"]), np.asarray(primary["direction"]),
                                    hosts, row["roots"], row["spatialState"])
            if branch:
                branches[pid] = branch
            row.update(branchIds=[], contactNeighbors=[])
        local = {pair:h for pair,h in contacts.items() if all(p in other for p in pair)}
        for p,q in local:
            rows[p]["contactNeighbors"].append(q)
            rows[q]["contactNeighbors"].append(p)
        shared = group_branches(branches, parts, local, relations)
        for core, b in branches.items():
            b["interfaceMembers"] = [p for p in b["members"] if external[p]]
            for p in b["members"]:
                rows[p]["branchIds"].append("外伸分支 " + core)
            for p in b["shared"]:
                rows[p]["branchIds"].append("共板关联 " + core)
        for unit in units:
            unit["description"] = describe_component(unit, rows)
            unit["interfaceMembers"] = [p for p in unit["members"] if external[p]]
            for p in unit["members"]:
                rows[p].update(componentId=unit["id"], componentDescription=unit["description"])
        out=dict(assembly=name,batchId=geom["batchId"],ledgerSha256=sha256(source.read_bytes()).hexdigest(),
                 bodyAxis=primary["direction"],bodyIds=sorted(body),parts=rows,modelComponents=units,profileBranches=branches,sharedPlates=shared,
                 betweenAttachments=[dict(parts=pair,contacts=h) for pair,h in local.items()])
        out["sourceLabels"] = source_labels(args.batch, manifest, other | {
            e["other"] for row in rows.values() for e in row["externalRelations"]})
        (args.output/f"{name}.json").write_text(json.dumps(out,ensure_ascii=False,allow_nan=False),encoding="utf8")
        unit_report(out,args.output)
        print(name,len(rows),len(units),len(branches),len(shared),flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("batch","geometry","sections","ledgers","output"):
        parser.add_argument(name,type=Path)
    run(parser.parse_args())
