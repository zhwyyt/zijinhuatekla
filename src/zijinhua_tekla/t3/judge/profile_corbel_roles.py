"""Instance roles in an outward, straight H-profile branch of a known host."""
import re

from ...interpretation.node_roles import bolted_web_and_flanges
from .attachment_regions import attachment_clusters, root_interfaces
from ...geometry_facts.profile_attachments import (
    bolt_positions_at_profile_end, component_root_facts, component_section_facts, coplanar_plates,
    profile_plate_position,
)
from ...rules import norm_spec
from ... import tolerances as tol


TOL_MM = tol.SNAP_MM
DIM = r"(\d+(?:\.\d+)?)"
H_SECTION = re.compile(r"(?:BH|H)" + r"\*".join([DIM] * 4))


def _external_joints(row):
    result = {}
    for edge in row["externalRelations"]:
        ids = [r["id"] for r in edge["relations"] if r["kind"] in ("有限面贴合","有限面间隙","模型螺栓")]
        if ids:
            result[edge["other"]] = sorted(set(ids),key=str)
    return result


def _plate_role(measured, joints):
    finding = dict(role="待核附件", externalJoints=joints)
    if measured["state"] == "UNAVAILABLE":
        finding["factIssue"] = measured["reason"]
        return finding
    if measured["state"] != "READY":
        return finding
    finding.update({key: measured[key] for key in ("webFaces", "flangeFaces", "beyondFlangeMm")})
    if measured["onWebSide"] and measured["webFaces"] and measured["flangeFaces"]:
        if measured["beyondFlangeMm"] > TOL_MM and joints:
            finding["role"] = "接口连接板"
        elif abs(measured["beyondFlangeMm"]) <= TOL_MM and not joints:
            finding["role"] = "横向加劲板"
    return finding


def prepare_profile_evidence(attachments, geometry):
    contacts = _contact_index(attachments)
    contacts.update({tuple(e["parts"]):e["contacts"] for e in attachments.get("branchInterfaces",[])})
    measurements = {}
    for pid, branch in attachments["profileBranches"].items():
        core = geometry[pid]
        match = H_SECTION.fullmatch(norm_spec(core["native"]["profile"]))
        dims = tuple(map(float,match.groups())) if match else None
        plates = {}
        for member in branch["members"]:
            if member==pid:
                continue
            pair = tuple(sorted((member,pid)))
            hits = contacts.get(pair,[])
            if dims and hits and geometry[member]["family"] in ("直板","轮廓板"):
                plates[member] = profile_plate_position(geometry[member],core,dims,hits,pair.index(pid),TOL_MM)
            else:
                plates[member] = dict(state="NOT_APPLICABLE")
        measurements[pid] = dict(plates=plates, rootBolts=bolt_positions_at_profile_end(branch,attachments["parts"]))
    return dict(attachments,profileRoleMeasurements=measurements)


