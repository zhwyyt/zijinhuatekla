"""Generate an instance ledger and site packing list from the frozen recognition stages."""
from collections import Counter, defaultdict
from fnmatch import fnmatchcase
from hashlib import sha256
import json
from pathlib import Path

import numpy as np

from ..classifiers.plate_joint_roles import (
    backing_seam, diaphragm_joint_backing, internal_splice, lifting_match, local_contacts, plate_data, solid_points, terminal_plate,
    transverse_h_rib, open_root_backing, welded_edge_backing,
)
from ..classifiers.section_plate_roles import compound_ribs, section_findings, sustained
from ..classifiers.splice_plates import bolt_stack, splice_joints
from ..classifiers.profile_corbel_roles import recognize_assembly_corbels


def read(path):
    return json.loads(path.read_bytes())


def supplement_joint_geometry(path, manifest, geometry):
    probe = read(path)
    if (probe.get("schema") != "curvedGeometryProbe.v1" or not probe.get("connection")
            or probe["model"] != manifest["model"]):
        raise ValueError("接头补采与冻结模型不符")
    neighbours = {}
    anchors = set()
    seen = set()
    for p in probe["parts"]:
        i = str(p["partId"])
        if (i in seen or p.get("state") != "READ_NOT_ATOMIC" or not p.get("guid")
                or not p["guid"] == p["expectedGuid"] == p["guidAfter"]
                or p["normal"]["status"] != "READ"):
            raise ValueError(f"接头补采实例不符 {i}")
        seen.add(i)
        faces = [dict(id=f"F{j}",normal=f["normal"],loops=[dict(vertices=l) for l in f["loops"]])
                 for j,f in enumerate(p["normal"]["faces"])]
        part = dict(id=i, finalFaces=faces)
        if i in geometry:
            frozen = geometry[i]
            # Compare the actual global vertices, independent of face enumeration order.
            vertices = lambda row: np.unique(solid_points(row).round(4),axis=0)
            if p["guid"].lower()!=frozen["guid"].lower() or not np.array_equal(vertices(part),vertices(frozen)):
                raise ValueError(f"接头参照实体与冻结快照不一致 {i}")
            anchors.add(i)
        else:
            neighbours[i] = part
    if not anchors:
        raise ValueError("接头补采缺少冻结目标参照")
    geometry.update(neighbours)


def r1_splices(batch, manifest, connections, geometry, axes, main_ids):
    stacks = {}
    neighbours = set()
    for b in connections["boltGroups"]:
        stack = bolt_stack(b)
        if stack:
            stacks[b["identity"]["id"]] = stack
            neighbours.update(stack[0])
    plates = {i:solid_points(geometry[i]) for i in neighbours & geometry.keys()
              if geometry[i]["family"] in ("直板", "轮廓板")}
    hashes = {f["path"]:f["sha256"] for f in manifest["files"]}
    bounds = {}
    for ref in manifest["parts"]:
        pid = str(ref["id"])
        if ref["scopeRole"] != "CONTEXT":
            continue
        data = (batch/ref["path"]).read_bytes()
        if sha256(data).hexdigest() != hashes[ref["path"]]:
            raise ValueError(f"外部实例快照不符 {pid}")
        p = json.loads(data)["evidence"]["value"]
        solid = p["finalSolid"].get("value") or {}
        box = solid.get("bounds",{}).get("value")
        if box:
            bounds[pid] = (np.array(box["min"]),np.array(box["max"]))
        if pid not in neighbours:
            continue
        if (p["profile"].get("value") or "").startswith("PL") and solid.get("faces",{}).get("value"):
            plates[pid] = np.concatenate([l["vertices"]["value"] for f in solid["faces"]["value"]
                                          for l in f["loops"]["value"]])
        for b in p["boltGroups"].get("value") or []:
            if b["id"] not in stacks:
                stack = bolt_stack(b)
                if stack:
                    stacks[b["id"]] = stack
    return splice_joints(stacks, plates, axes, main_ids), bounds


