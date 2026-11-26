"""Follow connected material in longitudinal sections before assigning a section name."""
from collections import defaultdict
from itertools import combinations

import numpy as np
from shapely.geometry import shape
from shapely.ops import unary_union
from .section_main_material import match_section, strip


def exposed_members(polygons, links):
    """Return the connected outer material. Fully enclosed longitudinal plates are internal."""
    if not polygons or any(p.geom_type != "Polygon" or p.is_empty or not p.is_valid for p in polygons.values()):
        return frozenset()
    if len(polygons) == 1:
        return frozenset(polygons)
    neighbours = {pid: set() for pid in polygons}
    gap = .1
    for a, b in combinations(polygons, 2):
        left, right = polygons[a], polygons[b]
        distance = left.distance(right)
        if distance > .1:
            if frozenset((a,b)) not in links:
                continue
            # Twice the area divided by perimeter is a lower bound on plate width.
            if distance > min(left.area/left.length, right.area/right.length):
                continue
        neighbours[a].add(b)
        neighbours[b].add(a)
        gap = max(gap, distance)
    todo = [next(iter(polygons))]
    seen = set(todo)
    while todo:
        adjacent = neighbours[todo.pop()]-seen
        seen.update(adjacent)
        todo.extend(adjacent)
    if seen != polygons.keys():
        return frozenset()
    # Close witnessed seams only for tracing the outer contour. The source
    # polygons are retained for contact, replacement and feature measurements.
    grown = {pid:p.buffer(gap/2+.00001, join_style=2) for pid,p in polygons.items()}
    shell = unary_union(list(grown.values()))
    if shell.geom_type != "Polygon":
        return frozenset()
    if not shell.interiors:
        return frozenset(polygons)
    # Overlay may recompute the outer ring a few floating-point units off
    # the original long edge. Measure shared length within a numeric band.
    exterior = shell.exterior.buffer(1e-6)
    return frozenset(pid for pid,p in grown.items()
                     if p.boundary.intersection(exterior).length > 2*gap)


def equivalent_replacement(left, right):
    a, b = set(left), set(right)
    if not a & b or not a-b or not b-a or len(a-b) != len(b-a):
        return False
    used = set()
    for pid in a-b:
        # At a thickness transition the thinner replacement may occupy only
        # a fraction of the old footprint while sharing the same seating edge.
        hits = [other for other in b-a if left[pid].intersection(right[other]).area
                > .5*min(left[pid].area, right[other].area)]
        if len(hits)!=1 or hits[0] in used:
            return False
        used.add(hits[0])
    return True


def flat_spine_roles(polygons, links):
    """Name an open section with a single spanning plate and inset ribs on both sides."""
    main = max(polygons, key=lambda pid:polygons[pid].area)
    plate = polygons[main]
    corners = np.asarray(plate.minimum_rotated_rectangle.exterior.coords)[:4]
    edges = np.roll(corners,-1,axis=0)-corners
    long = edges[np.linalg.norm(edges,axis=1).argmax()]
    width = np.linalg.norm(long)
    along = long/width
    across = np.array([-along[1],along[0]])
    middle = np.asarray(plate.centroid.coords[0])
    roles = {main:"主体宽板"}
    sides = set()
    for pid, rib in polygons.items():
        if pid==main:
            continue
        pts = np.asarray(rib.exterior.coords)-middle
        inset = pts @ along
        outward = pts @ across
        if (max(abs(inset)) >= width/2-.1 or np.ptp(inset) >= width/2
                or min(outward)<0<max(outward) or max(abs(outward))>=width/2
                or (plate.distance(rib)>.1 and frozenset((pid,main)) not in links)):
            return {}
        sides.add(np.sign(outward.mean()))
        roles[pid]="主体纵向条板"
    return roles if len(sides)==2 else {}


def longitudinal_body(scan, group, normals, links):
    """Use unobstructed cross sections to seed and trace a dominant plate assembly."""
    axis = scan["direction"]
    longitudinal = {m["partId"] for m in group["members"].values()
                    if any(abs(np.dot(axis,n)) <= np.sin(np.radians(20))
                           for n in normals.get(m["partId"], []))}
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
        if clean <= .1:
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
    runs.sort(key=lambda r:-r[2])
    chosen = [runs[0]]
    for other, js, _ in chosen:
        for members, indices, clean in runs:
            if any(members==s for s,_,_ in chosen):
                continue
            if indices[-1]<js[0]:
                i,j=indices[-1],js[0]
            elif js[-1]<indices[0]:
                i,j=indices[0],js[-1]
            else:
                continue
            if equivalent_replacement(geometry(i,members),geometry(j,other)) and all(
                    not f["issues"] and (members & other) <= f["sections"].keys()
                    for f in frames[min(i,j):max(i,j)+1]):
                chosen.append((members,indices,clean))
    witnessed_corners = {}
    for members,indices,_ in chosen:
        if len(members)!=4:
            continue
        previous = None
        for i in indices:
            strips = [strip(pid,p) for pid,p in geometry(i,members).items()]
            matches = match_section(strips,"BOX",links,None,None) if all(strips) else []
            corners = {frozenset(j["parts"]) for j in matches[0][2]} if matches else set()
            if corners and previous==(i-1,corners):
                witnessed_corners[members] = corners
                break
            previous = (i,corners)

    def still_outer(i,members):
        material = geometry(i,members)
        if exposed_members(material,links)==members:
            return True
        if members not in witnessed_corners or any(p.geom_type!="Polygon" for p in material.values()):
            return False
        strips = [strip(pid,p) for pid,p in material.items()]
        matches = match_section(strips,"BOX",links,None,None,witnessed_corners[members]) if all(strips) else []
        return any({frozenset(j["parts"]) for j in m[2]}==witnessed_corners[members] for m in matches)

    roles = []
    spine = next((p for p in through_plates if all(p<=s for s,_,_ in runs)), frozenset())
    for i, frame in enumerate(frames):
        found = [m for m,_,_ in chosen if not frame["issues"] and m<=frame["sections"].keys()
                 and still_outer(i,m)]
        observed_spine = spine if not frame["issues"] and spine <= frame["sections"].keys() else frozenset()
        roles.append(found[0] if len(found)==1 else observed_spine)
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
    if sum(c for _,_,c in chosen) <= max((c for m,_,c in runs if all(m!=s for s,_,_ in chosen)), default=0):
        return [spine & members for members in roles] if spine else []
    return roles