def recognize_profile_corbels(attachments, geometry, host_type):
    """Consume independently identified branches and their measured interfaces."""
    units, inventory = [], {}
    review = [dict(core=pid, reason=row["branchReview"], memberIds=[pid])
              for pid,row in sorted(attachments["parts"].items()) if row.get("branchReview")]
    for pid, branch in sorted(attachments["profileBranches"].items()):
        core = geometry[pid]
        measured = attachments.get("profileRoleMeasurements",{}).get(pid)
        if measured is None or branch.get("groupReview"):
            reason = "缺少分支测量，需重建牛腿事实" if measured is None else "分支接触面法向缺项，需重建附件关系"
            review.append(dict(core=pid, reason=reason, memberIds=branch["members"]))
            continue
        rows = attachments["parts"]
        roles = {pid: dict(role="牛腿主体型钢", externalJoints=_external_joints(rows[pid]))}
        for member in branch["members"]:
            if member == pid:
                continue
            position = measured["plates"].get(member,dict(state="UNAVAILABLE", reason="缺少分支板位置，需重建牛腿事实"))
            roles[member] = _plate_role(position, _external_joints(rows[member]))
        for member in branch["shared"]:
            roles[member] = dict(role="共用板")

        root = branch.get("rootInterface")
        if root:
            root_fact = measured.get("rootBolts",{})
            if "bolts" not in root_fact:
                review.append(dict(core=pid,reason=root_fact.get("issue","缺少根部与外端螺栓位置，需重建牛腿事实"),memberIds=list(roles)))
                continue
            outer_bolts = [w["id"] for w in root_fact["bolts"] if w["outerHalf"]]
            mode=root["bolt"]["state"]
            method="根部螺栓连接" if mode=="BOLTED" else "根部连接方式待核"
            if mode=="NO_PAIR_BOLT" and outer_bolts and not core.get("boltGroups") and not core.get("openings"):
                method="根部推定焊接"
            roles[pid]["rootConnection"]=dict(root,method=method,outerBoltIds=outer_bolts)
        if len(roles) < 2:
            continue
        reason = ""
        if host_type not in ("柱", "梁"):
            reason = "宿主构件类型待核"
        elif not branch["rootHosts"]:
            reason = "缺少主体根部见证"
        elif not any(v.get("externalJoints") for v in roles.values()):
            reason = "缺少可追溯的分支外端接口"
        if root and root_fact["extendedGap"] and not outer_bolts:
            reason="较大根部间隙已有对侧，分支外端连接尚待定位"
        if reason:
            review.append(dict(core=pid, reason=reason, memberIds=list(roles)))
            continue

        unit_id = f"{attachments['assembly']}/{pid}"
        units.append(dict(unitId=unit_id, type=host_type+"牛腿", core=pid, roles=roles,
                          rootState=branch["rootState"], rootHosts=branch["rootHosts"],
                          direction=branch["direction"], spanMm=branch["projectedLengthMm"]))
        for member, finding in roles.items():
            item = inventory.setdefault(member, dict(part=geometry[member]["part"], unitRoles={}))
            item["unitRoles"][unit_id] = finding["role"]
            if finding.get("factIssue"):
                item["memberReview"] = finding["factIssue"]
            if "rootConnection" in finding:
                item["rootConnection"]=finding["rootConnection"]
    return dict(assembly=attachments["assembly"], hostType=host_type, units=units,
                review=review, materialInstances=inventory)


def _clusters(attachments, splice_ids):
    rows = attachments["parts"]
    exterior = {p for p,r in rows.items() if r["spatialState"] in ("主体外侧","跨主体包络")}
    pairs = _contact_index(attachments)
    joined = [e["parts"] for c in attachments["modelComponents"] for e in c["internalRelations"]
              if e["relations"]]
    return attachment_clusters(exterior-set(splice_ids), [*pairs,*joined]), pairs, joined


def _component_candidates(attachments, splice_ids):
    rows = attachments["parts"]
    occupied = {p for b in attachments["profileBranches"].values()
                for p in [*b["members"], *b["shared"], *b["contactNeighbors"]]}
    occupied.update(p for p,row in rows.items() if row.get("branchReview"))
    occupied.update(p for b in attachments["profileBranches"].values() for p in b.get("groupReview", {}))
    exterior = {p for p,r in rows.items() if r["spatialState"] in ("主体外侧","跨主体包络")}
    pairs = _contact_index(attachments)
    joined = [e["parts"] for c in attachments["modelComponents"] for e in c["internalRelations"]
              if e["relations"]]
    available = exterior-set(splice_ids)
    for members in attachment_clusters(available, [*pairs,*joined]):
        if not occupied.isdisjoint(members):
            continue  # Resolved independent profile branches can share attachments.
        interfaces = {p:_external_joints(rows[p]) for p in members if _external_joints(rows[p])}
        if not interfaces:
            continue
        units = _split_by_interface(members, interfaces, rows, pairs, joined)
        for unit, own in units or [(members, interfaces)]:
            yield unit, own, pairs, joined


