"""Planar section kernel shared by part and assembly measurements."""
from collections import defaultdict
from itertools import combinations, product

from .. import tolerances as tol

import numpy as np
from shapely.affinity import affine_transform, translate
from shapely.geometry import LineString, MultiPoint, Point, Polygon, mapping, shape
from shapely.ops import polygonize_full, unary_union

NUM = 1e-6
PLANE_TOL = tol.SNAP_MM


def polygons(geometry):
    if isinstance(geometry, Polygon):
        return [geometry] if not geometry.is_empty else []
    return [p for g in getattr(geometry, "geoms", []) for p in polygons(g)]


def line_segments(geometry):
    if isinstance(geometry, LineString):
        return [geometry] if geometry.length > NUM else []
    return [line for g in getattr(geometry, "geoms", []) for line in line_segments(g)]


def basis(normal):
    ref = np.eye(3)[np.argmin(np.abs(normal))]
    u = np.cross(normal, ref)
    u /= np.linalg.norm(u)
    return np.stack([u, np.cross(normal, u)], axis=1)


def slice_part(part, origin, direction, station):
    """Intersect finite face material regions; preserve holes by parity."""
    origin, direction = np.asarray(origin), np.asarray(direction)
    uv = basis(direction)
    segments = []
    for face in part["faces"]:
        n, o = face["normal"], face["origin"]
        hits = []
        distances = [(loop-origin) @ direction - station for loop in face["loops"]]
        if all(np.max(np.abs(d)) < NUM for d in distances):
            return {"state": "COPLANAR_STATION", "geometry": Polygon()}
        for loop, ds in zip(face["loops"], distances):
            for a, b, da, db in zip(loop, np.roll(loop, -1, axis=0), ds, np.roll(ds, -1)):
                if abs(da) < 1e-10:
                    hits.append(a)
                if (da < 0 < db) or (db < 0 < da):
                    hits.append(a + (b-a)*(da/(da-db)))
        tangent = np.cross(n, direction)
        if len(hits) < 2 or np.linalg.norm(tangent) < 1e-10:
            continue
        ordered = []
        for hit in sorted(hits, key=lambda p: float(p @ tangent)):
            if not ordered or np.linalg.norm(hit-ordered[-1]) > NUM:
                ordered.append(hit)
        for a, b in zip(ordered, ordered[1:]):
            midpoint = ((a+b)/2-o) @ face["uv"]
            if not face["region"].covers(Point(midpoint)):
                continue
            points = (np.array([a, b])-origin) @ uv
            points = np.round(points / NUM) * NUM
            if np.linalg.norm(points[0]-points[-1]) > NUM:
                segments.append(LineString(points))
    if not segments:
        return {"state": "NO_INTERSECTION", "geometry": Polygon()}
    net = unary_union(segments)
    cells, cuts, dangles, invalid = polygonize_full(net)
    if cuts.length + dangles.length + invalid.length > 4*NUM:
        return {"state": "OPEN_SECTION", "geometry": Polygon(), "openLengthMm": cuts.length+dangles.length+invalid.length}
    # Every cell is bounded by section lines; ray parity against ALL source
    # boundaries distinguishes material cells from void cells (including holes).
    edges = [(np.array(a), np.array(b)) for line in line_segments(net)
             for a, b in zip(list(line.coords), list(line.coords)[1:])]
    material = []
    for cell in polygons(cells):
        point = cell.representative_point()
        crossings = sum(1 for a, b in edges if (a[1] > point.y) != (b[1] > point.y)
                        and point.x < a[0] + (point.y-a[1])*(b[0]-a[0])/(b[1]-a[1]))
        if crossings % 2:
            material.append(cell)
    if not material:
        return {"state": "EMPTY_MATERIAL_UNRESOLVED", "geometry": Polygon()}
    return {"state": "SECTION_READY", "geometry": unary_union(material)}


