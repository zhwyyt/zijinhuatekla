"""Finite contact lands, cut roots and opposing faces in the frozen global frame."""
from itertools import combinations

import numpy as np
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union

from .material_boundary import plate_data
from .sections import basis
from .. import tolerances as tol


def _projected_face(surface, origin, uv):
    return _face_region(dict(loops=[dict(vertices=r) for r in surface["rings"]]), origin, uv)


def _along_boundary(root, boundary):
    """Clip the cut root against parallel finite boundary segments, excluding corner crossings."""
    ends = np.asarray(root.coords)
    if root.length == 0:
        return LineString()
    direction = (ends[-1]-ends[0]) / root.length
    runs = []
    for ring in getattr(boundary, "geoms", [boundary]):
        points = np.asarray(ring.coords)
        for a,b in zip(points, points[1:]):
            edge = b-a
            size = np.linalg.norm(edge)
            if size == 0 or abs(edge @ direction) < size*tol.PARALLEL_COS:
                continue
            parallel = LineString([a,b]).buffer(tol.COPLANAR_MM, cap_style=2)
            runs.append(root.intersection(parallel))
    return unary_union(runs)


def coplanar_land_pairs(plate, contacts, geometry):
    """A lap plate attached to both separate coplanar members across their ends."""
    n = plate["normal"]
    uv = basis(n)
    origin = plate["outline"][0]
    pairs = []
    for a,b in combinations(contacts,2):
        h1, fid, _, _ = a
        h2, fid2, _, _ = b
        if (h1==h2 or fid!=fid2
                or abs(np.dot(plate["faces"][fid]["normal"],n)) < tol.PARALLEL_COS):
            continue
        if any(geometry[h]["family"] not in ("直板","轮廓板") for h in (h1,h2)):
            continue
        outlines = []
        for host in (h1,h2):
            data = plate_data(geometry[host])
            if data is None or abs(data["normal"]@n) < tol.PARALLEL_COS:
                break
            outlines.append(Polygon((data["outline"]-origin)@uv))
        if len(outlines)!=2 or any(not x.is_valid for x in outlines):
            continue
        x,y = outlines
        overlap = x.intersection(y).area
        gap = x.distance(y)
        if overlap <= tol.AREA_PRESENT_MM2 and gap < np.ptp((plate["outline"]-origin)@uv,axis=0).max():
            pairs.append(dict(hosts=[h1,h2],face=fid, gapMm=gap, overlapMm2=overlap))
    return pairs


def cut_faces(part):
    cuts = part.get("geometryFeatures",{}).get("thicknessCuts",{}).get("faces",[])
    ids = {c["faceId"] for c in cuts}
    return [f for f in part["finalFaces"] if f["id"] in ids]


def single_host_cut_roots(runs, geometry):
    """Trace an outward-opening host cut along the actual edge supported by the plate."""
    facts = []
    for run in runs:
        host = geometry[run["host"]]
        plane = geometry[run["strip"]]["localGeometry"]["facePlanes"][run["rootFace"]]
        origin, n = np.asarray(plane["point"]), np.asarray(plane["normal"])
        uv = basis(n)
        supported = LineString((np.asarray(run["rootEndpoints"])-origin) @ uv)
        for face in cut_faces(host):
            if np.dot(face["normal"], n) <= 0:
                continue
            ring = np.asarray(face["loops"][0]["vertices"])
            heights = (ring-origin) @ n
            if abs(min(heights)) > tol.COPLANAR_MM:
                continue
            for i,j in zip(range(len(ring)), np.roll(np.arange(len(ring)),-1)):
                if max(heights[i],heights[j])-min(heights) > tol.COPLANAR_MM:
                    continue
                cut_edge = LineString((ring[[i,j]]-origin) @ uv)
                common = _along_boundary(supported, cut_edge)
                if common.length > 0:
                    ends = origin+np.asarray(common.coords)[[0,-1]] @ uv.T
                    # How far the strip runs along the root and away from it on the host face.
                    line = (ends[1]-ends[0])/np.linalg.norm(ends[1]-ends[0])
                    across = np.cross(n, line)
                    strip = np.asarray(geometry[run["strip"]]["localGeometry"]["materialVertices"])
                    facts.append(dict(run, bevelFace=face["id"], rootLengthMm=common.length, rootEndpoints=ends.tolist(),
                                      stripAlongRootMm=float(np.ptp(strip @ line)),
                                      stripAcrossRootMm=float(np.ptp(strip @ across))))
    return facts


