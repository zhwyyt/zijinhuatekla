"""Local joint evidence for the staged part-role ledger (millimetres)."""
from itertools import combinations

import numpy as np
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union

from .attachment_regions import end_witnesses, face_cache
from .native_section_trial import basis


def solid_points(part):
    return np.concatenate([loop["vertices"] for f in part["finalFaces"] for loop in f["loops"]])


def plate_data(part):
    face = next(f for f in part["finalFaces"] if f["id"] == part["largestFace"])
    n = np.asarray(face["normal"], dtype=float)
    uv = basis(n)
    rings = [np.asarray(loop["vertices"]) for loop in face["loops"]]
    outline = max(rings, key=lambda ring: Polygon((ring-ring[0]) @ uv).area)
    pts = solid_points(part)
    return dict(normal=n, outline=outline, points=pts, thickness=float(np.ptp(pts@n)),
                faces={f["id"]:f for f in part["finalFaces"]})


def local_contacts(pid, row):
    result = []
    for root in row["roots"]:
        side = int(pid > root["host"])
        for h in root["contacts"]:
            result.append((root["host"], h["faces"][side], h["faces"][1-side], h))
    return result


def welded_web_edge(plate, web, axis):
    """Locate a long finished plate edge on the finite web land, including its holes."""
    depth = np.cross(axis, web["normal"])
    norm = np.linalg.norm(depth)
    if norm < .01:
        return None
    depth /= norm
    reach = np.ptp(plate["points"] @ depth)
    required = max(plate["thickness"], reach / 2)
    allowance = min(plate["thickness"], web["thickness"]) / 2
    for land, face in web["faces"].items():
        n = np.asarray(face["normal"])
        if abs(n @ web["normal"]) < .94:
            continue
        uv = basis(n)
        origin = np.asarray(face["loops"][0]["vertices"][0])
        region = Polygon()
        for loop in face["loops"]:
            region = region.symmetric_difference(Polygon((np.asarray(loop["vertices"])-origin) @ uv))
        for fid, side in plate["faces"].items():
            if abs(np.dot(side["normal"], plate["normal"])) < .94:
                continue
            ring = max((np.asarray(l["vertices"]) for l in side["loops"]),
                       key=lambda r: Polygon((r-r[0]) @ basis(plate["normal"])).area)
            for a,b in zip(ring, np.roll(ring,-1,axis=0)):
                delta = b-a
                height = abs(delta @ depth)
                if height < required or height < abs(delta @ axis):
                    continue
                offsets = (np.array([a,b])-origin) @ n
                if max(abs(offsets)) > allowance:
                    continue
                segment = LineString((np.array([a,b])-origin) @ uv)
                overlap = segment.intersection(region).length
                if overlap >= required:
                    return dict(kind="模型焊接且成品板边沿腹板承接", faces=[fid,land],
                                supportedLengthMm=overlap, signedOffsetsMm=offsets.tolist())
    return None


def transverse_h_rib(part, plate, axis, roots, contacts, body, geometry):
    """Identify a transverse plate whose edges support the web and a flange."""
    supports = {}
    for root in roots:
        host = root["host"]
        role = body[host]
        if role not in ("腹板", "上翼缘", "下翼缘"):
            continue
        host_plate = plate_data(geometry[host])
        # A doubler lying on the web cannot brace out across the beam section.
        if role == "腹板" and np.ptp(plate["outline"] @ host_plate["normal"]) <= plate["thickness"]:
            continue
        def edge_to_land(edge, land):
            edge_normal = plate["faces"][edge]["normal"]
            land_normal = host_plate["faces"][land]["normal"]
            return (abs(np.dot(edge_normal, plate["normal"])) < .35 and
                    abs(np.dot(land_normal, host_plate["normal"])) >= .94)

        hit = next(((edge, land) for h, edge, land, _ in contacts
                    if h == host and edge_to_land(edge, land)), None)
        if hit:
            supports[host] = dict(role=role, kind="板边与板面贴合", faces=list(hit))
            continue
        welds = [r["id"] for r in root["relations"] if r["kind"] == "模型焊缝"]
        if welds:
            if role == "腹板":
                edge = welded_web_edge(plate, host_plate, axis)
                if edge:
                    supports[host] = dict(role=role, weldIds=welds, **edge)
                    continue
            projections = end_witnesses(face_cache(part), {host: face_cache(geometry[host])},
                                        host_plate["normal"])
            for proof in projections:
                if edge_to_land(*proof["faces"]):
                    supports[host] = dict(role=role, kind="模型焊接且板边投影落在母材上",
                                          weldIds=welds, faces=proof["faces"],
                                          signedOffsetsMm=proof["signedOffsetsMm"])
                    break
    roles = {p["role"] for p in supports.values()}
    if "腹板" in roles and roles.intersection(("上翼缘", "下翼缘")):
        angle = float(np.degrees(np.arcsin(np.clip(abs(plate["normal"] @ axis),0,1))))
        return dict(orientation="横向", angleToAxisDeg=angle, hosts=sorted(supports), supports=supports)
    return None


