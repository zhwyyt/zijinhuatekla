"""Follow connected material in longitudinal sections before assigning a section name."""
from collections import defaultdict
from shapely.geometry import shape

from ...geometry_facts.sections import exposed_members, longitudinal_plate, seam_limits, seams_continue
from ... import tolerances as tol


def direct_replacement(before, after, bridge, end_pairs):
    """Every exchanged plate needs a unique opposing end land and continuous occupation."""
    lost, gained = before-after, after-before
    if not lost or len(lost) != len(gained):
        return False
    pairs = [(a,b) for a in lost for b in gained if (a,b) in end_pairs]
    # Corner contacts may touch a neighbouring wall as well. Each
    # replacement must be the unique strongest land at BOTH ends.
    if pairs:
        pairs = [(a,b) for a,b in pairs if all(end_pairs[a,b] > end_pairs[x,y]
                 for x,y in pairs if (a,b)!=(x,y) and (a==x or b==y))]
    if len(pairs)!=len(lost) or {a for a,b in pairs}!=lost or {b for a,b in pairs}!=gained:
        return False
    if any(f["issues"] or not (before & after) <= f["sections"].keys() for f in bridge):
        return False
    if any(any(a not in f["sections"] and b not in f["sections"] for a,b in pairs) for f in bridge):
        return False
    return True


def connected_runs(runs, frames, end_pairs):
    # Compare independently witnessed groups before nominating any plate as MAIN.
    neighbours = {members:set() for members,_,_ in runs}
    for before, before_idx, _ in runs:
        for after, after_idx, _ in runs:
            if before_idx[-1] >= after_idx[0]:
                continue
            bridge = frames[before_idx[-1]:after_idx[0]+1]
            if not direct_replacement(before, after, bridge, end_pairs):
                continue
            neighbours[before].add(after)
            neighbours[after].add(before)
    groups = []
    unseen = set(neighbours)
    while unseen:
        pending = [unseen.pop()]
        component = set(pending)
        while pending:
            new = neighbours[pending.pop()] & unseen
            unseen -= new
            component.update(new)
            pending.extend(new)
        selected = [run for run in runs if run[0] in component]
        groups.append((sum(run[2] for run in selected), selected))
    groups.sort(key=lambda item:-item[0])
    return groups


def longitudinal_body(scan, group, normals, links, end_pairs=()):
    """Compare longitudinal chains witnessed by repeated sections and direct end lands."""
    axis = scan["direction"]
    longitudinal = {m["partId"] for m in group["members"].values()
                    if longitudinal_plate(axis, normals.get(m["partId"], []))}
    frames = scan["frames"]
    if not longitudinal or len(frames)<2:
        return []
    geoms = [{} for _ in frames]
    def geometry(i, members):
        for pid in members:
            if pid not in geoms[i]:
                geoms[i][pid] = shape(frames[i]["sections"][pid])
        return {p:geoms[i][p] for p in members}

    witnesses = defaultdict(list)
    for i, frame in enumerate(frames):
        ids = frame["sections"].keys()
        if frame["issues"] or not ids or not ids <= longitudinal:
            continue
        outer = exposed_members(geometry(i, ids), links)
        if outer:
            witnesses[outer].append(i)
    # Isolated observations and short coincident attachments cannot seed a body.
    runs = []
    through_plates = []
    for members, indices in witnesses.items():
        clean = sum(frames[b]["stationMm"]-frames[a]["stationMm"]
                    for a,b in zip(indices,indices[1:]) if b==a+1)
        if clean <= tol.SNAP_MM:
            continue
        if len(members) == 1:
            observed = sorted(i for outer,stations in witnesses.items() if members <= outer for i in stations)
            span = sum(frames[b]["stationMm"]-frames[a]["stationMm"]
                       for a,b in zip(observed,observed[1:]) if b==a+1)
            if span <= (frames[-1]["stationMm"]-frames[0]["stationMm"])/2:
                continue
            # A missing middle cannot join two disconnected observations.
            if any(f["issues"] or not members <= f["sections"].keys()
                   for f in frames[observed[0]:observed[-1]+1]):
                continue
            through_plates.append(members)
        runs.append((members,indices,clean))
    if not runs:
        return []
    groups = connected_runs(runs, frames, end_pairs)
    chosen = groups[0][1]
    spine = next((p for p in through_plates if all(p<=s for s,_,_ in runs)), frozenset())
    if len(groups)>1 and groups[0][0] == groups[1][0]:
        return [spine if not f["issues"] and spine<=f["sections"].keys() else frozenset()
                for f in frames] if spine else []

    roles = [frozenset() for _ in frames]
    for members,indices,_ in chosen:
        # A smaller exterior seen farther along can witness the SAME instances
        # after their companions finish or become enclosed. It cannot add IDs.
        subsets = {m for m,_,_ in runs if m < members} if len(chosen)>1 else set()
        # Follow an independently witnessed subset only through a contiguous
        # sequence of the same instances from a station of the larger group.
        retained = {}
        for subset in subsets:
            start = None
            for j in range(len(frames)+1):
                if j<len(frames) and not frames[j]["issues"] and subset<=frames[j]["sections"].keys():
                    if start is None:
                        start = j
                    continue
                if start is not None and any(start<=k<j for k in indices) and any(
                        start<=k<j for k in witnesses[subset]):
                    for k in range(start,j):
                        retained[k] = retained.get(k,frozenset()) | subset
                start = None
        seams = {}
        for i,j in zip(indices, indices[1:]):
            if j==i+1:
                first = seam_limits(geometry(i,members))
                second = seam_limits(geometry(j,members))
                seams = {key:min(v,second[key]) for key,v in first.items() if key in second}
                break
        def visible(i):
            frame = frames[i]
            present = members & frame["sections"].keys()
            if frame["issues"] or not present:
                return frozenset()
            material = geometry(i,present)
            outer = exposed_members(material,links)
            if present==members and (outer==members or (retained.get(i) and retained[i]<=present) or
                    (set(p for pair in seams for p in pair)==members and seams_continue(material,seams))):
                return frozenset(present)
            return retained.get(i,frozenset()) & present
        supported = set(indices)
        for step in (-1,1):
            for i in indices:
                j = i+step
                while 0<=j<len(frames) and j not in supported and visible(j):
                    supported.add(j)
                    j += step
        for i in supported:
            roles[i] |= visible(i)
    roles = [members or (spine if not f["issues"] and spine<=f["sections"].keys() else frozenset())
             for members,f in zip(roles,frames)]
    support = sum(b["stationMm"]-a["stationMm"] for i,(a,b) in enumerate(zip(frames,frames[1:]))
                  if roles[i] & roles[i+1])
    stations = [f["stationMm"] for f, members in zip(frames,roles) if members]
    if not stations:
        return []
    low, high = frames[0]["stationMm"], frames[-1]["stationMm"]
    # End fittings may extend beyond both ends of the body. Require evidence
    # on both sides of the assembly and majority support within the witnessed run.
    if stations[0] > low+(high-low)/3 or stations[-1] < high-(high-low)/3:
        return []
    if support <= (stations[-1]-stations[0])/2:
        return []
    return roles
