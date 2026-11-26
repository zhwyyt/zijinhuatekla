"""Evaluate internal partitions and ribs against the measured local body sections."""
from collections import defaultdict

import numpy as np
from shapely.geometry import LineString, Point, Polygon, shape
from shapely.ops import unary_union

from .native_section_trial import polygons
from .section_main_material import strip


def cavity_of(walls):
    # Inner supporting lines of the four already identified wall strips.
    outer = unary_union(list(walls.values())).convex_hull
    center = np.asarray(outer.centroid.coords[0])
    length = outer.length
    cavity = outer
    for pid, wall in walls.items():
        band = strip(pid, wall)
        if not band:
            return Polygon()
        tangent = band["axis"]
        inward = np.array([-tangent[1], tangent[0]])
        if (center-band["center"]) @ inward < 0:
            inward = -inward
        edge = band["center"] + inward*band["width"]/2
        a, b = edge-length*tangent, edge+length*tangent
        cavity = cavity.intersection(Polygon([a,b,b+length*inward,a+length*inward]))
    return cavity


def section_findings(ledger, sections, plates, weld_hosts=None, contact_hosts=None):
    scans = [sections["primary"], *sections["local"]]
    lookup = [{f["stationMm"]: f for f in scan["frames"]} for scan in scans]
    complete = [[f["stationMm"] for f in ledger["frames"] if f["roles"] and f["scan"] == k]
                for k in range(len(scans))]
    findings = defaultdict(lambda: defaultdict(list))
    tee_runs = {}
    excluded = {p["partId"] for p in ledger.get("parts", []) if p.get("nestedEvidence")}
    for index, frame in enumerate(ledger["frames"]):
        roles = frame["roles"]
        if not roles:
            continue
        k, station = frame["scan"], frame["stationMm"]
        scan = scans[k]
        axis, uv = np.asarray(scan["direction"]), np.asarray(scan["basis"])
        cuts = lookup[k][station]["sections"]
        walls = {i:shape(cuts[i]) for i in roles}
        cavity = cavity_of(walls) if ledger["system"] == "BOX" else None
        cells = [cavity] if cavity is not None and cavity.area > .01 else []
        transverse, longitudinal = [], []
        for pid in cuts.keys() & plates.keys() - roles.keys():
            plate = plates[pid]
            cosine = abs(plate["normal"] @ axis)
            if cosine >= .94:
                transverse.append(pid)
            elif cosine <= .20:
                longitudinal.append(pid)
        def record(pid, role, hosts, **evidence):
            findings[pid][role].append(dict(scan=k, frame=index, stationMm=station, hosts=sorted(hosts), **evidence))

        # Split once per spanning plate, then allow subsequent plates to span an
        # established subcell. A disconnected internal frame cannot create a cell.
        remaining = set(longitudinal)
        closed = all(j["gapMm"] <= .1 for j in frame.get("joints", []))
        while cells and closed:
            changed = False
            for pid in sorted(remaining):
                cut = shape(cuts[pid])
                band = strip(pid, cut)
                if not band:
                    continue
                for j, cell in enumerate(cells):
                    if cut.difference(cell.buffer(.1)).area > .01:
                        continue
                    pieces = [p for p in polygons(cell.difference(cut.buffer(.1)))
                              if p.area > .01 and p.buffer(-.1).area > .01]
                    if len(pieces) == 2:
                        touching = [w for w, poly in walls.items() if poly.distance(cut) <= .1]
                        record(pid, "纵向分腔板", touching)
                        cells[j:j+1] = pieces
                        remaining.remove(pid)
                        changed = True
                        break
            if not changed:
                break
        bands = {pid: strip(pid, shape(cuts[pid])) for pid in sorted(remaining)}
        for pid, band in bands.items():
            if not band or not cells or np.ptp(plates[pid]["points"] @ axis) < band["length"]:
                continue
            if not any(cell.covers(Point(band["center"])) for cell in cells):
                continue
            for wid, wall in walls.items():
                host = strip(wid, wall)
                if not host or abs(host["axis"] @ band["axis"]) > .20:
                    continue
                distances = sorted(Point(end).distance(wall) for end in band["ends"])
                welded = wid in (weld_hosts or {}).get(pid, ())
                allowance = min(host["width"],band["width"])/2 if welded else .1
                if distances[0] <= allowance and distances[1] > band["width"]:
                    record(pid, "纵向加劲", [wid], tipGapMm=distances[0], modelWeld=welded)
                if pid in excluded or distances[0] > min(host["width"],band["width"])/2:
                    continue
                free = max(band["ends"], key=lambda p: Point(p).distance(wall))
                if Point(free).distance(wall) < band["length"]/2:
                    continue
                for cap, cover in bands.items():
                    if (not cover or cap in excluded or abs(cover["axis"] @ band["axis"]) > .20
                            or not cavity.covers(Point(cover["center"]))):
                        continue
                    # The free end lands inside the cap with material on BOTH sides.
                    offset = free-cover["center"]
                    along = abs(offset @ cover["axis"])
                    across = abs(offset @ np.array([-cover["axis"][1], cover["axis"][0]]))
                    cap_gap = abs(across-cover["width"]/2)
                    if (along+band["width"]/2 >= cover["length"]/2
                            or cap_gap > min(band["width"],cover["width"])/2):
                        continue
                    key = (k,wid,pid,cap)
                    previous, intervals = tee_runs.get(key, (None, []))
                    if previous == index-1:
                        intervals[-1][1] = station
                    else:
                        intervals.append([station, station])
                    tee_runs[key] = index, intervals
                    coverage = sum(abs(b-a) for a,b in intervals)
                    span = max(np.ptp(plates[i]["points"]@axis) for i in (pid,cap))
                    if coverage < max(.5*span, 2*band["width"]):
                        continue
                    proof = dict(orientation="纵向", wall=wid, stem=pid, cap=cap,
                                 intervalsMm=[pair.copy() for pair in intervals], coverageMm=coverage,
                                 scan=k, wallGapMm=distances[0],
                                 capFaceOffsetMm=cap_gap)
                    for i in (pid,cap):
                        if coverage > findings[i].get("teeRib", {}).get("coverageMm", 0):
                            findings[i]["teeRib"] = proof
        for pid in transverse:
            plate = plates[pid]
            uv_points = (plate["outline"]-scan["origin"]) @ uv
            footprint = Polygon(uv_points)
            if not footprint.is_valid:
                continue
            # The outer ring defines the partition boundary even for a holed diaphragm.
            # Explicitly require host material on both sides of the plate.
            ends = (plate["points"]-scan["origin"]) @ axis
            if not (min(complete[k]) < min(ends)-.1 and max(complete[k]) > max(ends)+.1):
                continue
            for cell in cells:
                if (footprint.intersection(cell).area < .85*cell.area
                        or footprint.difference(cell.buffer(.1)).area > .02*cell.area):
                    continue
                # A large floating plate can cover most of the section. Require
                # its actual peripheral extent to reach the surrounding boundaries.
                corners = list(cell.exterior.coords)
                sides = [LineString([a,b]) for a,b in zip(corners,corners[1:])]
                supported = []
                welded = (weld_hosts or {}).get(pid, set()) & walls.keys()
                rooted = welded | ((contact_hosts or {}).get(pid, set()) & walls.keys())
                for side in sides:
                    if (side.length < .1*cell.length or
                            side.intersection(footprint.buffer(.2)).length < .1*side.length):
                        continue
                    vector = np.diff(np.asarray(side.coords),axis=0)[0]
                    supported.append(vector/side.length)
                normals = []
                for wid in rooted & walls.keys():
                    wall = strip(wid,walls[wid])
                    if not wall or footprint.distance(walls[wid]) > wall["width"]/2:
                        continue
                    direction = wall["center"]-np.array(cell.centroid.coords[0])
                    normals.append(direction/np.linalg.norm(direction))
                # The panel crosses this cavity and the box continues on both sides.
                # A model weld to a local wall establishes assembly membership directly.
                if (welded or any(a@b < -.94 for j,a in enumerate(supported) for b in supported[j+1:])
                        or any(a@b < -.94 for j,a in enumerate(normals) for b in normals[j+1:])):
                    record(pid, "横向内隔板", roles, boundarySides=len(supported),
                           rootIds=sorted(rooted), weldedWallIds=sorted(welded),
                           cavityCoverage=footprint.intersection(cell).area/cell.area)
                    break
    return findings


