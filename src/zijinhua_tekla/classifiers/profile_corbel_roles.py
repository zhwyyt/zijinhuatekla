"""Instance roles in an outward, straight H-profile branch of a known host."""
from itertools import combinations
import re

import numpy as np

from .plate_joint_roles import plate_panel
from ..interpretation.node_roles import bolted_web_and_flanges
from .attachment_regions import attachment_clusters, root_interfaces
from ..geometry_facts.material_boundary import measured_vertices as _points
from ..geometry_facts.profile_attachments import profile_plate_position
from ..rules import norm_spec
from .. import tolerances as tol


TOL_MM = 0.1
DIM = r"(\d+(?:\.\d+)?)"
H_SECTION = re.compile(r"(?:BH|H)" + r"\*".join([DIM] * 4))


def _external_joints(row):
    result = {}
    for edge in row["externalRelations"]:
        ids = [r["id"] for r in edge["relations"] if r["kind"] in ("有限面贴合","有限面间隙","模型螺栓")]
        if ids:
            result[edge["other"]] = sorted(set(ids),key=str)
    return result


def _plate_role(plate, core, dims, hits, side, joints):
    finding = dict(role="待核附件", externalJoints=joints)
    if plate["family"] not in ("直板", "轮廓板") or not hits:
        return finding
    measured = profile_plate_position(plate, core, dims, hits, side, TOL_MM)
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


def recognize_profile_corbels(attachments, geometry, host_type):
    """Consume independently identified branches. Names and marks are display fields only."""
    contacts = _contact_index(attachments)
    contacts.update({tuple(e["parts"]):e["contacts"] for e in attachments.get("branchInterfaces",[])})
    units, review, inventory = [], [], {}
    for pid, branch in sorted(attachments["profileBranches"].items()):
        core = geometry[pid]
        match = H_SECTION.fullmatch(norm_spec(core["native"]["profile"]))
        dims = tuple(map(float, match.groups())) if match else None
        rows = attachments["parts"]
        roles = {pid: dict(role="牛腿主体型钢", externalJoints=_external_joints(rows[pid]))}
        for member in branch["members"]:
            if member == pid:
                continue
            pair = tuple(sorted((member, pid)))
            roles[member] = (_plate_role(geometry[member], core, dims, contacts.get(pair, []),
                                        pair.index(pid), _external_joints(rows[member])) if dims else
                             dict(role="待核附件", externalJoints=_external_joints(rows[member])))
        for member in branch["shared"]:
            roles[member] = dict(role="共用板")

        root = branch.get("rootInterface")
        if root:
            anchor=np.asarray(root["point"])
            outer_bolts=sorted({w["id"] for member in branch["members"]
                                for e in rows[member]["externalRelations"] for w in e.get("boltWitnesses",[])
                                if any((np.asarray(p)-anchor)@branch["direction"] >= branch["projectedLengthMm"]/2
                                       for p in w["points"])})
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
        if root and min(root["signedOffsetsMm"])>tol.CONTACT_GAP_MM and not outer_bolts:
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


