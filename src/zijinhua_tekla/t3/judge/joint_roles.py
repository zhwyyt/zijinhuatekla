"""Choose the joint role of one attachment plate (end plate, backing, lug, connection, stiffener ...)."""


from ...geometry_facts.installed_eye import installed_eye_contours
from ...geometry_facts.lug_profile import standing_plate_arcs
from ...geometry_facts.opening_rims import opening_rim_facts, opening_side_facts
from ...geometry_facts.panel_support import edge_support_faces
from ...interpretation.joint_lands import backed_joint, lap_joint
from ...interpretation.terminal_plate import terminal_hosts
from ... import tolerances as tol
from ...interpretation.edge_connection import opposite_edge_connection
from ...interpretation.panel_support import transverse_h_rib
from .plate_joint_roles import lifting_eye, lifting_lug, local_contacts, opening_frame, opening_reinforcement, transverse_rib
from .section_plate_roles import sustained
from ...interpretation.node_roles import primary_node_role


def bolted_exported(pid, group, geometry):
    """Exported parts other than `pid` that one bolt group fastens."""
    targets = group.get("targets") or {}
    ids = {targets.get("partToBoltTo"), targets.get("partToBeBolted"), *targets.get("otherParts", [])}
    return sorted(str(i) for i in ids if i is not None and str(i) != pid and str(i) in geometry)


def joint_candidates(pid, plate, part, row, body, sections, findings, system,
                     geometry, welds, template, bounds, local_links, adjacent, standalone=False, node_context=None,
                     box_cells=False, box_rib=None):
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
    # A backing strip runs along the joint root; a plate whose root lies across its narrow end
    # (a stiffener laid along the host) is not backing that root.
    single_roots = [w for w in row.get("singleHostCutRoots", []) if w["host"] in body
                    and w.get("stripAlongRootMm", 0.) >= w.get("stripAcrossRootMm", 0.)]
    if not backing and single_roots:
        root = single_roots[0]
        backing = dict(root, hosts=[root["host"]], singleHostCutRoots=single_roots,
                       jointSource="单侧预装，贴背并沿母材切口根部伸出",
                       weldIds=welds.get(frozenset((pid,root["host"])), []))
    if backing:
        matches["焊接垫板"] = backing
    if not external and not local_links and not part["boltGroups"]:
        lug = lifting_lug(installed_eye_contours(plate,contacts,template,(box for i,box in bounds.items() if i!=pid)))
        if not lug and set(roots) <= body.keys():
            lug = lifting_eye(standing_plate_arcs(plate, contacts))
        if lug:
            matches["吊耳"] = lug
    if not part["boltGroups"] and set(roots) <= body.keys():
        rim = (opening_reinforcement(opening_rim_facts(plate, contacts, geometry))
               or opening_frame(opening_side_facts(plate, contacts, geometry)))
        if rim:
            matches["开孔加强板"] = rim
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
    if box_rib and "加劲板" not in matches:
        matches["加劲板"] = box_rib
    support = transverse_h_rib(row.get("panelSupports", {}), body) if system == "H" else None
    axis = (sections or {}).get("primary", {}).get("direction")
    if not support and not box_cells and "加劲板" not in matches and axis is not None:
        # Role-free: web and flange faces of a rolled profile count like separate plates.
        support = transverse_rib(edge_support_faces(
            plate, [c for c in contacts if c[0] in body], geometry, axis))
    if support:
        matches["加劲板"] = support
        if external_bolts:
            joint = matches.setdefault("连接板",dict(hosts=support["hosts"]))
            joint.update(counterparts=sorted(set(joint.get("counterparts",[])) | external_bolts.keys()),
                         boltGroupsByCounterpart=external_bolts)
    # User decision 2026-12-10: a plate that fills the box cell and rests on two opposed walls is a
    # diaphragm; backing the cut roots of the adjacent segment is incidental to it.
    if "焊接垫板" in matches and matches.get("横向内隔板", {}).get("opposedRootIds"):
        matches["横向内隔板"] = dict(matches["横向内隔板"], 托住剖口根部=matches.pop("焊接垫板"))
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
        # User decision 2026-12-10: a plate on the main material whose bolt groups reach no other
        # exported part is bolted to a counterpart outside the export. The counterpart can only
        # be there if the plate reaches outside the body envelope.
        if (near <= body.keys() and row.get("spatialState") in ("主体外侧", "跨主体包络")
                and not any(bolted_exported(pid, group, geometry) for group in part["boltGroups"])):
            return "连接板",dict(hosts=sorted(near),counterparts=[],boltGroups=[g["id"] for g in part["boltGroups"]],
                               reason="贴于主材，螺栓组不连接本次导出的其他零件，对侧连接件在导出范围外")
        return "待核",dict(candidate="连接板",hosts=sorted(near),reason="缺少可追溯的对侧接口")
    if any(hit.get("areaMm2", 0) > 0 and fid in part["localGeometry"]["regions"][0]["broadFaceIds"]
           for _,fid,_,hit in contacts):
        return "待核",dict(hosts=roots,reason="板面贴于宿主，接缝背衬或其他搭接作用缺少定位证据")
    # User decision 2026-12-10: an outside part with no evidence for any defined role is an
    # attachment; parts with competing or incomplete evidence stay under review.
    return "附件",dict(hosts=sorted(near),reason="已定义角色的判据均未命中，按附件计")

def site_connection_plate(pid, main_ids, bolt_facts, overhang):
    """A plate bolted to this member's main material and running past the body end is installed on site."""
    bolts = sorted(bid for bid, fact in bolt_facts.items() if fact.get("state") == "MEASURED"
                   and pid in fact["members"] and main_ids & set(fact["members"]))
    if not bolts or overhang["overhangMm"] <= tol.COPLANAR_MM:
        return None
    hosts = sorted({m for bid in bolts for m in bolt_facts[bid]["members"]} & main_ids)
    return dict(hosts=hosts, boltGroups=bolts, axialOverhang=overhang,
                reason=f"与本构件主材以螺栓连接，伸出主材端头 {overhang['overhangMm']:.1f} mm，发到现场安装")