def compound_ribs(findings, plates, attachment, axis):
    """The edge of a rooted longitudinal rib supports the broad face of a second plate."""
    confirmed = {p for p, roles in findings.items() if sustained(roles.get("纵向加劲", []))}
    result = {}
    for pair in attachment["betweenAttachments"]:
        for index, root in enumerate(pair["parts"]):
            member = pair["parts"][1-index]
            if root not in confirmed or member not in plates or member in confirmed:
                continue
            a,b = plates[root],plates[member]
            if (abs(a["normal"]@b["normal"]) > .20 or abs(b["normal"]@axis) > .20
                    or attachment["parts"][member]["spatialState"] != "主体包络内"):
                continue
            reach = np.ptp(b["points"]@axis)
            if reach < 2*b["thickness"]:
                continue
            for hit in pair["contacts"]:
                face = b["faces"][hit["faces"][1-index]]
                if (abs(np.dot(face["normal"],b["normal"])) >= .9999
                        and hit["areaMm2"] >= .75*a["thickness"]*reach):
                    result[member] = dict(orientation="纵向", supportedRib=root, faces=hit["faces"],
                                          overlapAreaMm2=hit["areaMm2"])
    return result


def sustained(hits):
    """Two consecutive measured frames of the same scan and a common reference."""
    for first, second in zip(hits, hits[1:]):
        if (first["scan"] == second["scan"] and first["frame"]+1 == second["frame"]
                and first["hosts"] == second["hosts"]):
            return [first, second]
    return []