def _split_by_interface(members, interfaces, rows, pairs, joined):
    """Separate a cluster whose outer joints reach different members into one unit per joint.

    Each unit is the core its own joint reaches down to the rooted parts, without absorbing welded
    neighbours (a part welded to two units would join both). Cores must not overlap and each must be
    rooted; parts left between them belong to no single unit and are judged on their own.
    """
    if len(interfaces) < 2 or len({q for v in interfaces.values() for q in v}) < 2:
        return None
    rooted = {p for p in members if rows[p]["roots"]}
    reached = [(p, _resolved_members(members, {p: interfaces[p]}, rooted, pairs, joined, absorb_joined=False))
               for p in sorted(interfaces)]
    owned = [unit for _, unit in reached]
    if (any(not unit & rooted for unit in owned)
            or sum(len(unit) for unit in owned) != len(set().union(*owned))):
        return None
    return [(sorted(unit), {p: interfaces[p]}) for p, unit in reached]


def _resolved_members(members, interfaces, rooted, pairs, joined, absorb_joined=True):
    resolved = set(interfaces)
    neighbours = {p:set() for p in members}
    for a,b in [*pairs,*joined]:
        if a in neighbours and b in neighbours:
            neighbours[a].add(b)
            neighbours[b].add(a)
    frontier = set(interfaces)
    parents = {}
    visited = set(frontier)
    while frontier:
        reached = {q for p in frontier for q in neighbours[p]} - visited
        parents.update({q:neighbours[q] & frontier for q in reached})
        visited.update(reached)
        frontier = reached - rooted
    frontier = rooted & visited
    while frontier:
        resolved.update(frontier)
        frontier = {q for p in frontier for q in parents.get(p,())} - resolved
    while True:
        additions = {p for p in members if len(neighbours[p] & resolved) >= 2}
        if absorb_joined:
            additions.update(p for a,b in joined for p,q in ((a,b),(b,a))
                             if p in neighbours and q in resolved)
        if additions <= resolved:
            break
        resolved.update(additions)
    return resolved


def prepare_corbel_evidence(attachments, geometry, body_axis, splice_ids=()):
    """Produce candidate-dependent measurements once after splice exclusion."""
    measurements = {}
    for members, interfaces, pairs, joined in _component_candidates(attachments,splice_ids):
        if len(members)<2:
            continue
        rows = attachments["parts"]
        points = [q for p in interfaces for e in rows[p]["externalRelations"] for r in e["relations"]
                  if r["kind"] in ("模型螺栓","有限面贴合","有限面间隙") for q in r.get("points",[])]
        witnesses = {p:root_interfaces(p,rows[p]["roots"]) for p in members}
        fact = component_root_facts(geometry,members,witnesses,points,body_axis)
        measurements[min(interfaces)] = dict(fact, candidates=sorted(members))
        if fact.get("lateral"):
            resolved = _resolved_members(members,interfaces,{r["member"] for r in fact["roots"]},pairs,joined)
            measurements[min(interfaces)].update(resolved=sorted(resolved),
                section=component_section_facts(geometry,resolved,pairs,fact["direction"]))
    return dict(attachments,componentMeasurements=measurements)


