"""Station evidence for plates inside established wall groups."""
import numpy as np
from shapely.geometry import LineString, Point, Polygon, shape
from shapely.ops import unary_union

from .sections import cavity_facts, polygons, strip_facts
from .. import tolerances as tol


def enclosed_cells(walls):
    """Closed hollows of the body section at one station, whatever the walls are made of."""
    union = unary_union(list(walls.values())).buffer(tol.SNAP_MM).buffer(-tol.SNAP_MM)
    return [Polygon(ring) for part in polygons(union) for ring in part.interiors
            if Polygon(ring).area > tol.AREA_PRESENT_MM2]


def has_box_cells(ledger, sections):
    """A built-up box, a composite body with a box segment, or any body whose section encloses a
    hollow at some station (a rolled tube as well as welded walls)."""
    if ledger["system"] == "BOX" or any(s["sectionType"] == "BOX" for s in ledger.get("bodySegments") or []):
        return True
    scans = [sections["primary"], *sections["local"]]
    lookup = [{f["stationMm"]: f for f in scan["frames"]} for scan in scans]
    return any(enclosed_cells({i: shape(lookup[f["scan"]][f["stationMm"]]["sections"][i]) for i in f["roles"]})
               for f in ledger["frames"] if f["roles"])


def internal_plate_section_facts(ledger, sections, plates, contact_hosts, stacked=None):
    """Measure cavity divisions, terminal wall seats, cross-panel supports and their stations.

    `stacked` maps a plate to the plates in face contact with it. A transverse plate's cell
    coverage includes the transverse plates stacked on its faces: an electroslag diaphragm stops
    short of two walls and the bars on both of its faces close those channels.
    """
    scans = [sections["primary"], *sections["local"]]
    lookup = [{f["stationMm"]: f for f in scan["frames"]} for scan in scans]
    complete = [[f["stationMm"] for f in ledger["frames"] if f["roles"] and f["scan"] == k]
                for k in range(len(scans))]
    facts = {pid: dict(cellSplits=[], wallSeats=[], capRuns=[], transverseCoverage=[]) for pid in plates}
    if not has_box_cells(ledger, sections):
        return facts
    tee_runs = {}
    best_runs = {}
    for index, frame in enumerate(ledger["frames"]):
        roles = frame["roles"]
        if not roles:
            continue
        k, station = frame["scan"], frame["stationMm"]
        scan = scans[k]
        axis, uv = np.asarray(scan["direction"]), np.asarray(scan["basis"])
        cuts = lookup[k][station]["sections"]
        walls = {i:shape(cuts[i]) for i in roles}
        cavity = cavity_facts(walls)
        cells = [cavity] if cavity is not None and cavity.area > tol.AREA_PRESENT_MM2 else []
        if not cells:
            # Walls that are not separate strips (a rolled tube): take the hollow itself.
            cells = enclosed_cells(walls)
            cavity = unary_union(cells) if cells else cavity
        transverse, longitudinal = [], []
        for pid in cuts.keys() & plates.keys() - roles.keys():
            plate = plates[pid]
            cosine = abs(plate["normal"] @ axis)
            if cosine >= tol.ALIGNED_COS_20:
                transverse.append(pid)
            elif cosine <= tol.PERP_COS_12:
                longitudinal.append(pid)
        def record(pid, field, hosts, **evidence):
            facts[pid][field].append(dict(scan=k, frame=index, stationMm=station, hosts=sorted(hosts), **evidence))

        # Split once per spanning plate, then allow subsequent plates to span an
        # established subcell. A disconnected internal frame cannot create a cell.
        remaining = set(longitudinal)
        closed = all(j["gapMm"] <= tol.JOINT_CLOSED_GAP_MM for j in frame.get("joints", []))
        while cells and closed:
            changed = False
            for pid in sorted(remaining):
                cut = shape(cuts[pid])
                band = strip_facts(pid, cut)
                if not band:
                    continue
                for j, cell in enumerate(cells):
                    if cut.difference(cell.buffer(tol.SNAP_MM)).area > tol.AREA_PRESENT_MM2:
                        continue
                    pieces = [p for p in polygons(cell.difference(cut.buffer(tol.SNAP_MM)))
                              if p.area > tol.AREA_PRESENT_MM2 and p.buffer(-tol.SNAP_MM).area > tol.AREA_PRESENT_MM2]
                    if len(pieces) == 2:
                        touching = [w for w, poly in walls.items() if poly.distance(cut) <= tol.PLATE_TOUCH_MM]
                        record(pid, "cellSplits", touching)
                        cells[j:j+1] = pieces
                        remaining.remove(pid)
                        changed = True
                        break
            if not changed:
                break
        bands = {pid: strip_facts(pid, shape(cuts[pid])) for pid in sorted(remaining)}
        for pid, band in bands.items():
            if not band or not cells or np.ptp(plates[pid]["points"] @ axis) < band["length"]:
                continue
            if not any(cell.covers(Point(band["center"])) for cell in cells):
                continue
            for wid, wall in walls.items():
                host = strip_facts(wid, wall)
                if not host or abs(host["axis"] @ band["axis"]) > tol.PERP_COS_12:
                    continue
                distances = sorted(Point(end).distance(wall) for end in band["ends"])
                allowance = min(host["width"],band["width"])/2
                if distances[0] <= allowance and distances[1] > band["width"]:
                    record(pid, "wallSeats", [wid], tipGapMm=distances[0])
                if distances[0] > min(host["width"],band["width"])/2:
                    continue
                free = max(band["ends"], key=lambda p: Point(p).distance(wall))
                if Point(free).distance(wall) < band["length"]/2:
                    continue
                for cap, cover in bands.items():
                    if (not cover or abs(cover["axis"] @ band["axis"]) > tol.PERP_COS_12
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
                    if coverage >= max(.5*span, 2*band["width"]):
                        proof = dict(wall=wid, stem=pid, cap=cap, intervalsMm=[pair.copy() for pair in intervals],
                                     coverageMm=coverage, scan=k, wallGapMm=distances[0], capFaceOffsetMm=cap_gap)
                        # Coverage is cumulative; ties keep the earliest witness.
                        previous_proof = best_runs.get(key)
                        if previous_proof is None or coverage > previous_proof["coverageMm"]:
                            best_runs[key] = proof
        for pid in transverse:
            plate = plates[pid]
            uv_points = (plate["outline"]-scan["origin"]) @ uv
            footprint = Polygon(uv_points)
            # The outer ring defines the partition boundary even for a holed diaphragm.
            # Explicitly require host material on both sides of the plate, or, for a cap set into
            # the box end, the plate's own section at the last complete station.
            ends = (plate["points"]-scan["origin"]) @ axis
            first, last = min(complete[k]), max(complete[k])
            inside = first < min(ends)-tol.SNAP_MM and last > max(ends)+tol.SNAP_MM
            at_end = not inside and station in (first, last) and (
                min(ends)+tol.SNAP_MM < last <= max(ends)+tol.SNAP_MM
                or min(ends)-tol.SNAP_MM <= first < max(ends)-tol.SNAP_MM)
            if at_end:
                footprint = shape(cuts[pid])
            if not (inside or at_end) or not footprint.is_valid:
                continue
            # Only smaller stacked plates close gaps: a bar borrows nothing from the diaphragm.
            own, closers = footprint, []
            for other in sorted((stacked or {}).get(pid, ())):
                if other in plates and abs(plates[other]["normal"] @ axis) >= tol.ALIGNED_COS_20:
                    shadow = Polygon((plates[other]["outline"]-scan["origin"]) @ uv)
                    if shadow.is_valid and shadow.area < own.area:
                        footprint = footprint.union(shadow)
                        closers.append(other)
            for cell in cells:
                if (footprint.intersection(cell).area < tol.INNER_PLATE_COVER_RATIO*cell.area
                        or footprint.difference(cell.buffer(tol.SNAP_MM)).area > tol.INNER_PLATE_SPILL_RATIO*cell.area):
                    continue
                # A large floating plate can cover most of the section. Require
                # its actual peripheral extent to reach the surrounding boundaries.
                corners = list(cell.exterior.coords)
                sides = [LineString([a,b]) for a,b in zip(corners,corners[1:])]
                supported = []
                rooted = (contact_hosts or {}).get(pid, set()) & walls.keys()
                # Weld gaps can keep the panel off the walls; its stacked bars rest on them.
                via_bars = set().union(*((contact_hosts or {}).get(c, set()) for c in closers)) & walls.keys() - rooted
                for side in sides:
                    if (side.length < tol.INNER_PLATE_EDGE_RATIO*cell.length or
                            side.intersection(footprint.buffer(tol.INNER_PLATE_EDGE_BUFFER_MM)).length < tol.INNER_PLATE_EDGE_RATIO*side.length):
                        continue
                    vector = np.diff(np.asarray(side.coords),axis=0)[0]
                    supported.append(vector/side.length)
                normals = []
                for wid in sorted(rooted | via_bars):
                    wall = strip_facts(wid,walls[wid])
                    if not wall or footprint.distance(walls[wid]) > wall["width"]/2:
                        continue
                    direction = wall["center"]-np.array(cell.centroid.coords[0])
                    normals.append((wid, direction/np.linalg.norm(direction)))
                opposed = sorted({w for j,(a,u) in enumerate(normals) for b,v in normals[j+1:]
                                  if u@v < -tol.OPPOSED_COS_20 for w in (a,b)})
                # The panel crosses this cavity and the box continues on both sides; a cap at the
                # box end must itself rest on two opposed walls.
                if opposed or (not at_end and any(a@b < -tol.OPPOSED_COS_20
                                                  for j,a in enumerate(supported) for b in supported[j+1:])):
                    extra = {"stackedIds": closers} if closers else {}
                    extra.update({"opposedRootIds": opposed} if opposed else {})
                    extra.update({"stackedRootIds": sorted(via_bars)} if via_bars else {})
                    extra.update({"bodyEnd": True} if at_end else {})
                    record(pid, "transverseCoverage", roles, boundarySides=len(supported),
                           rootIds=sorted(rooted), **extra,
                           cavityCoverage=footprint.intersection(cell).area/cell.area)
                    break
    for proof in best_runs.values():
        for pid in (proof["stem"], proof["cap"]):
            facts[pid]["capRuns"].append(proof)
    return facts