def section_evidence(part_sections):
    union = unary_union(list(part_sections.values()))
    components = []
    for component in sorted(polygons(union), key=lambda p: (-p.area, p.bounds)):
        # Exterior alone does not prove a main wall. Inner plate ends can also
        # touch it, so persist lengths without assigning manufacturing roles.
        exterior = component.exterior
        interiors = unary_union([LineString(ring.coords) for ring in component.interiors])
        contributors = []
        for part_id, section in part_sections.items():
            overlap = section.intersection(component).area
            if overlap > NUM*NUM:
                contributors.append({"partId": part_id, "materialAreaMm2": overlap,
                                     "exteriorLengthMm": section.boundary.intersection(exterior).length,
                                     "interiorLengthMm": section.boundary.intersection(interiors).length})
        components.append({"materialAreaMm2": component.area, "cavityCount": len(component.interiors),
                           "cavityAreaMm2": sum(Polygon(r).area for r in component.interiors),
                           "geometry": mapping(component), "contributors": contributors})
    return components


def sample(assembly, origin, axis, events, span=None):
    parts=assembly["parts"]
    extents={}
    for p in parts:
        if "points" not in p:
            continue
        proj=(p["points"]-origin)@axis
        extents[p["partId"]]=(float(proj.min()),float(proj.max()))
    scan = dict(origin=origin.tolist(),direction=axis.tolist(),basis=basis(axis).tolist(),frames=[])
    if not extents:
        return scan
    low,high=span or (min(a for a,b in extents.values()),max(b for a,b in extents.values()))
    # Sample each nonempty part's projected range, including thin transverse plates.
    probes={max(low,a)+(min(high,b)-max(low,a))/2 for a,b in extents.values() if min(high,b)>max(low,a)}
    probes.update(np.arange(low+50,high,100))
    for x in events:
        probes.update([x-1,x+1])
    probes.update((x+y)/2 for x,y in zip(sorted(events),sorted(events)[1:]) if y-x>2)
    for p in parts:
        if p["state"] != "PLANAR_SHELL_READY" and p["partId"] in extents:
            probes.update(extents[p["partId"]])
    frames = scan["frames"]
    for requested in sorted({round(float(x),6) for x in probes if low<round(float(x),6)<high}):
        # For degeneracy at a vertex use a nearby plane, keeping its actual station.
        for delta in (0,.013,-.013):
            station=float(requested+delta)
            if not low<station<high:
                continue
            sections,issues={},{}
            for part in parts:
                pid=part["partId"]
                a,b=extents.get(pid, (-np.inf, np.inf))
                if part["state"] != "PLANAR_SHELL_READY":
                    if part.get("impactUnknown") or a-NUM <= station <= b+NUM or a-NUM <= requested <= b+NUM:
                        issues[pid] = part["reason"]
                    continue
                if not a<station<b:
                    continue
                hit=slice_part(part,origin,axis,station)
                if hit["state"]=="SECTION_READY":
                    sections[pid]=mapping(hit["geometry"])
                elif hit["state"]!="NO_INTERSECTION":
                    issues[pid]=hit["state"]
            if not issues or any(p["partId"] in issues and p["state"] != "PLANAR_SHELL_READY" for p in parts):
                break
        frames.append(dict(requestedMm=float(requested),stationMm=station,sections=sections,issues=issues))
    return scan


def stable_sections(pid, part, scan, *, intervals=None):
    axis = np.asarray(scan["direction"])
    segment = scan.get("profileSegment", {})
    if segment.get("partId") == pid:
        path = np.subtract(segment["end"],segment["start"])
    else:
        path = np.subtract(part["native"]["pathEnd"], part["native"]["pathStart"])
    # The upstream direction group may include slightly inclined profiles.
    # Their cross-section moves sideways as the scan advances.
    drift = (path @ scan["basis"]) / (path @ axis)
    stable = {}
    previous = None
    for index, frame in enumerate(scan["frames"]):
        raw = frame["sections"].get(pid)
        if raw is None or frame["issues"]:
            previous = None
            continue
        section = shape(raw)
        if section.geom_type != "Polygon" or section.is_empty:
            previous = None
            continue
        station = frame["stationMm"]
        if previous is not None:
            start, lo, anchor = previous
            if station - lo <= tol.SNAP_MM:
                continue
            delta = drift * (station - lo)
            moved = translate(anchor, *delta)
            if (len(moved.interiors) == len(section.interiors)
                    and moved.boundary.hausdorff_distance(section.boundary) <= tol.SNAP_MM):
                stable[start] = anchor
                stable[index] = section
                if intervals is not None:
                    if intervals and intervals[-1][0] == lo:
                        intervals[-1][1] = station
                    else:
                        intervals.append([lo,station])
                continue
        previous = index, station, section
    return stable


