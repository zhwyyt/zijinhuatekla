"""Contact positions and part orientations relative to a measured body axis."""
from collections import defaultdict

import numpy as np

from .. import tolerances as tol


def contact_graph(rows, edges):
    graph = defaultdict(lambda: defaultdict(list))

    def add(a, b, hits):
        for hit in hits:
            if hit.get("contactState") == "COPLANAR" and hit.get("areaMm2") and hit.get("point"):
                graph[a][b].append(dict(parts=[a,b], faces=hit["faces"], point=hit["point"]))

    for edge in edges:
        a,b = edge["parts"]
        add(a,b,edge["contacts"])
        graph[b][a] = graph[a][b]
    anchors = defaultdict(set)
    for pid,row in rows.items():
        for root in row["roots"]:
            host = root["host"]
            # L3 face ids are ordered by instance pair, including root contacts.
            a,b = sorted((pid,host))
            add(a,b,root["contacts"])
            graph[b][a] = graph[a][b]
            if graph[pid][host]:
                anchors[pid].add(host)
    return graph,anchors


def side_relations(parts, rows, edges, body_axis):
    """Describe measured directions and contacts relative to each main part."""
    side = np.cross([0., 0., 1.], body_axis)
    length = np.linalg.norm(side)
    if length <= tol.PARALLEL_SIN:
        return []
    side /= length
    graph, anchors = contact_graph(rows, edges)
    result = []
    for host in sorted(set().union(*anchors.values())):
        material = parts[host]["localGeometry"].get("materialVertices")
        if not material:
            continue
        for sign in (1, -1):
            outward = sign * side
            plane = float((np.asarray(material) @ outward).max())
            result.append(_side_record(host, sign, outward, plane, body_axis, parts, rows, graph))
    return result


def _side_record(host, sign, outward, plane, axis, parts, rows, graph):
    orientations, panels, downward, extents = {}, {}, {}, {}
    for pid in rows:
        local = parts[pid]["localGeometry"]
        regions = local.get("regions", [])
        if len(regions) != 1:
            continue
        region = regions[0]
        axes = [c["axis"] for c in region.get("candidates", []) if c["source"] == "型材延伸"]
        if len(axes) == 1:
            d = np.asarray(axes[0])
            if abs(d @ outward) >= tol.PARALLEL_COS:
                orientations[pid] = "TRANSVERSE"
            elif abs(d @ axis) >= tol.PARALLEL_COS:
                orientations[pid] = "LONGITUDINAL"
            elif (abs(d @ axis) <= tol.PARALLEL_SIN and abs(d @ outward) > tol.PARALLEL_SIN
                  and d[2] * np.sign(d @ outward) > tol.PARALLEL_SIN):
                orientations[pid] = "RISING_OUTWARD"
        vertices = local.get("materialVertices")
        if vertices:
            extents[pid] = float((np.asarray(vertices) @ outward).max())
        normal = region.get("plateNormal")
        if normal is not None and region.get("broadFaceIds"):
            panels[pid] = "OTHER"
            if abs(np.dot(normal, axis)) >= tol.PARALLEL_COS:
                panels[pid] = "TRANSVERSE"
            if abs(normal[2]) >= tol.PARALLEL_COS:
                panels[pid] = "HORIZONTAL"
            downward[pid] = {face for face in region["broadFaceIds"]
                             if face in local.get("facePlanes", {})
                             and local["facePlanes"][face]["normal"][2] <= -tol.PARALLEL_COS}

    joints, inside, outside = [], defaultdict(list), defaultdict(list)
    members = set(rows) | {host}
    for p, neighbors in graph.items():
        for q, hits in neighbors.items():
            if p >= q or not hits or p not in members or q not in members:
                continue
            refs, exterior = [], []
            for h in hits:
                ref = len(joints)
                beyond = float(h["point"] @ outward) > plane + tol.COPLANAR_MM
                joints.append(dict(witness=h, exterior=beyond,
                                   downwardBroadFaces=[i for i,f in zip(h["parts"],h["faces"])
                                                       if f in downward.get(i, ())]))
                refs.append(ref)
                if beyond:
                    exterior.append(ref)
                for pid in (p,q):
                    (outside if beyond else inside)[pid].append(ref)
            if exterior:
                furthest = max(exterior, key=lambda i:joints[i]["witness"]["point"] @ outward)
                highest = max(exterior, key=lambda i:joints[i]["witness"]["point"][2])
                joints[furthest]["outermostOnPair"] = True
                joints[highest]["highestExteriorOnPair"] = True
            reaches = [a for a,b in ((p,q),(q,p)) if a in extents and b in extents
                       and extents[a] >= extents[b] - tol.COPLANAR_MM]
            for ref in refs:
                joints[ref]["reachesPeerEnd"] = reaches
    for pid, outer in outside.items():
        if orientations.get(pid) != "RISING_OUTWARD":
            continue
        for ref in outer:
            height = joints[ref]["witness"]["point"][2]
            joints[ref].setdefault("lowerContacts", {})[pid] = [
                i for i in inside[pid] if joints[i]["witness"]["point"][2] < height - tol.COPLANAR_MM]
    return dict(host=host, side=sign, directions=orientations, panels=panels, contacts=joints)
