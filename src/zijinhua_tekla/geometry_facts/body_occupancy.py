"""Position of an instance relative to the material bands of a confirmed body scan."""
import numpy as np
from shapely.geometry import MultiPoint, shape

from .. import tolerances as tol


def _projection(part, scan):
    vertices = part.get("localGeometry", {}).get("materialVertices")
    if not vertices:
        return None
    points = np.asarray(vertices) - scan["origin"]
    along = points @ scan["direction"]
    transverse = points @ scan["basis"]
    return (float(along.min()), float(along.max()), transverse)


def side_attachment_facts(pid, main, parts, links, scan, frames):
    linked = sorted(h for h in main if links.get(frozenset((pid, h))))
    if not linked:
        return {}
    projections = {p: _projection(parts[p], scan) for p in [pid, *sorted(set(linked) | set(main))]}
    missing = [p for p, value in projections.items() if value is None]
    if missing:
        return dict(issue="缺少单件实材顶点，需重建单件几何：" + "、".join(missing))
    lo, hi, xy = projections[pid]
    cross_span = max(np.ptp(xy, axis=0))
    body_lo = min(projections[p][0] for p in main)
    body_hi = max(projections[p][1] for p in main)
    # Length beyond the body end has no body material to join; only the rest must lie on the host.
    inner = min(hi, body_hi) - max(lo, body_lo)
    hosts = []
    for host in linked:
        low, high, _ = projections[host]
        overlap = min(hi, high) - max(lo, low)
        if overlap > 0 and hi-lo < (high-low)/2 and (overlap >= inner/2-tol.SNAP_MM or hi-lo < cross_span):
            hosts.append(host)
    if not hosts:
        return {}
    observed = [i for i, frame in enumerate(frames) if any(h in frame["roles"] for h in hosts)]
    near = [i for i in observed if lo-tol.SNAP_MM <= frames[i]["stationMm"] <= hi+tol.SNAP_MM]
    extrapolated = len(near) < 2
    if extrapolated:
        if len(main) != 1 or len(observed) < 2:
            return {}
        host = hosts[0]
        native = parts[host]["native"]
        if native.get("kind") != "STRAIGHT_BEAM_PATH_AND_PROFILE":
            return {}
        if native.get("pathStart") is None or native.get("pathEnd") is None:
            return dict(issue=f"{host} 缺少直型材轴线端点，需重建单件几何")
        path = np.subtract(native["pathEnd"], native["pathStart"])
        if np.linalg.norm(path @ scan["basis"]) > tol.SNAP_MM:
            return {}
        near = sorted(observed, key=lambda i: abs(frames[i]["stationMm"]-(lo+hi)/2))[:2]
        reach = max(np.ptp(projections[host][2], axis=0))
        if any(max(lo-frames[i]["stationMm"], frames[i]["stationMm"]-hi) > reach for i in near):
            return {}
        refs = [shape(scan["frames"][i]["sections"][host]) for i in near]
        if refs[0].boundary.hausdorff_distance(refs[1].boundary) > tol.SNAP_MM:
            return {}
    footprint = MultiPoint(xy).convex_hull
    observations = []
    for i in near:
        source, frame = scan["frames"][i], frames[i]
        observations.append(dict(stationMm=frame["stationMm"], issues=source["issues"],
            intersectedHostIds=sorted(h for h in frame["roles"] if
                footprint.intersects(shape(source["sections"][h]).buffer(-tol.SNAP_MM)))))
    station_values = [observation["stationMm"] for observation in observations]
    return dict(rangeMm=[lo, hi], hostIds=hosts, stations=observations, extrapolated=extrapolated,
                witnessRangeMm=[min(station_values), max(station_values)],
                connectionIds=sorted({w for h in hosts for w in links[frozenset((pid,h))]}, key=str))


def occupancy_facts(pid, part, main, frames, scan, links, is_plate):
    projection = _projection(part, scan)
    if projection is None:
        return dict(issue=f"{pid} 缺少单件实材顶点，需重建单件几何")
    lo, hi, xy = projection
    if hi-lo > max(np.ptp(xy, axis=0))+tol.SNAP_MM:
        return {}
    body = [set(f["roles"]) if f["roles"] and set(f["roles"]) <= main else set() for f in frames]
    inside = [i for i,f in enumerate(frames) if pid in f["participating"]]
    if not inside or any(scan["frames"][i]["issues"] for i in inside):
        return {}
    before = [i for i,f in enumerate(frames) if f["stationMm"] < lo]
    after = [i for i,f in enumerate(frames) if f["stationMm"] > hi]
    if before and after:
        run = body[before[-1]:after[0]+1]
        if run[0] and all(ids == run[0] for ids in run):
            return dict(rangeMm=[lo,hi], continuousHostIds=sorted(run[0]))
    supported = [i for i,ids in enumerate(body) if ids]
    if not is_plate or len(supported) < 2:
        return {}
    if hi < frames[supported[0]]["stationMm"]:
        near = supported[:2]
    elif lo > frames[supported[-1]]["stationMm"]:
        near = supported[-2:]
    else:
        return {}
    first, last = near
    hosts = body[first]
    if last != first+1 or hosts != body[last] or not any(links.get(frozenset((pid,h))) for h in hosts):
        return {}
    footprint = MultiPoint(xy).convex_hull
    free = all(set(frames[i]["participating"]) == {pid} for i in inside)
    polygons = [shape(scan["frames"][i]["sections"][pid]) for i in inside]
    changing = free and any(polygons[0].boundary.hausdorff_distance(p.boundary) > tol.SNAP_MM for p in polygons[1:])
    stations = []
    for i in near:
        raw = scan["frames"][i]
        if raw["issues"]:
            return {}
        bands = {h:shape(raw["sections"][h]) for h in hosts}
        bounds = np.array([band.bounds for band in bands.values()])
        width = max(bounds[:,2:].max(axis=0) - bounds[:,:2].min(axis=0))
        station = frames[i]["stationMm"]
        overlaps = []
        for host, band in sorted(bands.items()):
            area = footprint.intersection(band).area
            overlaps.append(dict(hostId=host, areaMm2=area, coversHalfBand=area >= band.area/2,
                                 coversHalfFootprint=area >= footprint.area/2))
        stations.append(dict(stationMm=station, withinReach=max(lo-station, station-hi, hi-lo) <= width,
                             overlaps=overlaps))
    return dict(rangeMm=[lo,hi], terminalHostIds=sorted(hosts), stations=stations,
                changingFreeTip=changing, footprintAreaMm2=footprint.area)
