"""Combine measured joint lands with connection records for display."""


def backed_joint(pid, facts, welds):
    adjacent = facts.get("adjacentCutRoot")
    if adjacent:
        ids = welds.get(frozenset(adjacent["hosts"]), [])
        return dict(adjacent, weldIds=ids)
    opposing = facts.get("opposingCutRoot")
    if opposing:
        a, b = opposing["hosts"]
        pairs = ((pid, a), (pid, b), (a, b))
        ids = [wid for pair in pairs for wid in welds.get(frozenset(pair), [])]
        return dict(opposing, weldIds=ids, jointSource="对侧有限接头面与缝根背衬")


def lap_joint(facts, joints):
    for pair in facts.get("coplanarLandPairs", []):
        if all(host in joints for host in pair["hosts"]):
            return dict(pair, joints=[joints[host] for host in pair["hosts"]])


def diaphragm_joint_backing(pid, lands, diaphragms, welds):
    matches = [land for land in lands if land["panel"] in diaphragms
               and land["wall"] in diaphragms[land["panel"]]["hosts"]]
    openings = [m for m in matches if "openingGapMm" in m]
    if openings:
        matches = openings
    if len({(m["panel"], m["wall"]) for m in matches}) != 1:
        return None
    first = matches[0]
    panel, wall = first["panel"], first["wall"]
    pairs = ((pid, wall), (panel, wall), (pid, panel))
    joints = [dict(parts=[a,b], ids=welds[frozenset((a,b))]) for a,b in pairs
              if welds.get(frozenset((a,b)))]
    return dict(diaphragm=panel, seamWall=wall, contactFaces=first["contactFaces"],
                perimeterLands=matches, weldRelations=joints, jointSource="沿隔板与箱壁接头贴背")
