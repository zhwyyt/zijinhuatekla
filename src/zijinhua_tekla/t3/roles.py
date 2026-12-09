"""Generate an instance ledger and site packing list from the frozen recognition stages."""
from collections import Counter, defaultdict
from fnmatch import fnmatchcase
from hashlib import sha256
import json
from pathlib import Path

import numpy as np

from ..frozen_io import digest, read, target_ids, write
from ..geometry_facts.part_relations import SCHEMA, load_relations
from ..geometry_facts.installed_eye import installed_eye_contours
from ..geometry_facts.splice_layout import splice_layout
from ..geometry_facts.material_boundary import verify_probe_vertices
from ..interpretation.joint_lands import backed_joint, diaphragm_joint_backing, lap_joint
from ..interpretation.terminal_plate import terminal_hosts
from .judge.plate_joint_roles import (
    lifting_lug, local_contacts, plate_data, solid_points,
    transverse_h_rib, opposite_edge_connection,
)
from .judge.section_plate_roles import compound_ribs, section_findings, sustained
from .judge.splice_plates import bolt_stack, splice_candidates, splice_joints
from .judge.profile_corbel_roles import assembly_corbel_roles
from ..interpretation.node_roles import primary_node_role


def supplement_joint_geometry(path, manifest, geometry):
    probe = read(path)
    if (probe.get("schema") != "curvedGeometryProbe.v1" or not probe.get("connection")
            or probe["model"] != manifest["model"]):
        raise ValueError("接头补采与冻结模型不符")
    anchors = set()
    seen = set()
    for p in probe["parts"]:
        i = str(p["partId"])
        if (i in seen or p.get("state") != "READ_NOT_ATOMIC" or not p.get("guid")
                or not p["guid"] == p["expectedGuid"] == p["guidAfter"]
                or p["normal"]["status"] != "READ"):
            raise ValueError(f"接头补采实例不符 {i}")
        seen.add(i)
        if i in geometry:
            frozen = geometry[i]
            if (p["guid"].lower() != frozen["guid"].lower()
                    or not verify_probe_vertices(p["normal"]["faces"], frozen)):
                raise ValueError(f"接头参照实体与冻结快照不一致 {i}")
            anchors.add(i)
        else:
            raise ValueError(f"接头补采实例 {i} 缺少同批单件事实，请将邻件纳入几何快照")
    if not anchors:
        raise ValueError("接头补采缺少冻结目标参照")


def r1_splices(context, connections, geometry, axes, main_ids, bolt_stack_facts):
    stacks = {}
    neighbours = set()
    for b in connections["boltGroups"]:
        stack = bolt_stack(bolt_stack_facts.get(str(b["identity"]["id"]), {}))
        if stack:
            stacks[b["identity"]["id"]] = stack
            neighbours.update(stack[0])
    plates = {i:solid_points(geometry[i]) for i in neighbours & geometry.keys()
              if geometry[i]["family"] in ("直板", "轮廓板")}
    for part in context:
        pid = part["id"]
        if pid not in neighbours or not part["localGeometry"]["materialVertices"]:
            continue
        plates[pid] = solid_points(part)
        for b in part["boltGroupRecords"]:
            if b["id"] not in stacks:
                stack = bolt_stack(bolt_stack_facts.get(str(b["id"]), {}))
                if stack:
                    stacks[b["id"]] = stack
    candidates = splice_candidates(stacks, plates.keys(), axes.keys(), main_ids)
    layouts = [splice_layout(c["covers"], c["ends"], plates, axes[c["axisPart"]]) for c in candidates]
    return splice_joints(candidates, layouts)