def _joint_candidates(pid, plate, part, row, body, body_points, sections, findings, system,
                      geometry, welds, template, bounds, local_links, adjacent, standalone=False):
    axis = np.asarray(sections["primary"]["direction"])
    contacts = local_contacts(pid,row)
    roots = sorted({h for h,_,_,_ in contacts})
    external = [e["other"] for e in row["externalRelations"] if e["relations"]]
    near = set(roots)
    # Explicit welds at remote positions cannot alone establish a host.
    lo, hi = bounds[pid]
    for r in row["roots"]:
        a,b = bounds[r["host"]]
        if r["relations"] and np.all(lo <= b+.1) and np.all(hi >= a-.1):
            near.add(r["host"])
    matches = {}
    end = terminal_plate(plate,body_points,contacts,system,axis)
    if end:
        matches["端板"] = dict(hosts=end)
    all_contacts = contacts + adjacent
    backing = findings.get("diaphragmBacking") or backing_seam(plate, all_contacts, geometry, welds)
    if not backing:
        backing = welded_edge_backing(pid, plate, all_contacts, geometry, welds)
    if not backing:
        backing = open_root_backing(pid, plate, all_contacts, geometry, bounds, welds)
    if backing:
        matches["焊接垫板"] = backing
    if not external and not local_links and not part["boltGroups"]:
        lug = lifting_match(plate,row,contacts,template,(box for i,box in bounds.items() if i!=pid))
        if lug:
            matches["吊耳"] = lug
    if external and (near or standalone):
        matches["连接板"] = dict(hosts=sorted(near), counterparts=external)
    elif not backing:
        joints = dict(local_links)
        joints.update({r["host"]:r["relations"] for r in row["roots"] if r["relations"]})
        splice = internal_splice(plate, all_contacts, geometry, joints)
        if splice:
            matches["连接板"] = splice
    if findings.get("横向内隔板"):
        matches["横向内隔板"] = findings["横向内隔板"][0]
    div = sustained(findings.get("纵向分腔板",[]))
    rib = sustained(findings.get("纵向加劲",[]))
    if div:
        matches["纵向分腔板"] = dict(frames=div)
    if rib and not div:
        matches["加劲板"] = dict(orientation="纵向", frames=rib)
    if "compoundRib" in findings and not div:
        matches["加劲板"] = findings["compoundRib"]
    if "teeRib" in findings and not div:
        matches["加劲板"] = findings["teeRib"]
    if system == "H":
        support = transverse_h_rib(part, plate, axis, row["roots"], contacts, body, geometry)
        if support:
            matches["加劲板"] = support
    if "端板" in matches and "连接板" in matches:
        matches["端板"]["对外连接"] = matches.pop("连接板")
    if "连接板" in matches and "加劲板" in matches:
        matches["连接板"]["局部加劲"] = matches.pop("加劲板")
    if len(matches)==1:
        role,evidence = next(iter(matches.items()))
        return role,evidence
    if matches:
        return "待核",dict(competing=matches,reason="多种有据作用，主次待核")
    if near and part["boltGroups"]:
        return "待核",dict(candidate="连接板",hosts=sorted(near),reason="缺少可追溯的对侧接口")
    if any(abs(np.dot(plate["faces"][fid]["normal"],plate["normal"])) > .9999 for _,fid,_,_ in contacts):
        return "待核",dict(hosts=roots,reason="板面贴于宿主，接缝背衬或其他搭接作用缺少定位证据")
    return "待核",dict(hosts=sorted(near),reason="已有位置或局部关系不足以区分用途")


