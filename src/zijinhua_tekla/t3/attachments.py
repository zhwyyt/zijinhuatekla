"""Trace T3 attachment groups from accepted body instances and finite section evidence."""
import argparse
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path

import numpy as np

from ..frozen_io import digest, read, write
from ..geometry_facts.bracket_support import side_relations
from ..geometry_facts.internal_plate_sections import has_box_cells, internal_plate_section_facts
from ..geometry_facts.part_relations import horizontal_edge_lands, load_relations
from ..geometry_facts.joint_lands import joint_land_facts, perimeter_wall_lands, single_host_cut_roots
from ..geometry_facts.panel_support import panel_supports
from ..geometry_facts.prepared_cut_lands import backed_cut_lands
from ..geometry_facts.material_boundary import end_position, is_plate_part, measured_vertices, plate_data
from ..geometry_facts.profile_attachments import branch_contact_facts, profile_branch_position_facts
from ..geometry_facts.sections import envelope_reach
from .judge.profile_corbel_roles import prepare_profile_evidence
from .judge.attachment_regions import (
    attachment_clusters, group_branches, positions, profile_branch, spatial_state,
)


def evidence(parts, body, geometry_edges, bolt_pairs, owners):
    contacts, roots, external = {}, defaultdict(list), defaultdict(list)
    links = {}
    edges = {tuple(e["parts"]):e for e in geometry_edges if parts.keys() & set(e["parts"])}
    for pair in bolt_pairs:
        if pair in edges or not parts.keys() & set(pair):
            continue
        a,b = (owners[i] for i in pair)
        scope = "OWNER_UNKNOWN" if None in (a,b) else "WITHIN_ASSEMBLY" if a==b else "BETWEEN_ASSEMBLIES"
        edges[pair] = dict(parts=pair,scope=scope,contacts=[])
    for (p,q),edge in edges.items():
        patches = [h for h in edge["contacts"] if h.get("contactState") in ("COPLANAR","CLEARANCE")]
        bolts = bolt_pairs.get((p,q), [])
        bearings = [h for h in edge.get("edgeSupports", []) if h["contactState"] in ("COPLANAR","CLEARANCE")]
        if not patches and not bolts and not bearings:
            continue
        touching = [h for h in patches if h["contactState"] == "COPLANAR"]
        connection_faces = [h for h in touching if h["areaMm2"] > 0
                            and len(h["regionIds"]) == 2 and all(h["regionIds"])]
        links[p,q] = [dict(kind="模型螺栓",id=b["id"],points=[w["points"][0] for w in b["witnesses"]])
                      for b in bolts]
        if patches:
            if touching:
                label = "有限面贴合" if any(h["areaMm2"] > 0 for h in touching) else "有限边接触"
            else:
                label = "有限面间隙" if any(h["areaMm2"] > 0 for h in patches) else "有限边间隙"
            links[p,q].insert(0,dict(kind=label,id=f"{p}/{q}",points=[h["point"] for h in patches]))
        if touching:
            contacts[p,q] = touching
        for i,k in ((p,q),(q,p)):
            if i not in parts or i in body:
                continue
            if k in body:
                roots[i].append(dict(host=k,relations=links[p,q],contacts=touching,interfaces=patches,edgeSupports=bearings,
                                     connectionFaces=connection_faces))
            elif k not in parts and edge["scope"]=="BETWEEN_ASSEMBLIES":
                external[i].append(dict(other=k,relations=links[p,q],contacts=touching,interfaces=patches,edgeSupports=bearings,
                                        connectionFaces=connection_faces))
    return contacts,roots,external,links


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
    for pid in sorted(ids):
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
    if out.get("inputState") == "REVIEW":
        lines = [f"# {out['assembly']} 附属单元待核", "", out["reason"], ""]
        lines.extend(f"- {pid} {reason}" for pid, reason in out["pendingParts"].items())
        (directory/f"{out['assembly']}.md").write_text("\n".join(lines)+"\n", encoding="utf8")
        return
    rows = out["parts"]
    def labels(ids):
        return "、".join(rows[i]["part"] + "/" + i for i in ids) or "—"
    lines = [f"# {out['assembly']} 附属单元试跑", "",
             f"主体 {len(out['bodyIds'])} 件，附件 {len(rows)} 件。下表按实例计件，共用板在逐件表中只占一行。", "",
             "## 外伸型材分支", "",
             "|型材实例|成品轴向跨度 mm|根部依据|本支成员（含型材）|共用板|有外部连接的成员|仅贴合邻件|",
             "|---|---:|---|---|---|---|---|"]
    if out.get("pendingParts"):
        lines[3:3] = ["", "待核实例：" + "、".join(out["pendingParts"])]
    for core, b in out["profileBranches"].items():
        root = b["rootState"]
        if b["endWitnesses"]:
            w = b["endWitnesses"][0]
            low, high = w["signedOffsetsMm"]
            root += f"，对 {w['host']} 的端面法向偏移 {low:.3f} 至 {high:.3f} mm"
        lines.append(f"|{labels([core])}|{b['projectedLengthMm']:.1f}|{root}|{labels(b['members'])}|"
                     f"{labels(b['shared'])}|{labels(b['interfaceMembers'])}|{labels(b['contactNeighbors'])}|")
    lines += ["", "## 外侧或跨界多板连接组", "",
              "|组内实例|有有限面接口的主材 ID|有成品贴面的主材 ID|有外部连接的成员|",
              "|---|---|---|---|"]
    for c in out["modelComponents"]:
        if c["description"].startswith("外侧或跨界板组"):
            roots = [r for p in c["members"] for r in rows[p]["roots"]]
            fields = ["、".join(sorted({r["host"] for r in roots if r[key]})) or "—" for key in ("relations","contacts")]
            lines.append(f"|{labels(c['members'])}|{fields[0]}|{fields[1]}|{labels(c['interfaceMembers'])}|")
    lines += ["", "## 接口对照", "",
              "以下名称来自 Tekla 的实例属性，用于核对用途。分组依据为两件成品表面或边的实际接触。", "",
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
              "附件组按成品面实际贴合分组。几何邻件、主体根部和外部实例分别保留。包络位置来自有完整主体截面的采样站。", "",
              "|编号 / 实例|同站位置|几何接触组（首件 ID）|候选归属|直接关联主材 ID|外部关联实例 ID|贴合附件 ID|",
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
    if geom["batchId"]!=manifest["batchId"] or digest(confile)!=next(
            f["sha256"] for f in manifest["files"] if f["path"]=="connections.json"):
        raise ValueError("Frozen source mismatch")
    graph=load_relations(getattr(args,"relations",None) or args.geometry.parent/"relations.json", args.geometry,args.batch)
    owners={p["id"]:p.get("assemblyId") for p in geom["parts"]+geom["contextParts"]}
    geometry = {p["id"]:p for p in geom["parts"]+geom["contextParts"] if p.get("localGeometry",{}).get("boundsGlobalMm")}
    bounds = {pid:np.asarray(p["localGeometry"]["boundsGlobalMm"]) for pid,p in geometry.items()}
    overhangs = defaultdict(list)
    for witness in graph["singleHostEdgeOverhangs"]:
        overhangs[witness["strip"]].append(witness)
    verified=defaultdict(list)
    for hit in graph["boltRelations"]:
        verified[tuple(hit["parts"])].append(hit)
    args.output.mkdir(parents=True,exist_ok=True)
    unavailable = defaultdict(dict)
    for part in geom.get("unavailableParts", []):
        unavailable[part["assembly"]][part["id"]] = part["reason"]
    for name in sorted({p["assembly"] for p in geom["parts"]} | unavailable.keys()):
        source=args.ledgers/f"{name}.json"
        ledger=read(source)
        section_file=args.sections/f"{name}.json"
        if ledger["batchId"]!=geom["batchId"] or ledger["assembly"]!=name:
            raise ValueError("主材清单批次或构件不符")
        parts={p["id"]:p for p in geom["parts"] if p["assembly"]==name}
        records={r["partId"]:r for r in ledger["parts"]}
        if set(parts)!=set(records) or any(r["state"] not in ("MAIN","OUTSIDE_BODY","REVIEW") for r in records.values()):
            raise ValueError("Incomplete accepted main-material inventory")
        source_info = dict(assembly=name, batchId=geom["batchId"], relationSchema=graph["schema"],
                           geometrySha256=graph["geometrySha256"], manifestSha256=graph["manifestSha256"],
                           ledgerSha256=digest(source), sectionsSha256=ledger.get("sectionsSha256"))
        pending = dict(unavailable[name])
        if not ledger.get("sectionsSha256"):
            reason = ledger.get("bodyForm", {}).get("reason") or "主材切片尚待核实"
            pending.update({pid: row.get("reason") or reason for pid, row in records.items()})
            out = dict(source_info, inputState="REVIEW", reason=reason, pendingParts=pending, bodyIds=[], parts={})
            write(args.output/f"{name}.json", out)
            unit_report(out, args.output)
            continue
        pending.update({pid: row.get("reason") or "主材成员待核" for pid, row in records.items() if row["state"] == "REVIEW"})
        sections=read(section_file)
        if digest(section_file)!=ledger["sectionsSha256"]:
            raise ValueError("Section ledger mismatch")
        body={pid for pid,r in records.items() if r["state"]=="MAIN"}
        other={pid for pid,r in records.items() if r["state"]=="OUTSIDE_BODY"}
        for scan in [sections["primary"],*sections["local"]]:
            scan["framesByStation"]={f["stationMm"]:f for f in scan["frames"]}
        sampled=positions(ledger,sections)
        reach=envelope_reach(ledger,sections,{pid:parts[pid] for pid in other})
        box_cells=has_box_cells(ledger,sections)
        contacts,roots,external,relations=evidence(parts,body,graph["relations"],verified,owners)
        end_roots=defaultdict(list)
        for item in graph["profileEndInterfaces"]:
            if item["profile"] in other and item["host"] in body and item["status"]=="FACING":
                end_roots[item["profile"]].append(item)
        for pid, edges in external.items():
            for edge in edges:
                pair=tuple(sorted((pid,edge["other"])))
                side=pair.index(pid)
                edge["boltWitnesses"]=[dict(id=h["id"],points=[w["points"][side] for w in h["witnesses"]])
                                       for h in verified.get(pair,[])]
        clusters=attachment_clusters(other,contacts)
        rows={}
        for pid in sorted(other):
            rows[pid]=dict(part=parts[pid]["part"],family=parts[pid]["family"],profile=parts[pid]["native"]["profile"],
                           spatialState=spatial_state(sampled[pid],reach.get(pid)),samples=sampled[pid],
                           envelopeReachMm=reach.get(pid),roots=roots[pid],
                           externalRelations=external[pid])
        neighbours = defaultdict(list)
        for (a,b), hits in contacts.items():
            if a in other and b in other:
                for h in hits:
                    fa,fb = h["faces"]
                    neighbours[a].append((b,fa,fb,h))
                    neighbours[b].append((a,fb,fa,h))
        cut_topology = {}
        measured_plates = {}
        body_vertices = {pid: measured_vertices(parts[pid]) for pid in body}
        for pid in other:
            if is_plate_part(parts[pid]):
                touching = [(r["host"], h["faces"][int(pid > r["host"])], h["faces"][int(pid < r["host"])], h)
                            for r in roots[pid] for h in r["contacts"]]
                plate = plate_data(parts[pid])
                if plate is not None:
                    measured_plates[pid] = plate
                rows[pid]["backedCutLands"] = backed_cut_lands(pid, plate, roots[pid], geometry, cut_topology)
                rows[pid]["jointLands"] = joint_land_facts(pid, plate,
                    touching + neighbours[pid], geometry, bounds)
                if box_cells:
                    rows[pid]["perimeterWallLands"] = perimeter_wall_lands(parts[pid], neighbours[pid], parts, roots)
                if ledger["system"] == "H":
                    rows[pid]["panelSupports"] = panel_supports(parts[pid], sections["primary"]["direction"], roots[pid], parts)
                rows[pid]["bodyEndPosition"] = end_position(parts[pid], body_vertices, sections["primary"]["direction"])
        for pid in other & overhangs.keys():
            lands = [w for w in overhangs[pid] if w["host"] in body]
            rows[pid]["hostOuterEdgeRuns"] = lands
            rows[pid]["singleHostCutRoots"] = single_host_cut_roots(lands, geometry)
        units=[]
        for c in clusters:
            units.append(dict(id=f"{name}/{c[0]}",members=c,rootIds=sorted({root["host"] for p in c for root in roots[p]}),
                              internalRelations=[dict(parts=pair,relations=rel) for pair,rel in relations.items()
                                                 if pair[0] in c and pair[1] in c]))
        primary = sections["primary"]
        branches, branch_measurements = {}, {}
        for pid, row in rows.items():
            branch_measurements[pid] = profile_branch_position_facts(
                parts[pid], np.asarray(primary["origin"]), np.asarray(primary["direction"]),
                row["roots"], end_roots[pid])
            if branch_measurements[pid]["state"] in ("UNAVAILABLE", "UNRESOLVED"):
                row["branchReview"] = branch_measurements[pid]["reason"]
            branch = profile_branch(pid, branch_measurements[pid], row["spatialState"], parts[pid]["family"])
            if branch:
                branches[pid] = branch
            row.update(branchIds=[], contactNeighbors=[])
        local = {pair:h for pair,h in contacts.items() if all(p in other for p in pair)}
        for p,q in local:
            rows[p]["contactNeighbors"].append(q)
            rows[q]["contactNeighbors"].append(p)
        branch_interfaces = {}
        for edge in graph["relations"]:
            pair=tuple(edge["parts"])
            if not (set(pair)<=other and set(pair)&branches.keys()):
                continue
            hits=[h for h in edge["contacts"] if h["areaMm2"]>0 and h["contactState"]=="COPLANAR"]
            if hits:
                branch_interfaces[pair]=hits
        branch_contacts = branch_contact_facts(branches, parts, branch_interfaces)
        shared = group_branches(branches, branch_contacts, verified)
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
        out=dict(source_info, inputState="PARTIAL" if pending else "READY", pendingParts=pending,
                 bodyAxis=primary["direction"],bodyIds=sorted(body),parts=rows,modelComponents=units,
                 profileBranchMeasurements=branch_measurements, branchContactMeasurements=branch_contacts,
                 profileBranches=branches,sharedPlates=shared,
                 branchInterfaces=[dict(parts=pair,contacts=h) for pair,h in branch_interfaces.items()],
                 betweenAttachments=[dict(parts=pair,contacts=h,horizontalEdgeLands=horizontal_edge_lands(pair,h,parts))
                                     for pair,h in local.items()])
        out = prepare_profile_evidence(out, geometry)
        out["bodySideRelations"] = side_relations(parts, rows, out["betweenAttachments"], out["bodyAxis"])
        if box_cells:
            contact_hosts = {pid:{r["host"] for r in row["roots"] if r["contacts"]} for pid,row in rows.items()}
            stacked = {pid:{b for b,_,_,h in neighbours[pid] if h["areaMm2"] > 0} for pid in rows}
            out["internalPlateSectionFacts"] = internal_plate_section_facts(
                ledger, sections, measured_plates, contact_hosts, stacked)
        out["sourceLabels"] = source_labels(args.batch, manifest, other | {
            e["other"] for row in rows.values() for e in row["externalRelations"]})
        write(args.output/f"{name}.json", out)
        unit_report(out,args.output)
        print(name,len(rows),len(units),len(branches),len(shared),flush=True)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("batch","geometry","sections","ledgers","output"):
        parser.add_argument(name,type=Path)
    parser.add_argument("--relations",type=Path)
    run(parser.parse_args(argv))