def _joint_candidates(pid, plate, part, row, body, sections, findings, system,
                      geometry, welds, template, bounds, local_links, adjacent, standalone=False, node_context=None):
    contacts = local_contacts(pid,row)
    roots = sorted({h for h,_,_,_ in contacts})
    external = [e["other"] for e in row["externalRelations"] if any(
        h.get("areaMm2",0) > 0 for h in e.get("contacts",[]))]
    near = set(roots)
    matches = {}
    position = row.get("bodyEndPosition", {})
    end = terminal_hosts(position, contacts, system)
    if end:
        matches["端板"] = dict(hosts=end, bodyEndPosition=position)
    lands = row.get("jointLands", {})
    backing = findings.get("diaphragmBacking") or backed_joint(pid, lands, welds)
    overhangs = [w for w in row.get("hostOuterEdgeRuns", []) if w["host"] in body]
    single_roots = [w for w in row.get("singleHostCutRoots", []) if w["host"] in body]
    if not backing and single_roots:
        root = single_roots[0]
        backing = dict(root, hosts=[root["host"]], singleHostCutRoots=single_roots,
                       jointSource="单侧预装，贴背并沿母材切口根部伸出",
                       weldIds=welds.get(frozenset((pid,root["host"])), []))
    if backing:
        matches["焊接垫板"] = backing
    if not external and not local_links and not part["boltGroups"]:
        lug = lifting_lug(installed_eye_contours(plate,contacts,template,(box for i,box in bounds.items() if i!=pid)))
        if lug:
            matches["吊耳"] = lug
    broad = set(part["localGeometry"]["regions"][0]["broadFaceIds"])
    # A strip lying flat on its host can also touch the neighbouring assembly at the seam.
    local_edge = any(fid not in broad and hit.get("areaMm2",0) > 0 for _,fid,_,hit in contacts)
    external_bolts = {e["other"]:[b["id"] for b in e.get("boltWitnesses",[]) if b.get("points")]
                      for e in row["externalRelations"]}
    external_bolts = {host:ids for host,ids in external_bolts.items() if ids}
    edge_joint = opposite_edge_connection(pid, part["localGeometry"]["regions"][0], row)
    if edge_joint:
        edge_joint["hosts"] = sorted(near.union(edge_joint["hosts"]))
        edge_joint["counterparts"] = sorted(set(external).union(edge_joint["counterparts"]))
        matches["连接板"] = edge_joint
    elif external_bolts and (near or standalone):
        matches["连接板"] = dict(hosts=sorted(near), counterparts=sorted(external_bolts),
                               boltGroupsByCounterpart=external_bolts)
    elif external and local_edge and "opposedEdgeFaceIds" not in part["localGeometry"]["regions"][0]:
        return "待核", dict(hosts=sorted(near), counterparts=external, reason="缺少本板段相向板边事实，需重建单件几何")
    elif external and local_edge:
        matches["连接板"] = dict(hosts=sorted(near), counterparts=external)
    elif not backing:
        joints = dict(local_links)
        joints.update({r["host"]:r["relations"] for r in row["roots"] if r["relations"]})
        splice = lap_joint(lands, joints)
        if splice:
            matches["连接板"] = splice
    prepared = row.get("backedCutLands", [])
    if prepared and not backing:
        hosts = sorted({land["host"] for land in prepared})
        matches["焊接垫板"] = dict(hosts=hosts, backedCutLands=prepared,
                                 jointSource="板背沿母材承接面与钝边托住斜切根部")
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
        support = transverse_h_rib(row.get("panelSupports", {}), body)
        if support:
            matches["加劲板"] = support
            if external_bolts:
                joint = matches.setdefault("连接板",dict(hosts=support["hosts"]))
                joint.update(counterparts=sorted(set(joint.get("counterparts",[])) | external_bolts.keys()),
                             boltGroupsByCounterpart=external_bolts)
    if node_context and len(matches) == 2:
        resolved = primary_node_role(pid, matches, row, node_context, adjacent, broad, local_links)
        if resolved:
            return resolved
    if "端板" in matches and "连接板" in matches:
        matches["端板"]["对外连接"] = matches.pop("连接板")
    if "连接板" in matches and "加劲板" in matches:
        matches["连接板"]["局部加劲"] = matches.pop("加劲板")
    if len(matches)==1:
        role,evidence = next(iter(matches.items()))
        return role,evidence
    if matches:
        return "待核",dict(competing=matches,reason="多种有据作用，主次待核")
    if overhangs:
        return "待核",dict(hosts=sorted({w["host"] for w in overhangs}), candidate="焊接垫板或贴板",
                         hostOuterEdgeRuns=overhangs, reason="单侧板面贴合并伸出母材外边，待焊位置和背衬用途尚未定位")
    if near and part["boltGroups"]:
        return "待核",dict(candidate="连接板",hosts=sorted(near),reason="缺少可追溯的对侧接口")
    if any(hit.get("areaMm2", 0) > 0 and fid in part["localGeometry"]["regions"][0]["broadFaceIds"]
           for _,fid,_,hit in contacts):
        return "待核",dict(hosts=roots,reason="板面贴于宿主，接缝背衬或其他搭接作用缺少定位证据")
    return "待核",dict(hosts=sorted(near),reason="已有位置或局部关系不足以区分用途")