def strip_facts(pid, geometry):
    """Measure the centerline and dimensions of one rectangular section strip."""
    bounds = np.asarray(geometry.minimum_rotated_rectangle.exterior.coords)[:4]
    edges = np.roll(bounds, -1, axis=0) - bounds
    lengths = np.linalg.norm(edges, axis=1)
    length, width = max(lengths), min(lengths)
    if width <= 0 or length < 2 * width or geometry.area < tol.STRIP_FILL_RATIO * width * length:
        return None
    axis = edges[np.argmax(lengths)] / length
    center = bounds.mean(axis=0)
    return dict(pid=pid, geometry=geometry, axis=axis, center=center,
                length=length, width=width, ends=[center-axis*length/2, center+axis*length/2])


def cavity_facts(walls):
    """Measure the interior region supported by four already identified walls."""
    outer = unary_union(list(walls.values())).convex_hull
    center = np.asarray(outer.centroid.coords[0])
    length = outer.length
    cavity = outer
    for part_id, wall in walls.items():
        band = strip_facts(part_id, wall)
        if not band:
            return Polygon()
        tangent = band["axis"]
        inward = np.array([-tangent[1], tangent[0]])
        if (center - band["center"]) @ inward < 0:
            inward = -inward
        edge = band["center"] + inward * band["width"] / 2
        first, second = edge - length * tangent, edge + length * tangent
        cavity = cavity.intersection(Polygon([first, second,
                                              second + length * inward,
                                              first + length * inward]))
    return cavity


def angle_section_dimensions(section):
    """Measure leg lengths and common thickness of a square-ended angle section."""
    if section.interiors:
        return None
    corners = np.asarray(section.simplify(tol.SNAP_MM).exterior.coords)[:-1]
    if len(corners) != 6:
        return None
    edges = np.roll(corners, -1, axis=0) - corners
    lengths = np.linalg.norm(edges, axis=1)
    if min(lengths) <= tol.SNAP_MM:
        return None
    directions = edges / lengths[:, None]
    before = np.roll(directions, 1, axis=0)
    if max(abs(np.sum(before * directions, axis=1))) > tol.PARALLEL_SIN:
        return None
    turns = before[:, 0] * directions[:, 1] - before[:, 1] * directions[:, 0]
    inner = np.flatnonzero(turns * np.sign(sum(turns)) < 0)
    if len(inner) != 1:
        return None
    _, first_leg, width, depth, second_leg, _ = np.roll(lengths, -inner[0])
    if abs(first_leg - second_leg) > tol.ANGLE_LEG_EQUAL_MM or min(width, depth) <= max(first_leg, second_leg):
        return None
    return tuple(round(float(x), 1) for x in (max(width, depth), min(width, depth),
                                                (first_leg + second_leg) / 2))


def positions(ledger,sections):
    samples=defaultdict(list)
    scans=[sections["primary"],*sections["local"]]
    for frame in ledger["frames"]:
        roles=frame["roles"]
        if not roles:
            continue
        i=frame["scan"]
        # Frame lookup is indexed by the caller for each scan.
        source=scans[i]["framesByStation"][frame["stationMm"]]
        outer=unary_union([shape(source["sections"][pid]) for pid in roles]).convex_hull
        for pid,geometry in source["sections"].items():
            if pid in roles:
                continue
            poly=shape(geometry)
            outside=poly.difference(outer).area
            samples[pid].append(dict(scan=i,stationMm=frame["stationMm"],areaMm2=poly.area,
                                     outsideMm2=outside))
    return samples