def recognize_assembly_corbels(attachments, geometry, host_type, body_axis=None, splice_ids=()):
    """Establish unit boundaries before naming the material inside them."""
    if not attachments.get("relationSchema"):
        raise ValueError("缺少同批有限面边关系，请重建跨件关系和附件清单")
    result = recognize_profile_corbels(attachments, geometry, host_type)
    for unit in result["units"]:
        core = unit["core"]
        unit.update(mainMaterialIds=[core], section=geometry[core]["native"]["profile"],
                    members=list(unit["roles"]))
    result["standaloneConnections"] = {}
    for members, interfaces, pairs, joined in _component_candidates(attachments,splice_ids):
        if len(members)==1:
            p = members[0]
            if geometry[p]["family"] in ("直板","轮廓板"):
                result["standaloneConnections"][p] = interfaces[p]
            continue
        core = min(interfaces)
        fact = attachments.get("componentMeasurements",{}).get(core,{})
        if fact.get("candidates")!=sorted(members) or "section" not in fact and fact.get("lateral"):
            result["review"].append(dict(core=core,memberIds=members,reason="缺少本候选组的牛腿测量，需重建牛腿事实"))
            continue
        if (not fact.get("lateral") or host_type not in ("梁","柱") or
                (len(interfaces)>1 and len({q for v in interfaces.values() for q in v})>1
                 and not _interfaces_on_one_core(fact, interfaces))):
            result["review"].append(dict(core=core,memberIds=members,externalJoints=interfaces,
                reason=fact.get("issue","侧伸承接、单元边界或普通接口用途待区分")))
            continue
        unit_id = attachments["assembly"]+"/branch/"+core
        resolved = set(fact["resolved"])
        roots = [r for r in fact["roots"] if r["member"] in resolved]
        if not roots or len(resolved)<2 or len(attachment_clusters(resolved,[*pairs,*joined])) != 1:
            result["review"].append(dict(core=core,memberIds=members,reason="根部至外端的材料归属待核"))
            continue
        peripheral = sorted(set(members)-resolved)
        members = sorted(resolved)
        roles = {p:dict(role="待核附件") for p in members}
        section = fact["section"]
        if "spanMm" not in section:
            result["review"].append(dict(core=core,memberIds=members,reason=section["issue"]))
            continue
        spine, unit_review = _section_roles(section, interfaces)
        for p,role in spine.items():
            roles[p]["role"] = role
        for p,role in _unit_plate_roles(members, spine, interfaces, geometry, [*pairs,*joined]).items():
            roles[p]["role"] = role
        unit = dict(unitId=unit_id,type=host_type+"牛腿",core=core,members=members,roles=roles,
                    edgeBearings=[],
                    adjacentCandidates=peripheral,externalJoints=interfaces,rootState="根部端面投影邻近",
                    rootHosts=sorted({r["host"] for r in roots}),rootWitnesses=roots,
                    mainMaterialIds=sorted(spine),section="拼板 H" if spine else "待核",
                    direction=fact["direction"],spanMm=section["spanMm"])
        if unit_review:
            unit["memberReview"] = unit_review
        result["units"].append(unit)
        for p in members:
            result["materialInstances"][p]=dict(part=geometry[p]["part"],unitRoles={unit_id:roles[p]["role"]})
    _attach_enclosed_plates(result, attachments, geometry)
    # Parts left between two or more corbels split out of one cluster are attachments of those corbels.
    clusters, *_ = _clusters(attachments, splice_ids)
    for cluster in clusters:
        inside = [u for u in result["units"] if set(u["members"]) <= set(cluster)]
        if len(inside) < 2:
            continue
        for p in set(cluster) - set().union(*(u["members"] for u in inside)):
            if p not in result["materialInstances"]:
                result["materialInstances"][p] = dict(part=geometry[p]["part"],
                                                      unitRoles={u["unitId"]: "牛腿附件" for u in inside})
    return result


def assembly_corbel_roles(attachments, geometry, host_type, body_axis=None, splice_ids=()):
    result = recognize_assembly_corbels(attachments, geometry, host_type, body_axis, splice_ids)
    lands = [land for edge in attachments["betweenAttachments"] for land in edge.get("horizontalEdgeLands", [])]
    for unit in result["units"]:
        if unit["section"] != "待核" or not unit.get("externalJoints"):
            continue
        if any("horizontalEdgeLands" not in edge for edge in attachments["betweenAttachments"]
               if set(edge["parts"]) <= set(unit["members"])):
            unit["memberReview"] = "缺少上下板边贴合事实，需重建附件关系"
            for pid in unit["members"]:
                result["materialInstances"][pid]["memberReview"] = unit["memberReview"]
            continue
        group = bolted_web_and_flanges(unit, geometry, attachments["parts"], lands)
        if group:
            roles = {group["web"]: "牛腿腹板", group["upper"]["other"]: "牛腿上翼板",
                     group["lower"]["other"]: "牛腿下翼板"}
            for pid, role in roles.items():
                unit["roles"][pid].update(role=role, plateGroup=group)
                item = result["materialInstances"][pid]
                item["unitRoles"][unit["unitId"]] = role
                item["plateGroup"] = group
    return result


def _substantial_web_contact(witnesses):
    for hit in witnesses:
        if "issue" in hit:
            return None, hit["issue"]
        if hit["coverage"]>=.5:
            return True, None
    return False, None