def adjacent_cut_root(plate, contacts, geometries):
    """Locate the same finite cut root on two host perimeters and on the backed face."""
    lands = []
    for host, fid, hid, hit in contacts:
        if hit.get("areaMm2", 0) <= 0 or fid not in plate["broadSurfaces"]:
            continue
        support = plate["faces"][fid]
        n = np.asarray(support["normal"])
        origin = np.asarray(support["point"])
        uv = basis(n)
        material = next(f for f in geometries[host]["finalFaces"] if f["id"] == hid)
        land = _face_region(material,origin,uv)
        footprint = _projected_face(plate["broadSurfaces"][fid],origin,uv)
        if footprint.intersection(land).area > 0:
            lands.append((host, fid, land, footprint, origin, n, uv))
    for first, second in combinations(lands,2):
        a, fid, left, footprint, origin, n, uv = first
        b, other_face, right, *_ = second
        if a == b or fid != other_face:
            continue
        for host in (a,b):
            for face in cut_faces(geometries[host]):
                if np.dot(face["normal"],n) <= 0:
                    continue
                ring = np.asarray(face["loops"][0]["vertices"])
                heights = (ring-origin) @ n
                if abs(min(heights)) > tol.COPLANAR_MM:
                    continue
                for i,j in zip(range(len(ring)),np.roll(np.arange(len(ring)),-1)):
                    if max(heights[i],heights[j])-min(heights) > tol.COPLANAR_MM:
                        continue
                    root = LineString((ring[[i,j]]-origin) @ uv)
                    if root.length == 0:
                        continue
                    common = _along_boundary(root,left.boundary).intersection(_along_boundary(root,right.boundary))
                    length = common.intersection(footprint).length
                    if length > 0:
                        return dict(hosts=[a,b], rootFace=fid, bevelFace=face["id"], cutHost=host,
                                    rootLengthMm=length)
    return None


def _face_region(face, origin, uv):
    region = Polygon()
    for loop in face["loops"]:
        poly = Polygon((np.asarray(loop["vertices"])-origin) @ uv)
        if poly.is_valid:
            region = region.symmetric_difference(poly)
    return region