def envelope_reach(ledger, sections, parts):
    """How far each part's material vertices reach outside the body envelope.

    Each vertex is compared with the body hull of the nearest body station of every scan whose
    stations span it; a vertex inside any such hull is inside. Station samples alone can miss a
    skewed plate whose protruding corner lies between two sampled stations (T2-4GKL-1 T2-4B366).
    """
    scans = [sections["primary"], *sections["local"]]
    hulls = defaultdict(list)
    for frame in ledger["frames"]:
        if frame["roles"]:
            source = scans[frame["scan"]]["framesByStation"][frame["stationMm"]]
            hulls[frame["scan"]].append((frame["stationMm"], unary_union(
                [shape(source["sections"][pid]) for pid in frame["roles"]]).convex_hull))
    for frames in hulls.values():
        frames.sort(key=lambda item: item[0])
    reach = {}
    for pid, part in parts.items():
        vertices = part.get("localGeometry", {}).get("materialVertices")
        if not vertices or not hulls:
            continue
        points = np.asarray(vertices, float)
        best = np.full(len(points), np.inf)
        for index, frames in hulls.items():
            scan = scans[index]
            origin = np.asarray(scan["origin"], float)
            along = (points - origin) @ np.asarray(scan["direction"], float)
            uv = (points - origin) @ np.asarray(scan["basis"], float)
            stations = np.array([s for s, _ in frames])
            covered = (along >= stations[0] - tol.SNAP_MM) & (along <= stations[-1] + tol.SNAP_MM)
            for k in np.flatnonzero(covered):
                hull = frames[int(np.argmin(np.abs(stations - along[k])))][1]
                best[k] = min(best[k], hull.distance(Point(uv[k])))
        if np.isfinite(best).any():
            reach[pid] = float(best[np.isfinite(best)].max())
    return reach


def profile_path_scans(assembly, candidate, primary, lookup):
    leads = primary["components"][0]["candidateIds"]
    ids = {primary["members"][cid]["partId"] for cid in leads if primary["members"][cid]["source"] == "型材路径直段"}
    if len(ids) != 1:
        return []
    pid, = ids
    path = lookup[pid]["native"]["contourPoints"]
    scans = []
    for index, (a,b) in enumerate(zip(path,path[1:]),1):
        region_id = f"{pid}/{index}"
        group = next(g for g in candidate["groups"] if any(m["regionId"] == region_id for m in g["members"].values()))
        vector = np.subtract(b,a)
        length = np.linalg.norm(vector)
        axis = vector/length
        origin = np.asarray(candidate["origin"])
        lo = float((a-origin) @ axis)
        hi = lo + length
        scan = dict(group=group["groupId"],partIds=[pid],profileSegment=dict(partId=pid,index=index,start=a,end=b),
                    **sample(assembly,origin,axis,{lo,hi},span=(lo,hi)))
        scans.append(scan)
    return scans


def _slice_within_path(assembly, pid, unresolved, stations):
    """Cut the other parts lying wholly between the first and last path stations with the same planes.

    Sections use each station's own (lateral, vertical) frame, like the profile's material. A part
    reaching beyond either end, or failing to cut at any station, is left unsampled and so stays
    under review; it never blocks the profile itself.
    """
    first, last = stations[0], stations[-1]
    contained = []
    for part in assembly["parts"]:
        other = part["partId"]
        if other == pid or other in unresolved or part.get("points") is None:
            continue
        points = part["points"]
        if (((points - first["origin"]) @ np.asarray(first["direction"])).min() < -NUM
                or ((points - last["origin"]) @ np.asarray(last["direction"])).max() > NUM):
            continue
        contained.append(other)
        cuts = {}
        for index, station in enumerate(stations):
            origin, normal = np.asarray(station["origin"]), np.asarray(station["direction"])
            distances = (points - origin) @ normal
            if distances.min() > NUM or distances.max() < -NUM:
                continue
            hit = slice_part(part, origin, normal, 0.)
            if hit["state"] == "SECTION_READY":
                frame = np.asarray(station["basis"]).T @ basis(normal)
                cuts[index] = mapping(affine_transform(hit["geometry"], [*frame.ravel(), 0, 0]))
            elif hit["state"] != "NO_INTERSECTION":
                cuts = None
                break
        for index, section in (cuts or {}).items():
            stations[index]["sections"][other] = section
    return contained