def _interfaces_on_one_core(fact, interfaces):
    """Several outer joints belong to one corbel when every joint part was reached from the
    rooted core of the same cluster (user decision 2026-12-11: membership does not depend on the
    section type; an unrecognised section only leaves the member roles open). Example:
    T2-4GKL-1 web T2-4B301 clamped by a secondary beam and plate T2-4B287 to another member."""
    return bool(fact.get("lateral")) and set(interfaces) <= set(fact.get("resolved", ()))


def _attach_enclosed_plates(result, attachments, geometry):
    """A plate in the plane of an established corbel web, resting on its flange and touching no
    other attachment, continues that web as a stiffener of the corbel (T2-4B363, user decision
    2026-12-11). Other plates keep their own judgement, so body stiffeners are not absorbed."""
    rows = attachments["parts"]
    for unit in result["units"]:
        if unit.get("section") == "待核" or not unit.get("mainMaterialIds"):
            continue
        members = set(unit["members"])
        web = next((p for p in unit["members"] if unit["roles"][p]["role"] == "牛腿腹板"), None)
        flanges = {p for p in unit["members"] if unit["roles"][p]["role"] == "牛腿翼缘"}
        joining = [p for p, row in rows.items()
                   if p not in result["materialInstances"] and row.get("contactNeighbors")
                   and set(row["contactNeighbors"]) <= members]
        open_members = [p for p in unit["members"] if unit["roles"][p]["role"] == "待核附件"]
        extension = set(coplanar_plates(geometry, web, joining + open_members)) if web else set()
        for p in open_members:
            if p in extension and set(rows.get(p, {}).get("contactNeighbors", [])) & flanges:
                unit["roles"][p]["role"] = "牛腿加劲板"
                result["materialInstances"][p]["unitRoles"][unit["unitId"]] = "牛腿加劲板"
        for p in sorted(joining):
            if p not in extension or not set(rows[p]["contactNeighbors"]) & flanges:
                continue
            unit["members"].append(p)
            unit["roles"][p] = dict(role="牛腿加劲板", joinedBy="与牛腿腹板共面并承于牛腿翼缘")
            result["materialInstances"][p] = dict(part=geometry[p]["part"], unitRoles={unit["unitId"]: "牛腿加劲板"})


def _unit_plate_roles(members, spine, interfaces, geometry, edges):
    """Name the plates around an H spine: the outer joint plate and plates held by web and both flanges."""
    if not spine:
        return {}
    web = {p for p, role in spine.items() if role == "牛腿腹板"}
    flanges = {p for p, role in spine.items() if role == "牛腿翼缘"}
    touches = {p: set() for p in members}
    for a, b in edges:
        if a in touches and b in touches:
            touches[a].add(b)
            touches[b].add(a)
    roles = {}
    for p in members:
        if p in spine or geometry[p]["family"] not in ("直板", "轮廓板"):
            continue
        if p in interfaces:
            roles[p] = "牛腿连接板"
        elif web | flanges <= touches[p]:
            roles[p] = "牛腿加劲板"
    return roles


def _section_roles(section, interfaces=()):
    """The single H spine of a corbel section. When several H layouts are measured, the one whose
    web carries an outer joint is the corbel; the others are local stiffening (T3-5GKZ-2: web
    T3-P-4950 joins the outside member, T3-P-4992 under the top flange does not)."""
    options = []
    issue = None
    for layout in section["layouts"]:
        contacts = [_substantial_web_contact(hits) for hits in layout["contacts"]]
        issue = next((reason for _,reason in contacts if reason),issue)
        if all(covered for covered,_ in contacts):
            a,b = layout["flanges"]
            options.append({layout["web"]:"牛腿腹板",a:"牛腿翼缘",b:"牛腿翼缘"})
    if len(options) > 1:
        joined = [o for o in options if any(p in interfaces and r == "牛腿腹板" for p, r in o.items())]
        options = joined if len(joined) == 1 else options
    return (options[0] if len(options)==1 else {}), issue


def _contact_index(attachments):
    index = {}
    for edge in attachments["betweenAttachments"]:
        a,b = edge["parts"]
        if edge["contacts"]:
            index[tuple(sorted((a,b)))] = [dict(h,faces=h["faces"] if a<b else h["faces"][::-1])
                                           for h in edge["contacts"]]
    return index