def recognize_assembly_corbels(attachments, geometry, host_type, body_axis=None, splice_ids=()):
    """Establish unit boundaries before naming the material inside them."""
    if not attachments.get("relationSchema"):
        raise ValueError("缺少同批有限面边关系，请重建跨件关系和附件清单")
    result = recognize_profile_corbels(attachments, geometry, host_type)
    for unit in result["units"]:
        core = unit["core"]
        unit.update(mainMaterialIds=[core], section=geometry[core]["native"]["profile"],
                    members=list(unit["roles"]))
    rows = attachments["parts"]
    occupied = {p for b in attachments["profileBranches"].values()
                for p in [*b["members"], *b["shared"], *b["contactNeighbors"]]}
    exterior = {p for p,r in rows.items() if r["spatialState"] in ("主体外侧","跨主体包络")}
    pairs = _contact_index(attachments)
    joined = [e["parts"] for c in attachments["modelComponents"] for e in c["internalRelations"]
              if e["relations"]]
    available = exterior-set(splice_ids)
    result["standaloneConnections"] = {}
    for members in attachment_clusters(available, [*pairs,*joined]):
        if occupied.intersection(members):
            continue  # Resolved independent profile branches can share attachments.
        interfaces = {p:_external_joints(rows[p]) for p in members if _external_joints(rows[p])}
        if not interfaces:
            continue
        if len(members)==1:
            p = members[0]
            if geometry[p]["family"] in ("直板","轮廓板"):
                result["standaloneConnections"][p] = interfaces[p]
            continue
        points = [q for p in interfaces for e in rows[p]["externalRelations"]
                  for r in e["relations"] if r["kind"] in ("模型螺栓","有限面贴合","有限面间隙") for q in r.get("points",[])]
        roots = []
        if points and body_axis is not None:
            for p in members:
                normals = geometry[p]["localGeometry"]["facePlanes"]
                witnesses = root_interfaces(p,rows[p]["roots"])
                for hit in witnesses:
                    n = np.asarray(normals[hit["faces"][0]]["normal"])
                    if abs(n@body_axis) < .866 and hit["overlapMm2"]>0:
                        anchor = np.array(hit["point"])
                        outward = -n
                        reach = max((_points(geometry[p])-anchor)@outward)
                        delta = np.median(points-anchor,axis=0)
                        interface_offset = delta@outward
                        if reach <= .1 or interface_offset < reach/2:
                            continue
                        if geometry[p]["family"] in ("直板","轮廓板") and (plate_panel(geometry[p]) is None or abs(n @ _plate_normal(geometry[p])) > .94):
                            continue  # A lap on a broad face is a connection, not a cantilever root.
                        roots.append(dict(hit, member=p, direction=outward.tolist(),reachMm=reach))
        core = min(interfaces)
        incompatible = any(np.dot(a["direction"],b["direction"]) < -.1 for a,b in combinations(roots,2))
        lateral = False
        if roots and not incompatible:
            # Compare the external interface with the whole root of this branch.
            # A flange can be far above the bolt group on its own web.
            anchors = np.asarray([r["point"] for r in roots])
            offset = np.median(points,axis=0) - np.median(anchors,axis=0)
            directions = np.array([r["direction"] for r in roots])
            axis = np.asarray(max(roots,key=lambda h:h["overlapMm2"])["direction"])
            if np.min(directions @ axis) < .9:
                # At a corner the root spans two walls. The external interface locates the branch.
                horizontal = offset - np.dot(offset,body_axis)*np.asarray(body_axis)
                if np.linalg.norm(horizontal)>0:
                    axis = horizontal/np.linalg.norm(horizontal)
            lateral = offset @ axis > abs(offset @ body_axis) and np.min(directions @ axis)>0
        if (not lateral or host_type not in ("梁","柱") or
                (len(interfaces)>1 and len({q for v in interfaces.values() for q in v})>1)):
            reason = ("旧快照缺少主体轴，请提供同批 --sections" if body_axis is None else
                      "外端连接有记录，承接位置待定位" if not points else
                      "侧伸承接、单元边界或普通接口用途待区分")
            result["review"].append(dict(core=core,memberIds=members,externalJoints=interfaces,
                                         reason=reason))
            continue
        unit_id = attachments["assembly"]+"/branch/"+core
        # A single incidental contact can lead from a branch into a neighbouring assembly detail.
        rooted = {r["member"] for r in roots}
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
            additions.update(p for a,b in joined for p,q in ((a,b),(b,a))
                             if p in neighbours and q in resolved)
            if additions <= resolved:
                break
            resolved.update(additions)
        # All claimed members must remain connected between the root and interface.
        roots = [hit for hit in roots if hit["member"] in resolved]
        if not roots or len(resolved)<2 or len(attachment_clusters(resolved,[*pairs,*joined])) != 1:
            result["review"].append(dict(core=core,memberIds=members,reason="根部至外端的材料归属待核"))
            continue
        peripheral = sorted(set(members)-resolved)
        members = sorted(resolved)
        roles = {p:dict(role="待核附件") for p in members}
        spine, missing_face_areas = _section_roles(members, geometry, pairs, axis)
        if missing_face_areas:
            unit_review = "缺少单件有限面净面积事实，需重建单件几何"
        else:
            unit_review = None
        for p,role in spine.items():
            roles[p]["role"] = role
        unit = dict(unitId=unit_id,type=host_type+"牛腿",core=core,members=members,roles=roles,
                    edgeBearings=[],
                    adjacentCandidates=peripheral,externalJoints=interfaces,rootState="根部端面投影邻近",
                    rootHosts=sorted({r["host"] for r in roots}),rootWitnesses=roots,
                    mainMaterialIds=sorted(spine),section="拼板 H" if spine else "待核",
                    direction=axis.tolist(),spanMm=np.ptp(np.concatenate([_points(geometry[p])@axis for p in members])))
        if unit_review:
            unit["memberReview"] = unit_review
        result["units"].append(unit)
        for p in members:
            result["materialInstances"][p]=dict(part=geometry[p]["part"],unitRoles={unit_id:roles[p]["role"]})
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