def sections(assembly, candidate, lookup):
    origin = np.asarray(candidate["origin"])
    axis = np.asarray(candidate["nextSectionDirection"])
    if axis.shape != (3,):
        raise ValueError("缺少已支持的主体方向")
    if {pid: row["sourceSha256"] for pid, row in lookup.items()} != {
        p["partId"]: assembly["digests"][f"parts/{p['partId']}.json"] for p in assembly["parts"]
    }:
        raise ValueError("最终实体与装配实例不一致")
    unresolved = {p["partId"]:p["reason"] for p in assembly["parts"] if p["state"] != "PLANAR_SHELL_READY"}
    result = dict(positions={p["partId"]:p["position"] for p in assembly["parts"]})
    if unresolved:
        result["shellIssues"] = unresolved
    primary = next(g for g in candidate["groups"] if g["groupId"] == candidate["trialGroupOrder"][0])
    if "curvedPathId" in primary:
        pid = primary["curvedPathId"]
        if pid in unresolved:
            scan = dict(group=primary["groupId"], curvedPathId=pid, frames=[], direction=axis.tolist(),
                        origin=origin.tolist(), basis=basis(axis).tolist())
            return dict(result, primary=scan, local=[])
        fact = lookup[pid]["sectionShell"]["curvedPath"]
        if fact["state"] != "CONTINUOUS":
            raise ValueError(f"{pid} 沿弧切片缺项")
        stations = [dict(stationMm=s["stationMm"], sections={pid:s["material"]}, issues={},
                         origin=s["origin"], direction=s["direction"], basis=s["basis"], segmentIndex=s["segmentIndex"])
                    for s in fact["stations"]]
        for part in assembly["parts"]:
            if part["partId"] in unresolved:
                for station in stations:
                    points = part.get("points")
                    if points is not None:
                        distances = (points - station["origin"]) @ station["direction"]
                        if distances.min() > NUM or distances.max() < -NUM:
                            continue
                    station["issues"][part["partId"]] = part["reason"]
        contained = _slice_within_path(assembly, pid, unresolved, stations)
        scan = dict(group=primary["groupId"],curvedPathId=pid, frames=stations, containedPartIds=contained,
                    direction=primary["direction"],basis=stations[0]["basis"],
                    origin=stations[0]["origin"])
        return dict(result, primary=scan, local=[])
    path_scans = profile_path_scans(assembly,candidate,primary,lookup)
    if path_scans:
        return dict(result, primary=path_scans[0],local=path_scans[1:])
    main_regions = {(m["partId"], m["regionId"]) for m in primary["members"].values() if m["source"] == "路径"}
    events, turns = set(), []
    for group in candidate["groups"]:
        if group is primary:
            continue
        follow = {}
        for member in group["members"].values():
            for check in member.get("oppositeBoundaryChecks", []):
                events.update((np.array(check["slopeEnds"]) - origin) @ axis)
            part = lookup[member["partId"]]
            if part["family"] != "折板" or member["source"] != "路径":
                continue
            index = int(member["regionId"].split("/")[-1]) - 1
            if index < 1 or (part["id"], f"{part['id']}/{index}") not in main_regions:
                continue
            follow[part["id"]] = part["native"]["contourPoints"][index:index+2]
        if len(follow) >= 2:
            local = np.asarray(group["direction"])
            points = np.concatenate(list(follow.values()))
            stations = (points - origin) @ local
            events.update((points - origin) @ axis)
            turns.append(dict(group=group["groupId"], partIds=sorted(follow), **sample(
                assembly, origin, local, set(stations), span=(stations.min()-100, stations.max()+1))))
    return dict(result, primary=sample(assembly, origin, axis, events), local=turns)