def export_part_roles(batch, geometry_file, sections_dir, ledgers_dir, attachments_dir,
                      host_types, lifting_template, out, relations_file, joint_context=None):
    manifest = read(batch/"manifest.json")
    raw = (batch/"connections.json").read_bytes()
    expected = next(f["sha256"] for f in manifest["files"] if f["path"]=="connections.json")
    if sha256(raw).hexdigest()!=expected:
        raise ValueError("连接快照不符")
    connections = json.loads(raw)
    geom = read(geometry_file)
    geometry = {p["id"]:p for p in geom["parts"]}
    unavailable = {p["id"]:p for p in geom.get("unavailableParts",[])}
    target = target_ids(manifest)
    if geom["batchId"]!=manifest["batchId"] or set(geometry)|set(unavailable)!=target or len(geometry)!=len(geom["parts"]):
        raise ValueError("目标实例与几何快照不符")
    hashes = {f["path"]:f["sha256"] for f in manifest["files"]}
    if any(p["sourceSha256"] != hashes.get(f"parts/{i}.json") for i,p in (geometry|unavailable).items()):
        raise ValueError("逐件几何的源摘要与批次不一致")
    geometry_hash = digest(geometry_file)
    manifest_hash = digest(batch/"manifest.json")
    configs = read(host_types)
    template = read(lifting_template) if lifting_template else None
    sources, axes, bodies = {}, {}, set()
    pending = [dict(assembly=p["assembly"],id=i,position=p["part"],role="待核",main=None,evidence=dict(reason=p["reason"])) for i,p in unavailable.items()]
    for name in sorted({p["assembly"] for p in geometry.values()}):
        path = f"{name}.json"
        ledger_raw = (ledgers_dir/path).read_bytes()
        ledger = json.loads(ledger_raw)
        if ledger["batchId"]!=geom["batchId"] or ledger["assembly"]!=name:
            raise ValueError("主材清单批次或构件不符")
        records={p["partId"]:p for p in ledger["parts"]}
        ids = {i for i,p in geometry.items() if p["assembly"]==name}
        if set(records)!=ids:
            raise ValueError(f"{name} 主材清单实例不符")
        unresolved={i for i in ids if not ledger.get("sectionsSha256") or records[i]["state"]=="REVIEW"}
        for i in sorted(unresolved):
            entry=records[i]
            pending.append(dict(assembly=name,id=i,position=geometry[i]["part"],role=entry.get("role") or "待核",
                                main=True if entry["state"]=="MAIN" else False if entry["state"]=="OUTSIDE_BODY" else None,
                                evidence=dict(reason="主体截面或成员尚待核实",bodyReason=entry.get("reason"))))
        if not ledger.get("sectionsSha256"):
            continue
        section_raw = (sections_dir/path).read_bytes()
        scans = json.loads(section_raw)
        att = read(attachments_dir/path)
        if (att.get("relationSchema")!=SCHEMA
                or att.get("geometrySha256")!=geometry_hash
                or att.get("manifestSha256")!=manifest_hash):
            raise ValueError("附件关系来自旧批次或缺少几何依据，请重新生成跨件关系及附件清单")
        if (ledger["sectionsSha256"]!=sha256(section_raw).hexdigest()
                or att["ledgerSha256"]!=sha256(ledger_raw).hexdigest()
                or any(obj["batchId"]!=geom["batchId"] or obj["assembly"]!=name for obj in (att,ledger))
                or set(att["bodyIds"]) | set(att["parts"]) != ids-unresolved):
            raise ValueError(f"{name} 阶段输入不一致")
        bodies.update(att["bodyIds"])
        axes.update({i:np.array(scans["primary"]["direction"]) for i in ids})
        sources[name] = ledger, scans, att
    context = geom["contextParts"]
    for p in [*geom["parts"], *context]:
        if "materialVertices" not in p.get("localGeometry", {}) or "boundsGlobalMm" not in p["localGeometry"]:
            raise ValueError(f"{p['id']} 缺少单件材料范围，需重建单件几何")
    relation_facts = load_relations(relations_file, geometry_file, batch)
    joints = r1_splices(context,connections,geometry,axes,bodies,relation_facts["boltStackFacts"])
    geometry.update({p["id"]:p for p in context if p["localGeometry"]["materialVertices"]})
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
        pair = frozenset(str((w[k].get("value") or {}).get("id")) for k in ("mainObject","secondaryObject"))
        welds[pair].append(w["identity"]["id"])
    bounds = {pid: np.asarray(p["localGeometry"]["boundsGlobalMm"]) for pid,p in geometry.items()}
    rows = pending
    units, branch_review = [], []
    for name,(ledger,scans,att) in sources.items():
        parts = {i:geometry[i] for i in [*att["bodyIds"],*att["parts"]]}
        body = {v["partId"]:v["role"] for v in ledger["parts"] if v["state"]=="MAIN"}
        for pid, row in att["parts"].items():
            if parts[pid]["family"] in ("直板", "轮廓板") and (
                    "jointLands" not in row or "backedCutLands" not in row or "bodyEndPosition" not in row
                     or (ledger["system"] == "BOX" and "perimeterWallLands" not in row) or (ledger["system"] == "H" and "panelSupports" not in row)):
                raise ValueError(f"{pid} 缺少板缝、切口钝边背衬、隔板周边、主体端面位置或板段支承事实，需重建附件关系")
        plates = {i:p for i in att["parts"] if parts[i]["family"] in ("轮廓板","直板")
                  if (p := plate_data(parts[i])) is not None}
        weld_hosts = {i:{r["host"] for r in row["roots"] if frozenset((i,r["host"])) in welds}
                      for i,row in att["parts"].items()}
        nested = {item["partId"] for item in ledger["parts"] if item.get("nestedEvidence")}
        facts = section_findings(att.get("internalPlateSectionFacts"), plates if ledger["system"] == "BOX" else (),
                                 nested, weld_hosts)
        diaphragms = {p: dict(f['横向内隔板'][0], broadFaceIds=parts[p]["localGeometry"]["regions"][0]["broadFaceIds"])
                      for p,f in facts.items() if f.get('横向内隔板')}
        for entry in ledger["parts"]:
            if entry.get("nestedEvidence"):
                facts[entry["partId"]].pop("纵向加劲",None)
        for pid,proof in compound_ribs(facts,plates,att,np.array(scans["primary"]["direction"])).items():
            facts[pid]["compoundRib"] = proof
        kinds = {v for pat,v in configs.items() if fnmatchcase(name,pat)}
        host_type = kinds.pop() if len(kinds)==1 else None
        corbels = assembly_corbel_roles(att,parts,host_type,scans["primary"]["direction"],assignments)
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
        bridges=defaultdict(list)
        for entry in ledger["parts"]:
            if entry["state"]=="MAIN":
                for segment in entry.get("profileEvidence",[]):
                    bridge=segment.get("intermediateLand")
                    if bridge and bridge["partId"] in plates:
                        bridges[bridge["partId"]].append(dict(profile=entry["partId"],**bridge))
        perimeter = {}
        for pid in plates:
            backing = diaphragm_joint_backing(pid, att["parts"][pid].get("perimeterWallLands", []), diaphragms, welds)
            if backing:
                perimeter[pid] = backing
                facts[pid]["diaphragmBacking"] = backing
        for pid,p in sorted(parts.items()):
            if pid in body:
                role,proof = body[pid],dict(source="已验收主体清单")
            elif pid in bridges:
                role,proof = "过渡板",dict(interfaces=bridges[pid],reason="两侧分别对着整体型材端头和接续的拼板主体")
            elif pid in corbel_members:
                roles = corbel_members[pid]["unitRoles"]
                role,proof = next(iter(roles.values())),dict(unitRoles=roles)
                if "plateGroup" in corbel_members[pid]:
                    group = corbel_members[pid]["plateGroup"]
                    proof["plateGroup"] = group
                    if pid == group["web"]:
                        proof["对外连接"] = dict(boltGroupsByCounterpart=group["boltGroupsByCounterpart"])
                if "rootConnection" in corbel_members[pid]:
                    proof["rootConnection"]=corbel_members[pid]["rootConnection"]
                if role=="横向加劲板":
                    role = "加劲板"
                    proof["orientation"] = "横向"
                elif role=="接口连接板":
                    role = "连接板"
                elif role=="待核附件":
                    role = "待核"
                    proof["reason"] = corbel_members[pid].get("memberReview", "已归入牛腿，单元内的具体用途待核")
            elif pid in assignments:
                values = {r for r,_ in assignments[pid]}
                role = values.pop() if len(values)==1 else "待核"
                proof = dict(joints=[j for _,j in assignments[pid]])
            elif pid in plates:
                role,proof = _joint_candidates(pid,plates[pid],p,att["parts"][pid],body,
                    scans,facts[pid],ledger["system"],geometry,welds,template,bounds,links[pid],adjacent[pid],
                    pid in corbels["standaloneConnections"], (diaphragms, perimeter))
            else:
                reason = ("缺少完整板段、实测宽面外环或面法向，需重建单件几何"
                          if p["family"] in ("直板","轮廓板") else "该几何形式尚无已确认的用途判据")
                role,proof = "待核",dict(reason=reason)
            entry = dict(assembly=name,id=pid,position=p["part"],role=role,main=pid in body,evidence=proof)
            if pid in facts and "sectionIssue" in facts[pid]:
                proof["sectionReview"] = facts[pid]["sectionIssue"]
                if role == "待核":
                    proof["reason"] = facts[pid]["sectionIssue"]
            cut_lands = att["parts"].get(pid, {}).get("backedCutLands", [])
            backing_candidate = proof.get("competing", {}).get("焊接垫板") or proof.get("localBacking")
            if role == "焊接垫板" or cut_lands or backing_candidate:
                entry["weldBacking"] = dict(
                    state="整件焊接垫板" if role == "焊接垫板" else "局部背衬见证",
                    evidence=proof if role == "焊接垫板" else backing_candidate or dict(backedCutLands=cut_lands))
            rows.append(entry)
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
                                            for (r,m,o),ids in sorted(groups.items(),key=lambda v:(v[0][0],str(v[0][1]),v[0][2]))]))
    result = dict(batchId=geom["batchId"],corbelUnits=units,corbelReview=branch_review,parts=rows,spliceJoints=joints,positionAudit=position_audit,
                  counts=dict(Counter(r["role"] for r in rows)),
                  sitePacking=[dict(position=k,quantity=len(v),instances=v) for k,v in sorted(packing.items())])
    out.mkdir(parents=True,exist_ok=True)
    write(out/"零件角色.json", result, indent=2)
    lines = ["# 零件角色与现场发运","","## 对接夹板现场发运","","|原编号|件数|实例 ID|","|---|---:|---|"]
    lines.extend(f"|{v['position']}|{v['quantity']}|{'、'.join(v['instances'])}|" for v in result["sitePacking"])
    lines += ["","## 逐件结果","","|构件|编号|实例 ID|主要角色|布置、辅助作用或待核原因|","|---|---|---|---|---|"]
    for r in rows:
        e = r["evidence"]
        detail = e.get("orientation") or e.get("reason") or "、".join(k for k in ("对外连接","局部加劲") if k in e)
        if e.get("rootEndpoints"):
            detail = f"{e['jointSource']}，母材 {e['host']}，沿边覆盖 {e['rootLengthMm']:.1f} mm"
        if "rootConnection" in e:
            j=e["rootConnection"]
            lo,hi=j["signedOffsetsMm"]
            detail=f"{j['method']}，端面对着 {j['host']}，间距 {lo:.2f}～{hi:.2f} mm"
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