def terminal_plate(plate, body_points, contacts, system, axis):
    n = plate["normal"]
    if abs(n @ axis) < .5:
        return []
    endpoints = {host for host, fid, _, _ in contacts
                 if abs(np.dot(plate["faces"][fid]["normal"], n)) > .9999}
    if not endpoints or len(endpoints) < min(len(body_points),4 if system == "BOX" else 3):
        return []
    limits = plate["points"] @ n
    if (all(max(pts@n) <= min(limits)+.1 for pts in body_points.values())
            or all(min(pts@n) >= max(limits)-.1 for pts in body_points.values())):
        return sorted(endpoints)
    return []


def internal_splice(plate, contacts, geometry, joints):
    """A lap plate attached to both separate coplanar members across their ends."""
    n = plate["normal"]
    uv = basis(n)
    origin = plate["outline"][0]
    for a,b in combinations(contacts,2):
        h1, fid, _, _ = a
        h2, fid2, _, _ = b
        if (h1==h2 or fid!=fid2 or h1 not in joints or h2 not in joints
                or abs(np.dot(plate["faces"][fid]["normal"],n)) < .9999):
            continue
        if any(geometry[h]["family"] not in ("直板","轮廓板") for h in (h1,h2)):
            continue
        outlines = []
        for host in (h1,h2):
            data = plate_data(geometry[host])
            if abs(data["normal"]@n) < .9999:
                break
            outlines.append(Polygon((data["outline"]-origin)@uv))
        if len(outlines)!=2 or any(not x.is_valid for x in outlines):
            continue
        x,y = outlines
        if x.intersection(y).area <= .01 and x.distance(y) < np.ptp((plate["outline"]-origin)@uv,axis=0).max():
            return dict(hosts=[h1,h2], joints=[joints[h1],joints[h2]], face=fid)
    return None


def backing_seam(plate, contacts, geometries, welds):
    """Two coplanar host lands on one face, with a butt weld and root-side geometry."""
    n = plate["normal"]
    uv = basis(n)
    origin = plate["outline"][0]
    outline = Polygon((plate["outline"]-origin) @ uv)
    lengths = np.linalg.norm(np.diff(np.array(outline.minimum_rotated_rectangle.exterior.coords), axis=0),axis=1)
    if min(lengths) <= 0 or max(lengths) < 3*min(lengths):
        return None
    lands = []
    for host, fid, hid, _ in contacts:
        if abs(np.dot(plate["faces"][fid]["normal"], n)) < .9999:
            continue
        face = next(f for f in geometries[host]["finalFaces"] if f["id"] == hid)
        land = Polygon()
        for loop in face["loops"]:
            ring = Polygon((np.asarray(loop["vertices"])-origin) @ uv)
            if ring.is_valid:
                land = land.symmetric_difference(ring)
        lands.append((host, fid, outline.intersection(land)))
    for (a,fa,left),(b,fb,right) in combinations(lands,2):
        if a == b or fa != fb or min(left.area,right.area) <= .01:
            continue
        # Adjacent landing strips must meet along the long direction of the backing.
        seam = left.boundary.intersection(right.buffer(.1))
        if seam.length < max(lengths)*.5:
            continue
        records = welds.get(frozenset((a,b)), [])
        if not records:
            continue
        # A cover over a welded seam has the same broad-face contacts. Require
        # evidence of an opening that widens on the side away from the backing.
        base_n = np.asarray(plate["faces"][fa]["normal"])
        base_point = np.asarray(plate["faces"][fa]["loops"][0]["vertices"][0])
        for host in (a,b):
            for face in geometries[host]["finalFaces"]:
                cosine = np.dot(face["normal"],base_n)
                if not .1 < cosine < .98:
                    continue
                vertices = np.array(face["loops"][0]["vertices"])
                heights = (vertices-base_point) @ base_n
                edge = vertices[heights < min(heights)+.1]
                if len(edge) < 2 or abs(min(heights)) > .1 or np.ptp(heights) <= .1:
                    continue
                projected = LineString((edge-origin) @ uv)
                if projected.intersection(seam.buffer(.2)).length >= max(lengths)*.5:
                    return dict(hosts=[a,b], weldIds=records, rootFace=fa, bevelFace=face["id"])
    return None