def exposed_members(polygons, links):
    """Return the connected outer material. Fully enclosed longitudinal plates are internal."""
    if not polygons or any(p.geom_type != "Polygon" or p.is_empty or not p.is_valid for p in polygons.values()):
        return frozenset()
    if len(polygons) == 1:
        return frozenset(polygons)
    neighbours = {pid: set() for pid in polygons}
    gap = tol.SNAP_MM
    for a, b in combinations(polygons, 2):
        left, right = polygons[a], polygons[b]
        distance = left.distance(right)
        if distance > tol.PLATE_TOUCH_MM:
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


def longitudinal_plate(axis, normals):
    return any(abs(np.dot(axis, n)) <= np.sin(np.radians(tol.LONGITUDINAL_PLATE_DEG)) for n in normals)


def axial_end_pairs(scan, parts, lands):
    """Orient published face contacts only when both faces terminate their solids on the scan axis."""
    axis = np.asarray(scan["direction"])
    faces = {}
    def ends(pid):
        if pid not in faces:
            limits = {}
            for face in parts[pid]["finalFaces"]:
                values = [np.dot(point, axis) for loop in face["loops"] for point in loop["vertices"]]
                if values:
                    limits[face["id"]] = (min(values), max(values), np.dot(face["normal"], axis))
            lo = min(v[0] for v in limits.values())
            hi = max(v[1] for v in limits.values())
            faces[pid] = {fid: (1 if n >= tol.PARALLEL_COS and hi-b <= tol.COPLANAR_MM else
                                -1 if n <= -tol.PARALLEL_COS and a-lo <= tol.COPLANAR_MM else 0)
                          for fid, (a,b,n) in limits.items()}
        return faces[pid]
    result = defaultdict(float)
    for land in lands:
        a,b = land["parts"]
        fa,fb = land["faces"]
        signs = ends(a).get(fa), ends(b).get(fb)
        if signs == (1,-1):
            result[a,b] += land["areaMm2"]
        elif signs == (-1,1):
            result[b,a] += land["areaMm2"]
    return result


def seam_limits(polygons):
    """Record adjacent material pairs and the existing half-width allowance."""
    limits = {}
    for a,b in combinations(polygons, 2):
        left, right = polygons[a], polygons[b]
        if left.distance(right) <= PLANE_TOL:
            widths = []
            for g in (left,right):
                corners = np.asarray(g.minimum_rotated_rectangle.exterior.coords)[:4]
                widths.append(min(np.linalg.norm(np.roll(corners,-1,axis=0)-corners,axis=1)))
            limits[(a,b)] = min(widths)/2
    return limits


def seams_continue(polygons, limits):
    return bool(limits) and all(polygons[a].distance(polygons[b]) <= limit
                                for (a,b),limit in limits.items())


def wall_gaps(polygons, corners):
    return {pair:polygons[pair[0]].distance(polygons[pair[1]]) for pair in corners}


def end_lands_by_part(relations):
    lands = defaultdict(list)
    for edge in relations:
        if edge["scope"] == "WITHIN_ASSEMBLY":
            for contact in edge["contacts"]:
                if contact["contactState"] in ("COPLANAR","CLEARANCE") and contact["areaMm2"] > 0:
                    lands[edge["parts"][0]].append(dict(parts=edge["parts"], faces=contact["faces"],
                        areaMm2=contact["areaMm2"], contactState=contact["contactState"]))
    return lands