def _section_roles(members, geometry, contacts, axis):
    """Within an established branch assign a known section only when unambiguous."""
    plates = {p:geometry[p] for p in members if geometry[p]["family"] in ("直板","轮廓板") and plate_panel(geometry[p])}
    options = []
    missing_face_areas = False
    for a,b in combinations(sorted(plates),2):
        normal = _plate_normal(plates[a])
        if abs(normal @ _plate_normal(plates[b])) < .996:
            continue
        for web in plates.keys()-{a,b}:
            web_normal = _plate_normal(plates[web])
            longitudinal = np.cross(web_normal,normal)
            if abs(web_normal @ normal) > .09 or abs(longitudinal @ axis) < .7:
                continue
            web_points = _points(plates[web])
            mid = (min(web_points@normal)+max(web_points@normal))/2
            sides = [np.mean(_points(plates[p])@normal)-mid for p in (a,b)]
            if sides[0]*sides[1]>=0:
                continue
            intervals = [(_points(plates[p])@longitudinal) for p in (a,b,web)]
            overlap = min(v.max() for v in intervals)-max(v.min() for v in intervals)
            # The web bridges most of both the web span and the shorter flange.
            # A local rib may touch both flanges over its own much shorter length.
            lengths = [np.ptp(v) for v in intervals]
            if overlap < .7 * max(lengths[2],min(lengths[:2])):
                continue
            contact_results = [_substantial_web_contact(plates[web],plates[p],contacts,web,p) for p in (a,b)]
            missing_face_areas |= any(result is None for result in contact_results)
            if all(contact_results):
                options.append({web:"牛腿腹板",a:"牛腿翼缘",b:"牛腿翼缘"})
    return (options[0] if len(options)==1 else {}), missing_face_areas


def _contact_index(attachments):
    index = {}
    for edge in attachments["betweenAttachments"]:
        a,b = edge["parts"]
        if edge["contacts"]:
            index[tuple(sorted((a,b)))] = [dict(h,faces=h["faces"] if a<b else h["faces"][::-1])
                                           for h in edge["contacts"]]
    return index


def _plate_normal(part):
    return np.asarray(plate_panel(part)["plateNormal"], dtype=float)


def _substantial_web_contact(web, flange, contacts, web_id, flange_id):
    pair = tuple(sorted((web_id, flange_id)))
    hits = contacts.get(pair, [])
    if not hits:
        return False
    web_side = pair.index(web_id)
    geometry_pair = (web, flange) if web_side == 0 else (flange, web)
    face_maps = [part.get("localGeometry", {}).get("facePlanes", {}) for part in geometry_pair]
    for hit in hits:
        if abs(np.dot(face_maps[web_side][hit["faces"][web_side]]["normal"], _plate_normal(web))) > .1:
            continue
        if abs(np.dot(face_maps[1-web_side][hit["faces"][1-web_side]]["normal"], _plate_normal(flange))) < .99:
            continue
        face_areas = []
        for side, face_id in enumerate(hit["faces"]):
            fact = geometry_pair[side].get("faceAreaFacts", {}).get("faces", {}).get(face_id)
            if not fact or fact.get("state") != "READY":
                return None
            face_areas.append(fact["areaMm2"])
        if min(face_areas) > 0 and hit["areaMm2"] / min(face_areas) >= .5:
            return True
    return False