def welded_edge_backing(pid, plate, contacts, geometries, welds):
    """Find a narrow welded strip covering a host's finished seam-root edge."""
    outline = Polygon((plate["outline"]-plate["outline"][0]) @ basis(plate["normal"]))
    corners = np.asarray(outline.minimum_rotated_rectangle.exterior.coords)
    lengths = np.linalg.norm(np.diff(corners, axis=0), axis=1)
    if min(lengths) <= 0 or max(lengths) < 3*min(lengths):
        return None
    longest_index = int(np.argmax(lengths))
    longest = lengths[longest_index]
    long_axis = corners[longest_index+1]-corners[longest_index]
    long_axis /= np.linalg.norm(long_axis)
    origin = np.asarray(plate["outline"][0])
    uv = basis(plate["normal"])
    strip = Polygon((plate["outline"]-origin) @ uv)
    weld_ids_by_pair = {frozenset(map(str, pair)): ids for pair, ids in welds.items()}

    for host, backing_face_id, host_face_id, _ in contacts:
        weld_ids = weld_ids_by_pair.get(frozenset((str(pid), str(host))), [])
        if not weld_ids:
            continue
        backing_face = plate["faces"][backing_face_id]
        host_face = next((face for face in geometries[host]["finalFaces"]
                          if face["id"] == host_face_id), None)
        if host_face is None:
            continue
        normal = np.asarray(backing_face["normal"])
        if (abs(normal @ plate["normal"]) < .9999
                or abs(normal @ np.asarray(host_face["normal"])) < .9999):
            continue
        rings = [(np.asarray(loop["vertices"])-origin) @ uv for loop in host_face["loops"]]
        if not rings:
            continue
        outer = max(rings, key=lambda ring: Polygon(ring).area)
        for start, end in zip(outer, np.roll(outer, -1, axis=0)):
            delta = end-start
            edge_length = np.linalg.norm(delta)
            if edge_length < longest/2 or abs(np.dot(delta/edge_length, long_axis)) < .98:
                continue
            root = LineString((start, end))
            backed_length = root.intersection(strip.buffer(.1)).length
            if backed_length < longest/2:
                continue
            strip_points = np.asarray(strip.exterior.coords[:-1])
            relative = strip_points-start
            signed = (relative[:, 0]*delta[1] - relative[:, 1]*delta[0]) / edge_length
            if min(signed) >= -.1 or max(signed) <= .1:
                continue
            return dict(hosts=[host], weldIds=weld_ids, rootFace=backing_face_id,
                        hostFace=host_face_id, rootLengthMm=backed_length,
                        jointSource="母材成品边界、单侧贴背及模型焊缝")
    return None


def _face_region(face, origin, uv):
    region = Polygon()
    for loop in face["loops"]:
        poly = Polygon((np.asarray(loop["vertices"])-origin) @ uv)
        if poly.is_valid:
            region = region.symmetric_difference(poly)
    return region