def export_part_roles(batch, geometry_file, sections_dir, ledgers_dir, attachments_dir,
                      host_types, lifting_template, out, joint_context=None):
    manifest = read(batch/"manifest.json")
    raw = (batch/"connections.json").read_bytes()
    digest = next(f["sha256"] for f in manifest["files"] if f["path"]=="connections.json")
    if sha256(raw).hexdigest()!=digest:
        raise ValueError("连接快照不符")
    connections = json.loads(raw)
    geom = read(geometry_file)
    geometry = {p["id"]:p for p in geom["parts"]}
    target = {str(p["id"]) for p in manifest["parts"] if p["scopeRole"]=="TARGET"}
    if geom["batchId"]!=manifest["batchId"] or set(geometry)!=target or len(geometry)!=len(geom["parts"]):
        raise ValueError("目标实例与几何快照不符")
    hashes = {f["path"]:f["sha256"] for f in manifest["files"]}
    if any(p["sourceSha256"] != hashes.get(f"parts/{i}.json") for i,p in geometry.items()):
        raise ValueError("逐件几何的源摘要与批次不一致")
    configs = read(host_types)
    template = read(lifting_template) if lifting_template else None
    sources, axes, bodies = {}, {}, set()
    for name in sorted({p["assembly"] for p in geometry.values()}):
        path = f"{name}.json"
        ledger_raw = (ledgers_dir/path).read_bytes()
        section_raw = (sections_dir/path).read_bytes()
        ledger, scans = json.loads(ledger_raw),json.loads(section_raw)
        att = read(attachments_dir/path)
        ids = {i for i,p in geometry.items() if p["assembly"]==name}
        if (ledger["sectionsSha256"]!=sha256(section_raw).hexdigest()
                or att["ledgerSha256"]!=sha256(ledger_raw).hexdigest()
                or any(obj["batchId"]!=geom["batchId"] or obj["assembly"]!=name for obj in (att,ledger))
                or set(att["bodyIds"]) | set(att["parts"]) != ids):
            raise ValueError(f"{name} 阶段输入不一致")
        bodies.update(att["bodyIds"])
        axes.update({i:np.array(scans["primary"]["direction"]) for i in ids})
        sources[name] = ledger, scans, att
    joints,context_bounds = r1_splices(batch,manifest,connections,geometry,axes,bodies)
    if joint_context:
        supplement_joint_geometry(joint_context, manifest, geometry)
    assignments = defaultdict(list)
    for joint in joints:
        for field, role in (("ears","对接耳板"),("covers","对接夹板")):
            for i in joint[field]:
                if i in target:
                    assignments[i].append((role,joint))
    welds = defaultdict(list)
    for w in connections["welds"]:
        pair = frozenset(str(w[k]["value"]["id"]) for k in ("mainObject","secondaryObject"))
        welds[pair].append(w["identity"]["id"])
    bounds = context_bounds.copy()
    for i,p in geometry.items():
        pts = solid_points(p)
        bounds[i] = pts.min(0),pts.max(0)
    rows = []
    units, branch_review = [], []
    for name,(ledger,scans,att) in sources.items():
        parts = {i:geometry[i] for i in [*att["bodyIds"],*att["parts"]]}
        body = {v["partId"]:v["role"] for v in ledger["parts"] if v["state"]=="MAIN"}
        body_points = {i:solid_points(parts[i]) for i in body}
        plates = {i:plate_data(parts[i]) for i in att["parts"] if parts[i]["family"] in ("轮廓板","直板")}
        weld_hosts = {i:{r["host"] for r in row["roots"] if any(w["kind"]=="模型焊缝" for w in r["relations"])}
                      for i,row in att["parts"].items()}
        contact_hosts = {i:{r["host"] for r in row["roots"] if r["contacts"]} for i,row in att["parts"].items()}
        facts = section_findings(ledger,scans,plates,weld_hosts,contact_hosts)
        diaphragms = {p:f['横向内隔板'][0] for p,f in facts.items() if f.get('横向内隔板')}
        for entry in ledger["parts"]:
            if entry.get("nestedEvidence"):
                facts[entry["partId"]].pop("纵向加劲",None)
        for pid,proof in compound_ribs(facts,plates,att,np.array(scans["primary"]["direction"])).items():
            facts[pid]["compoundRib"] = proof
        kinds = {v for pat,v in configs.items() if fnmatchcase(name,pat)}
        host_type = kinds.pop() if len(kinds)==1 else None
        corbels = recognize_assembly_corbels(att,parts,host_type,scans["primary"]["direction"],assignments)
        units.extend(corbels["units"])
        branch_review.extend(dict(assembly=name,**r) for r in corbels["review"])
        corbel_members = corbels["materialInstances"]
        links = defaultdict(dict)
        for c in att["modelComponents"]:
            for edge in c["internalRelations"]:
                a,b = edge["parts"]
                links[a][b] = links[b][a] = edge["relations"]
        adjacent = defaultdict(list)
        for edge in att["betweenAttachments"]:
            a,b = edge["parts"]
            for hit in edge["contacts"]:
                fa,fb = hit["faces"]
                adjacent[a].append((b,fa,fb,hit))
                adjacent[b].append((a,fb,fa,hit))
        for pid,p in sorted(parts.items()):
            if pid in body:
                role,proof = body[pid],dict(source="已验收主体清单")
            elif pid in corbel_members:
                roles = corbel_members[pid]["unitRoles"]
                role,proof = next(iter(roles.values())),dict(unitRoles=roles)
                if role=="横向加劲板":
                    role = "加劲板"
                    proof["orientation"] = "横向"
                elif role=="接口连接板":
                    role = "连接板"
                elif role=="待核附件":
                    role = "待核"
                    proof["reason"] = "已归入牛腿，单元内的具体用途待核"
            elif pid in assignments:
                values = {r for r,_ in assignments[pid]}
                role = values.pop() if len(values)==1 else "待核"
                proof = dict(joints=[j for _,j in assignments[pid]])
            elif pid in plates:
                backing = diaphragm_joint_backing(pid,plates[pid],adjacent[pid],diaphragms,plates,geometry,welds)
                if backing:
                    facts[pid]["diaphragmBacking"] = backing
                role,proof = _joint_candidates(pid,plates[pid],p,att["parts"][pid],body,body_points,
                    scans,facts[pid],ledger["system"],geometry,welds,template,bounds,links[pid],adjacent[pid],
                    pid in corbels["standaloneConnections"])
            else:
                role,proof = "待核",dict(reason="该几何形式尚无已确认的用途判据")
            rows.append(dict(assembly=name,id=pid,position=p["part"],role=role,main=pid in body,evidence=proof))
    packing = defaultdict(list)
    for r in rows:
        if r["role"]=="对接夹板":
            packing[r["position"]].append(r["id"])
    by_position = defaultdict(list)
    for row in rows:
        by_position[row["position"]].append(row)
    position_audit = []
    for position, members in sorted(by_position.items()):
        groups = defaultdict(list)
        for row in members:
            signature = (row["role"], row["main"], row["evidence"].get("orientation", ""))
            groups[signature].append(dict(id=row["id"], assembly=row["assembly"]))
        position_audit.append(dict(position=position, count=len(members), mixed=len(groups)>1,
                                   results=[dict(role=r, main=m, orientation=o, instances=ids)
                                            for (r,m,o),ids in sorted(groups.items())]))
    result = dict(batchId=geom["batchId"],corbelUnits=units,corbelReview=branch_review,parts=rows,spliceJoints=joints,positionAudit=position_audit,
                  counts=dict(Counter(r["role"] for r in rows)),
                  sitePacking=[dict(position=k,quantity=len(v),instances=v) for k,v in sorted(packing.items())])
    out.mkdir(parents=True,exist_ok=True)
    (out/"零件角色.json").write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf8")
    lines = ["# 零件角色与现场发运","","## 对接夹板现场发运","","|原编号|件数|实例 ID|","|---|---:|---|"]
    lines.extend(f"|{v['position']}|{v['quantity']}|{'、'.join(v['instances'])}|" for v in result["sitePacking"])
    lines += ["","## 逐件结果","","|构件|编号|实例 ID|主要角色|布置、辅助作用或待核原因|","|---|---|---|---|---|"]
    for r in rows:
        e = r["evidence"]
        detail = e.get("orientation") or e.get("reason") or "、".join(k for k in ("对外连接","局部加劲") if k in e)
        lines.append(f"|{r['assembly']}|{r['position']}|{r['id']}|{r['role']}|{detail}|")
    (out/"零件角色.md").write_text("\n".join(lines)+"\n",encoding="utf8")
    audit_lines = ["# 全批同编号核对", "",
                   f"{len(rows)} 个实例，{len(position_audit)} 个编号，"
                   f"{sum(p['count']>1 for p in position_audit)} 个重复编号，"
                   f"{sum(p['mixed'] for p in position_audit)} 个编号的主要角色、主材标记或方向有差异。",
                   "", "|编号|实例数|结果|逐实例判定（构件 / 实例）|","|---|---:|---|---|"]
    for p in position_audit:
        detail = []
        for group in p["results"]:
            label = " ".join(filter(None, [group["role"],group["orientation"],"主材" if group["main"] else ""]))
            detail.append(label+"："+"、".join(i["assembly"]+"/"+i["id"] for i in group["instances"]))
        state = "有差异" if p["mixed"] else ("单件" if p["count"]==1 else "一致")
        audit_lines.append(f"|{p['position']}|{p['count']}|{state}|{'；'.join(detail)}|")
    (out/"同编号核对.md").write_text("\n".join(audit_lines)+"\n",encoding="utf8")
    return result
