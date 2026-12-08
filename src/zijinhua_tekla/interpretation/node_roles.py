"""Resolve a primary use by matching the participants and faces of a complete joint."""


def coplanar_patch(hit):
    return hit.get("contactState") == "COPLANAR" and bool(hit.get("areaMm2"))


def diaphragm_laps(pid, lands, perimeter, walls):
    witnesses = []
    for pair in lands.get("coplanarLandPairs", []):
        for host in pair["hosts"]:
            witness = perimeter.get(host)
            if not witness or witness["diaphragm"] != pid or witness["seamWall"] not in walls:
                return None
            if not any(land["contactFaces"][1] == pair["face"] for land in witness["perimeterLands"]):
                return None
            witnesses.append(dict(strip=host, panelFace=pair["face"], wall=witness["seamWall"]))
    return witnesses


def same_seam_ends(pid, connection, backing, row):
    interfaces = connection.get("edgeInterfaces")
    hosts = set(backing.get("hosts", []))
    if not interfaces or len(hosts) != 2 or set(connection["hosts"] + connection["counterparts"]) != hosts:
        return False
    ends = {host: set() for host in hosts}
    for pair in interfaces:
        for side in pair.values():
            if side["part"] not in ends:
                return False
            ends[side["part"]].add(side["faces"][0])
    first, second = ends.values()
    if len(first) != 2 or first != second:
        return False
    broad_hosts = set()
    for neighbour in row["roots"] + row["externalRelations"]:
        host = neighbour.get("host", neighbour.get("other"))
        side = int(pid > host)
        if any(coplanar_patch(hit) and hit["faces"][side] == backing["rootFace"]
               for hit in neighbour["contacts"]):
            broad_hosts.add(host)
    return broad_hosts == hosts


def primary_node_role(pid, matches, row, context, adjacent, broad, local_links):
    links = [*local_links.values(), *(root.get("relations", []) for root in row["roots"])]
    if any(r["kind"] == "模型螺栓" and r.get("points") for relations in links for r in relations):
        return None
    if any(b.get("points") for e in row["externalRelations"] for b in e.get("boltWitnesses", [])):
        return None
    diaphragms, perimeter = context
    if matches.keys() == {"横向内隔板", "连接板"}:
        panel = matches["横向内隔板"]
        if not matches["连接板"].get("joints") or row["externalRelations"]:
            return None
        strips = diaphragm_laps(pid, row["jointLands"], perimeter, panel["hosts"])
        if strips:
            return "横向内隔板", dict(panel, perimeterStrips=strips, reason="搭接对象都沿本隔板板边接到箱壁")
    if matches.keys() == {"焊接垫板", "加劲板"}:
        tee, root = matches["加劲板"], matches["焊接垫板"]
        if tee.get("cap") != pid or not tee.get("intervalsMm") or row["externalRelations"]:
            return None
        hosts = set(root.get("hosts", []))
        panels = hosts & diaphragms.keys()
        if len(panels) != 1 or hosts != panels | {tee["stem"]}:
            return None
        panel = next(iter(panels))
        if (root["hosts"] != [tee["stem"], panel] or tee["wall"] not in diaphragms[panel]["hosts"]
                or root.get("opposingFace") not in diaphragms[panel]["broadFaceIds"]
                or root.get("rootFace") not in broad):
            return None
        # The cap ends at the same transverse panel where the stem cut is backed.
        if any(other == panel and cap_face not in broad and panel_face == root.get("opposingFace")
               and coplanar_patch(hit) for other, cap_face, panel_face, hit in adjacent):
            return "加劲板", dict(tee, memberRole="纵向加劲肋盖板", localBacking=root,
                                reason="盖板沿肋腹板连续，背衬位于肋与横隔板相遇处")
    if matches.keys() == {"焊接垫板", "连接板"}:
        root, connection = matches["焊接垫板"], matches["连接板"]
        if root.get("rootFace") in broad and same_seam_ends(pid, connection, root, row):
            return "焊接垫板", dict(root, seamEndInterfaces=connection["edgeInterfaces"],
                                  reason="同一宽面托住缝根，两端分别接触同一对母材")
    return None


def bolted_web_and_flanges(unit, parts, rows, lands):
    """A bolted web rooted on its own edge and bounded by two opposed flange lands."""
    groups = []
    for web in unit["externalJoints"]:
        regions = parts[web]["localGeometry"]["regions"]
        if len(regions) != 1:
            continue
        panel = regions[0]
        contacts = [w for w in lands if w["part"] == web and w["other"] in unit["members"]]
        upper = [w for w in contacts if w["level"] == "UP"]
        lower = [w for w in contacts if w["level"] == "DOWN"]
        if len(upper) != 1 or len(lower) != 1 or upper[0]["other"] == lower[0]["other"]:
            continue
        opposed = {upper[0]["edgeFace"], lower[0]["edgeFace"]}
        if not any(set(pair) == opposed for pair in panel.get("opposedEdgeFaceIds") or []):
            continue
        root_faces = [dict(host=r["host"], faces=h["faces"]) for r in rows[web]["roots"]
                      for h in r.get("connectionFaces", []) if coplanar_patch(h)
                      and h["faces"][int(web > r["host"])] not in opposed | set(panel["broadFaceIds"])]
        bolts = {e["other"]: [b["id"] for b in e.get("boltWitnesses", []) if b.get("points")]
                 for e in rows[web]["externalRelations"] if any(coplanar_patch(h)
                 and h["faces"][int(web > e["other"])] in panel["broadFaceIds"] for h in e["contacts"])}
        bolts = {other: ids for other, ids in bolts.items() if ids}
        if root_faces and bolts:
            groups.append(dict(web=web, upper=upper[0], lower=lower[0], rootFaces=root_faces,
                               boltGroupsByCounterpart=bolts))
    return groups[0] if len(groups) == 1 else None