def open_root_backing(pid, plate, contacts, geometry, bounds, welds):
    """One host can locate the strip. Look across its prepared root for a finite opposing land."""
    if not contacts:
        return None
    corners = np.array(Polygon((plate["outline"]-plate["outline"][0]) @
                               basis(plate["normal"])).minimum_rotated_rectangle.exterior.coords)
    lengths = np.linalg.norm(np.diff(corners,axis=0),axis=1)
    if min(lengths) <= 0 or max(lengths) < 3*min(lengths):
        return None
    longest = max(lengths)
    pts = plate["points"]
    neighbours = [p for p,(lo,hi) in bounds.items() if p in geometry
                  and np.all(lo <= pts.max(0)+min(lengths)) and np.all(hi >= pts.min(0)-min(lengths))]
    for host,fid,hid,_ in contacts:
        support = plate["faces"][fid]
        n = np.asarray(support["normal"])
        if abs(n @ plate["normal"]) < .9999:
            continue
        origin = np.asarray(support["loops"][0]["vertices"][0])
        uv = basis(n)
        strip = _face_region(support,origin,uv)
        material = next(f for f in geometry[host]["finalFaces"] if f["id"]==hid)
        boundary = _face_region(material,origin,uv).boundary
        for bevel in geometry[host]["finalFaces"]:
            normal = np.asarray(bevel["normal"])
            cosine = normal @ n
            if not .1 < cosine < .98:
                continue
            outward = normal-cosine*n
            outward /= np.linalg.norm(outward)
            ring = np.asarray(bevel["loops"][0]["vertices"])
            heights = (ring-origin) @ n
            low, high = min(heights), max(heights)
            if not -.1 <= low <= plate["thickness"] or high-low < .1:
                continue
            for a,b in zip(ring,np.roll(ring,-1,axis=0)):
                if max(abs((np.array([a,b])-origin)@n-low)) > .1:
                    continue
                ends = np.array([a,b])-low*n
                root = LineString((ends-origin)@uv)
                if root.intersection(boundary.buffer(.1)).intersection(strip).length < longest/2:
                    continue
                for other in neighbours:
                    if other in (pid, host):
                        continue
                    weld_ids = []
                    for pair in (frozenset((str(pid), str(host))),
                                 frozenset((str(pid), str(other))),
                                 frozenset((str(host), str(other)))):
                        weld_ids.extend(welds.get(pair, []))
                    if not weld_ids:
                        continue
                    for face in geometry[other]["finalFaces"]:
                        m = np.asarray(face["normal"])
                        if m @ outward > -.98:
                            continue
                        o = np.asarray(face["loops"][0]["vertices"][0])
                        gaps = ((o-ends)@m)/(outward@m)
                        if min(gaps) < -.1 or max(gaps) > min(lengths)/2:
                            continue
                        far = ends + gaps[:,None]*outward
                        if LineString((far-origin)@uv).intersection(strip).length < longest/2:
                            continue
                        plane = basis(m)
                        region = _face_region(face,o,plane).buffer(.1)
                        # Check the same length of joint through the root and the groove mouth.
                        common = root.intersection(strip).intersection(boundary.buffer(.1))
                        for z in (.05, high-.05):
                            line = far + z*(n-(n@m)/(outward@m)*outward)
                            trace = LineString((line-o)@plane)
                            hit = trace.intersection(region)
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
                            if common.length >= longest/2:
                                return dict(hosts=[host,other],rootFace=fid,bevelFace=bevel["id"],
                                            opposingFace=face["id"],rootLengthMm=common.length,
                                            rootGapMm=float(np.mean(gaps)),landHeightMm=float(low),
                                            weldIds=weld_ids,
                                            jointSource="缝根背衬及接头相关模型焊缝")
    return None


