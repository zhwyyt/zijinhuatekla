"""One exterior carrier with independent witnessed returns to the same beam."""
from collections import Counter, defaultdict


def _paths(record):
    host = record["host"]
    side = record["side"]
    directions, panels, contacts = record["directions"], record["panels"], record["contacts"]
    graph = defaultdict(lambda: defaultdict(list))
    for ref, joint in enumerate(contacts):
        a,b = joint["witness"]["parts"]
        graph[a][b].append(ref)
        graph[b][a].append(ref)

    for pid, root_refs in graph.get(host, {}).items():
        root = contacts[root_refs[0]]["witness"]
        if panels.get(pid) == "TRANSVERSE":
            for shelf, refs in graph[pid].items():
                if panels.get(shelf) != "HORIZONTAL":
                    continue
                for ref in refs:
                    joint = contacts[ref]
                    if joint["exterior"] and shelf in joint["downwardBroadFaces"]:
                        yield dict(kind="SHELF", carrier=shelf, support=pid, host=host,
                                   side=side, witnesses=[root, joint["witness"]])
                        break
        if directions.get(pid) != "TRANSVERSE":
            continue
        rails, braces = {}, {}
        for other, refs in graph[pid].items():
            for ref in refs:
                joint = contacts[ref]
                if (directions.get(other) == "LONGITUDINAL" and joint.get("outermostOnPair")
                        and other in joint["reachesPeerEnd"]):
                    rails[other] = joint["witness"]
                if directions.get(other) != "RISING_OUTWARD" or not joint.get("highestExteriorOnPair"):
                    continue
                for lower in joint.get("lowerContacts", {}).get(other, []):
                    witness = contacts[lower]["witness"]
                    base = next(p for p in witness["parts"] if p != other)
                    if base == host:
                        braces[other] = [joint["witness"], witness]
                    elif base in panels and base in graph[host]:
                        braces[other] = [joint["witness"], witness, contacts[graph[host][base][0]]["witness"]]
                    if other in braces:
                        break
        for rail,end in rails.items():
            for brace,chain in braces.items():
                yield dict(kind="FRAME", carrier=rail, arm=pid, support=brace, host=host,
                           side=side, witnesses=[root,end,*chain])


def group_supports(assembly, relations, occupied):
    paths = (path for record in relations for path in _paths(record))
    by_carrier = defaultdict(dict)
    for path in paths:
        if path.get("witnesses"):
            key = path["carrier"], path["host"], path["side"], path["kind"]
            by_carrier[key][path.get("arm"),path["support"]] = path

    candidates = []
    for (carrier,host,side,kind), distinct in sorted(by_carrier.items()):
        supports = list(distinct.values())
        if len(supports) < 2:
            continue
        framed = kind == "FRAME"
        roles = {carrier:"承托架外沿件" if framed else "承托架托板"}
        for path in supports:
            roles[path["support"]] = "承托架斜撑" if framed else "承托架肋板"
            if framed:
                roles[path["arm"]] = "承托架横杆"
        if len(roles) != 1 + len(supports) * (2 if framed else 1) or occupied & roles.keys():
            continue
        candidates.append(dict(assembly=assembly,carrier=carrier,host=host,side=side,
                               kind=kind,roles=roles,supports=supports))
    claims = Counter(p for g in candidates for p in g["roles"])
    return [g for g in candidates if all(claims[p]==1 for p in g["roles"])]