def flat_spine_layout(polygons, links):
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
    ribs = []
    sides = set()
    for pid, rib in polygons.items():
        if pid==main:
            continue
        pts = np.asarray(rib.exterior.coords)-middle
        inset = pts @ along
        outward = pts @ across
        if (max(abs(inset)) >= width/2-tol.SNAP_MM or np.ptp(inset) >= width/2
                or min(outward)<0<max(outward) or max(abs(outward))>=width/2
                or (plate.distance(rib)>tol.PLATE_TOUCH_MM and frozenset((pid,main)) not in links)):
            return None
        sides.add(np.sign(outward.mean()))
        ribs.append(pid)
    return (main,ribs) if len(sides)==2 else None



def cross_layout(strips):
    """Identify two crossing material axes and independent transverse strips at their tips."""
    gap = tol.CONTACT_GAP_MM
    right_angle = np.sin(np.radians(tol.RIGHT_ANGLE_DEG))

    def perpendicular(a, b):
        return abs(a["axis"] @ b["axis"]) <= right_angle

    def seated(point, plate):
        return Point(point).distance(plate["geometry"]) <= gap

    def inside_span(point, plate, margin):
        along = abs((point-plate["center"]) @ plate["axis"])
        return along + margin < plate["length"]/2

    # The intersection of the two material centrelines must be inside the
    # through plate, with room for material on both sides of the junction.
    layouts = set()
    for spine in strips:
        transverse = [s for s in strips if perpendicular(spine,s)
                      and s["geometry"].distance(spine["geometry"]) <= gap]
        for arm in transverse:
            directions = np.column_stack((spine["axis"], -arm["axis"]))
            offset, _ = np.linalg.solve(directions, arm["center"]-spine["center"])
            joint = spine["center"] + offset*spine["axis"]
            if not inside_span(joint,spine,arm["width"]/2):
                continue
            core = {spine["pid"],arm["pid"]}
            tips = [(p,spine) for p in spine["ends"]]
            if inside_span(joint,arm,spine["width"]/2) and arm["geometry"].covers(Point(joint)):
                tips.extend((p,arm) for p in arm["ends"])
            else:
                # Two split plates must land on opposite sides at the same
                # centreline. Two independent short ribs need not align.
                def free_tip(branch):
                    near,far = sorted(branch["ends"],key=lambda p:np.linalg.norm(p-joint))
                    if seated(near,spine) and not seated(far,spine):
                        return far
                first = free_tip(arm)
                if first is None:
                    continue
                opposite = []
                for other in transverse:
                    if other is arm or abs(other["axis"] @ arm["axis"]) < tol.PARALLEL_COS:
                        continue
                    if abs((other["center"]-joint) @ spine["axis"]) > tol.COPLANAR_MM:
                        continue
                    tip = free_tip(other)
                    if tip is not None and (tip-joint) @ (first-joint) < 0:
                        opposite.append((tip,other))
                if len(opposite)!=1:
                    continue
                tips.extend([(first,arm),opposite[0]])
                core.add(opposite[0][1]["pid"])

            caps = [s for s in strips if s["pid"] not in core]
            # A box corner or an internal divider cannot serve as a free cap.
            if any(a["geometry"].distance(b["geometry"]) <= gap for a,b in combinations(caps,2)):
                continue
            occupied = set()
            for cap in caps:
                matches = [i for i,(point,host) in enumerate(tips)
                           if perpendicular(host,cap) and seated(point,cap)
                           and inside_span(point,cap,host["width"]/2)]
                if len(matches)!=1 or matches[0] in occupied:
                    break
                occupied.add(matches[0])
            else:
                layouts.add((frozenset(core),frozenset(s["pid"] for s in caps)))
    return layouts.pop() if len(layouts)==1 else None