def opposing_cut_root(pid, plate, contacts, geometry, bounds):
    """One host can locate the strip. Look across its prepared root for a finite opposing land."""
    contacts = [c for c in contacts if c[3].get("areaMm2", 0) > 0 and cut_faces(geometry[c[0]])]
    if not contacts:
        return None
    low_bound, high_bound = bounds[pid]
    # The far side of a backed opening must project onto the same plate.
    reach = np.abs(plate["normal"]) * (plate["thickness"] + tol.COPLANAR_MM) + tol.COPLANAR_MM
    neighbours = [p for p,(lo,hi) in bounds.items() if p in geometry
                  and np.all(lo <= high_bound+reach) and np.all(hi >= low_bound-reach)]
    for host,fid,hid,_ in contacts:
        support = plate["faces"][fid]
        n = np.asarray(support["normal"])
        if abs(n @ plate["normal"]) < tol.PARALLEL_COS:
            continue
        surface = plate["broadSurfaces"].get(fid)
        if surface is None:
            continue
        origin = np.asarray(support["point"])
        uv = basis(n)
        strip = _face_region(dict(loops=[dict(vertices=r) for r in surface["rings"]]),origin,uv)
        material = next(f for f in geometry[host]["finalFaces"] if f["id"]==hid)
        boundary = _face_region(material,origin,uv).boundary
        for bevel in cut_faces(geometry[host]):
            normal = np.asarray(bevel["normal"])
            cosine = normal @ n
            if not 0 < cosine < tol.PARALLEL_COS:
                continue
            outward = normal-cosine*n
            outward /= np.linalg.norm(outward)
            ring = np.asarray(bevel["loops"][0]["vertices"])
            heights = (ring-origin) @ n
            low, high = min(heights), max(heights)
            if not -tol.COPLANAR_MM <= low <= plate["thickness"] or high-low < tol.SNAP_MM:
                continue
            for a,b in zip(ring,np.roll(ring,-1,axis=0)):
                if max(abs((np.array([a,b])-origin)@n-low)) > .1:
                    continue
                ends = np.array([a,b])-low*n
                root = LineString((ends-origin)@uv)
                local = _along_boundary(root,boundary).intersection(strip)
                if local.length == 0:
                    continue
                for other in neighbours:
                    if other in (pid, host):
                        continue
                    for face in geometry[other]["finalFaces"]:
                        m = np.asarray(face["normal"])
                        if m @ outward > -tol.OPPOSED_COS_11:
                            continue
                        o = np.asarray(face["loops"][0]["vertices"][0])
                        gaps = ((o-ends)@m)/(outward@m)
                        if min(gaps) < -tol.COPLANAR_MM:
                            continue
                        far = ends + gaps[:,None]*outward
                        plane = basis(m)
                        region = _face_region(face,o,plane).buffer(tol.SNAP_MM)
                        # Check the same length of joint through the root and the groove mouth.
                        common = local
                        traces = [(LineString((far-origin)@uv), strip)]
                        for z in (low, high):
                            line = far + z*(n-(n@m)/(outward@m)*outward)
                            trace = LineString((line-o)@plane)
                            traces.append((trace, region))
                        for trace, surface_land in traces:
                            hit = trace.intersection(surface_land)
                            segments = getattr(hit,"geoms",[hit])
                            runs = []
                            for segment in segments:
                                if segment.geom_type != "LineString" or segment.is_empty:
                                    continue
                                t = [trace.project(Point(x),normalized=True) for x in segment.coords]
                                runs.append(LineString([root.interpolate(v,normalized=True)
                                                        for v in (min(t),max(t))]))
                            if not runs:
                                break
                            common = common.intersection(unary_union(runs).buffer(.001))
                        else:
                            if common.length > 0:
                                return dict(hosts=[host,other],rootFace=fid,bevelFace=bevel["id"],
                                            opposingFace=face["id"],rootLengthMm=common.length,
                                            rootGapMm=float(np.mean(gaps)),landHeightMm=float(low))
    return None



def joint_land_facts(pid, plate, contacts, geometry, bounds):
    if plate is None:
        return dict(status="UNAVAILABLE", reason="缺少单件板面事实")
    cut_host = any(cut_faces(geometry[host]) for host,_,_,_ in contacts)
    paired = adjacent_cut_root(plate, contacts, geometry) if cut_host else None
    opposing = opposing_cut_root(pid, plate, contacts, geometry, bounds) if cut_host and not paired else None
    return dict(status="MEASURED", adjacentCutRoot=paired, opposingCutRoot=opposing,
                coplanarLandPairs=coplanar_land_pairs(plate, contacts, geometry))


def _bridged_wall_edges(part, panel, fid, panel_face, roots, perimeter, backing, origin, uv):
    """The backing physically reaches a wall across the outside of the panel perimeter."""
    lands = []
    ring = Polygon((perimeter-origin) @ uv).exterior
    for root in roots.get(part["id"], []):
        wall = root["host"]
        for hit in root["contacts"]:
            side = int(part["id"] > wall)
            end_face = hit["faces"][side]
            # A square-cut bar in an inclined box meets the wall along one edge: a coplanar line.
            reaches = hit["areaMm2"] > 0 or (hit.get("lengthMm") or 0) > 0 and hit["contactState"] == "COPLANAR"
            if not reaches or end_face in part["localGeometry"]["regions"][0]["broadFaceIds"]:
                continue
            patch = (np.asarray(hit["boundary"])-origin) @ uv
            face_normal = np.asarray(part["localGeometry"]["facePlanes"][end_face]["normal"]) @ uv
            for a,b in zip(ring.coords, list(ring.coords)[1:]):
                delta = np.subtract(b,a)
                size = np.linalg.norm(delta)
                if size == 0:
                    continue
                along = delta/size
                outward = np.array([along[1], -along[0]]) * (1 if ring.is_ccw else -1)
                if face_normal @ outward < tol.PARALLEL_COS:
                    continue
                # The wall is beyond this panel edge and a single patch of backing spans the opening.
                gaps = (patch-a) @ outward
                if min(gaps) <= tol.COPLANAR_MM:
                    continue
                t = (patch-a) @ along
                lo,hi = max(0,min(t)),min(size,max(t))
                if hi <= lo:
                    continue
                near = np.asarray([a+lo*along,a+hi*along])
                far = near + np.mean(gaps)*outward
                span = Polygon([near[0],near[1],far[1],far[0]])
                if not backing.buffer(tol.COPLANAR_MM).covers(span):
                    continue
                lands.append(dict(panel=panel, wall=wall, contactFaces=[fid,panel_face],
                    backingEdgeFace=end_face, wallFace=hit["faces"][1-side],
                    rootLengthMm=float(hi-lo), openingGapMm=[float(min(gaps)),float(max(gaps))],
                    contactState=hit["contactState"], signedOffsetsMm=hit["signedOffsetsMm"]))
    return lands