def lifting_match(plate, row, contacts, template, neighbours):
    if not template or abs(plate["thickness"]-template["thicknessMm"]) > .1:
        return None
    welded = {r["host"] for r in row["roots"] if any(x["kind"]=="模型焊缝" for x in r["relations"])}
    reference = Polygon(template["outerRingMm"])
    n = plate["normal"]
    for left,right in combinations(contacts,2):
        host, fid, hid, hit = left
        if host not in welded or (right[0],right[2]) != (host,hid) or fid == right[1]:
            continue
        up = -np.asarray(plate["faces"][fid]["normal"])
        if abs(up@n) > .001 or np.dot(plate["faces"][right[1]]["normal"],up) > -.9999:
            continue
        x = np.cross(up,n)
        x /= np.linalg.norm(x)
        uv = np.column_stack([x,up])
        origin = np.array(hit["point"])
        xy = (plate["outline"]-origin) @ uv
        start = xy[:,0].min()
        shape = Polygon(xy-[start,0])
        if shape.boundary.hausdorff_distance(reference.boundary) > .1:
            continue
        center = origin + uv @ (np.array(template["eyeCenterMm"])+[start,0])
        center += n * (np.mean([min(plate["points"]@n),max(plate["points"]@n)])-center@n)
        # Compare the measured circular clearance on both sides with local solids.
        # Use a conservative box inside the eye; an obstructing part triggers review.
        radius = template["eyeRadiusMm"]-.1
        depth = plate["thickness"]/2 + template["eyeRadiusMm"]
        half = abs(x)*radius + abs(up)*radius + abs(n)*depth
        if any(np.all(lo <= center+half) and np.all(hi >= center-half) for lo,hi in neighbours):
            return None
        return dict(host=host, feet=[fid,right[1]], hostFace=hid, eyeCenter=center.tolist(),
                    template=template["reference"])
    return None

def diaphragm_joint_backing(pid, plate, adjacent, diaphragms, plates, geometry, welds):
    """Locate a narrow strip along a known diaphragm perimeter and its actual box wall."""
    uv = basis(plate["normal"])
    origin = plate["outline"][0]
    rect = Polygon((plate["outline"]-origin) @ uv).minimum_rotated_rectangle
    corners = np.array(rect.exterior.coords)[:4]
    edges = np.roll(corners,-1,axis=0)-corners
    lengths = np.linalg.norm(edges,axis=1)
    width, length = min(lengths), max(lengths)
    if length < 3*width or width <= 0:
        return
    along = edges[np.argmax(lengths)] / length
    center = corners.mean(axis=0)
    probes = origin + (center + np.outer([-.5,0,.5],along)*length) @ uv.T
    for panel, fid, panel_face, hit in adjacent:
        if panel not in diaphragms or abs(plates[panel]["normal"] @ plate["normal"]) < .94:
            continue
        if abs(np.dot(plate["faces"][fid]["normal"], plate["normal"])) < .94:
            continue
        outline = (plates[panel]["outline"]-origin) @ uv
        for a,b in zip(outline,np.roll(outline,-1,axis=0)):
            edge = b-a
            size = np.linalg.norm(edge)
            if size == 0 or abs(edge @ along)/size < .98:
                continue
            segment = LineString([a,b])
            if max(segment.distance(Point(q)) for q in (probes-origin) @ uv) > width:
                continue
            wall_distances = {}
            for wall in diaphragms[panel]["hosts"]:
                distances = np.full(3,np.inf)
                for face in geometry[wall]["finalFaces"]:
                    n = np.asarray(face["normal"])
                    base = np.asarray(face["loops"][0]["vertices"][0])
                    offsets = probes-base
                    if np.min(abs(offsets @ n)) > width:
                        continue
                    axes = basis(n)
                    land = _face_region(face,base,axes)
                    gap = [land.distance(Point(q)) for q in offsets @ axes]
                    distances = np.minimum(distances,np.hypot(offsets @ n,gap))
                wall_distances[wall] = distances
            seam_wall = min(wall_distances,key=lambda w:max(wall_distances[w]))
            if max(wall_distances[seam_wall]) > width:
                continue
            pairs = [(pid,wall) for wall,dist in wall_distances.items() if min(dist) <= width]
            pairs += [(panel,seam_wall),(pid,panel)]
            joints = [dict(parts=[a,b],ids=welds[frozenset((a,b))]) for a,b in pairs
                      if welds.get(frozenset((a,b)))]
            if joints:
                return dict(diaphragm=panel, seamWall=seam_wall, weldRelations=joints,
                            contactFaces=[fid,panel_face],jointSource="窄板沿隔板与箱壁接头贴背")