def plate_layout_facts(strips, polygons_by_id, links, up, reference=None, tracked=()):
    """Measure strip intersections and closed or opposed contacts at one station."""
    # The section may be oblique at a transition. The 5-degree neighbourhood
    # is the candidate search window; distances below are measured independently.
    corners, flange_links = {}, {}
    for a,b in combinations(strips,2):
        if abs(a["axis"]@b["axis"]) > np.sin(np.radians(tol.NEAR_DEG_5)):
            continue
        key = frozenset((a["pid"],b["pid"]))
        dist = a["geometry"].distance(b["geometry"])
        if dist > tol.PLATE_TOUCH_MM and ((key not in links and key not in tracked) or dist > min(a["width"],b["width"])/2):
            continue
        evidence=dict(parts=sorted(key),gapMm=dist,connectionIds=links.get(key,[]),
                      priorGeometryPair=key in tracked)
        # Centre-line intersection locates the contact relative to the two ends.
        ta,tb=np.linalg.solve(np.column_stack([a["axis"],-b["axis"]]),b["center"]-a["center"])
        ea,eb=abs(ta)-a["length"]/2,abs(tb)-b["length"]/2
        allowance_a=b["width"]+dist+tol.SNAP_MM
        allowance_b=a["width"]+dist+tol.SNAP_MM
        if abs(ea)<=allowance_a and abs(eb)<=allowance_b:
            corners[key]=evidence
        for web,flange,t,remaining,allow,other,end_tol in [
                (a,b,ta,ea,allowance_a,eb,a["width"]/2),
                (b,a,tb,eb,allowance_b,ea,b["width"]/2)]:
            if abs(remaining)<=allow and other < -end_tol:
                flange_links.setdefault(web["pid"],[[],[]])[int(t>0)].append((flange,evidence))
    loops, opposed = [], []
    # Two opposite walls and two common neighbours define a four-wall cycle.
    neighbours={s["pid"]:set() for s in strips}
    by_id={s["pid"]:s for s in strips}
    for key in corners:
        a,b=key
        neighbours[a].add(b)
        neighbours[b].add(a)
    found=set()
    for a,b in combinations(neighbours,2):
        for c,d in combinations(sorted(neighbours[a]&neighbours[b]),2):
            key=tuple(sorted((a,b,c,d)))
            if key in found:
                continue
            found.add(key)
            env=MultiPoint([p for i in key for p in by_id[i]["ends"]]).convex_hull
            if reference is not None and not env.covers(Point(reference)):
                continue
            pairs=[corners[frozenset((x,y))] for x,y in product((a,b),(c,d))]
            loops.append(dict(members=list(key), envelopeAreaMm2=env.area, joints=pairs))
    for web,(left,right) in flange_links.items():
        w=next(s for s in strips if s["pid"]==web)
        for (a,ea),(b,eb) in product(left,right):
            if a["pid"]==b["pid"]:
                continue
            envelope=MultiPoint([p for s in (w,a,b) for p in s["ends"]]).convex_hull
            if reference is not None and not envelope.covers(Point(reference)):
                continue
            upper,lower=sorted([a,b],key=lambda s:s["center"]@up,reverse=True)
            opposed.append(dict(center=web, upper=upper["pid"], lower=lower["pid"],
                                envelopeAreaMm2=envelope.area, joints=[ea,eb]))
    crossing = cross_layout(strips) if polygons_by_id and {s["pid"] for s in strips} == polygons_by_id.keys() else None
    spine = flat_spine_layout(polygons_by_id, links) if polygons_by_id and all(
        g.geom_type == "Polygon" for g in polygons_by_id.values()) else None
    return dict(fourWallLoops=loops, opposedStrips=opposed,
                crossing=[sorted(group) for group in crossing] if crossing else None,
                spine=[spine[0], sorted(spine[1])] if spine else None)


def measure_body_layouts(primary, plate_groups, samples, links, frames):
    """Publish station layouts after continuous plate membership has been fixed."""
    for members, indices in plate_groups:
        for i in indices:
            raw = primary["frames"][i]
            if raw["issues"] or not members <= raw["sections"].keys():
                continue
            strips, up = samples[i]
            frames[i]["plateLayout"] = plate_layout_facts(
                [s for s in strips if s["pid"] in members],
                {p: shape(raw["sections"][p]) for p in members}, links, up)