def perimeter_wall_lands(part, neighbours, parts, roots):
    """Locate the backed portion of a panel edge on an observed panel-to-wall interface."""
    plate = plate_data(part)
    if plate is None:
        return []
    lands = []
    for panel, fid, panel_face, hit in neighbours:
        if fid not in plate["broadSurfaces"] or hit["areaMm2"] <= 0:
            continue
        neighbour = plate_data(parts[panel]) if parts[panel]["family"] in ("直板","轮廓板") else None
        if not neighbour or panel_face not in neighbour["broadSurfaces"]:
            continue
        n = np.asarray(neighbour["faces"][panel_face]["normal"])
        uv = basis(n)
        origin = np.asarray(neighbour["faces"][panel_face]["point"])
        surface = neighbour["broadSurfaces"][panel_face]
        perimeter = np.asarray(surface["rings"][surface["outerIndex"]])
        backing = _face_region(dict(loops=[dict(vertices=r) for r in plate["broadSurfaces"][fid]["rings"]]), origin, uv)
        lands.extend(_bridged_wall_edges(part, panel, fid, panel_face, roots, perimeter, backing, origin, uv))
        for root in roots.get(panel, []):
            wall = root["host"]
            for interface in root["interfaces"]:
                side = int(panel > wall)
                edge_id = interface["faces"][side]
                if edge_id in neighbour["broadSurfaces"] or interface["areaMm2"] <= 0:
                    continue
                plane = neighbour["faces"].get(edge_id)
                if plane is None or interface["contactState"] not in ("COPLANAR", "CLEARANCE"):
                    continue
                edge_normal, edge_origin = np.asarray(plane["normal"]), np.asarray(plane["point"])
                axes = basis(edge_normal)
                boundary = (np.asarray(interface["boundary"])-edge_origin) @ axes
                patch = Polygon(boundary)
                if not patch.is_valid or patch.is_empty:
                    continue
                for a,b in zip(perimeter,np.roll(perimeter,-1,axis=0)):
                    if max(abs((np.array([a,b])-edge_origin) @ edge_normal)) > tol.COPLANAR_MM:
                        continue
                    edge = LineString((np.array([a,b])-origin) @ uv)
                    overlap = edge.intersection(backing)
                    for run in getattr(overlap, "geoms", [overlap]):
                        if run.geom_type != "LineString" or run.is_empty or run.length == 0:
                            continue
                        endpoints = origin + np.asarray(run.coords)[[0,-1]] @ uv.T
                        trace = LineString((endpoints-edge_origin) @ axes)
                        common = trace.intersection(patch.buffer(tol.COPLANAR_MM, join_style=2))
                        for segment in getattr(common, "geoms", [common]):
                            if segment.geom_type == "LineString" and segment.length > 0:
                                lands.append(dict(panel=panel, wall=wall, contactFaces=[fid,panel_face],
                                    panelEdgeFace=edge_id, wallFace=interface["faces"][1-side],
                                    rootLengthMm=segment.length, contactState=interface["contactState"],
                                    signedOffsetsMm=interface["signedOffsetsMm"]))
    return lands
