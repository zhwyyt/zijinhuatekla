"""Bolt axes, finite hole sites, rim associations and projected marker locations."""
from hashlib import sha256
import json

import numpy as np
from shapely.geometry import Point, Polygon

from .. import tolerances as tol
from .sections import basis


def bolt_frames(batch, manifest):
    raw = (batch/"connections.json").read_bytes()
    checksum = next(ref["sha256"] for ref in manifest["files"] if ref["path"]=="connections.json")
    if sha256(raw).hexdigest() != checksum:
        raise ValueError("孔组坐标与冻结批次的摘要不符")
    axes, studs = {}, set()
    data = json.loads(raw)
    for group in data["boltGroups"]:
        standard = group["properties"].get("BoltStandard", {}).get("value")
        if standard == "STUD":
            studs.add(group["identity"]["id"])
            continue
        frame = group["coordinateSystem"].get("value")
        if frame:
            axis = np.cross(frame["axisX"], frame["axisY"])
            if np.linalg.norm(axis):
                axes[group["identity"]["id"]] = axis / np.linalg.norm(axis)
    return axes, studs


def _hole_lands(faces):
    lands = []
    for index, face in enumerate(faces):
        normal = np.asarray(face["normal"])
        uv = basis(normal)
        origin = np.asarray(face["loops"][0]["vertices"][0])
        rings = [Polygon((np.asarray(loop["vertices"])-origin) @ uv) for loop in face["loops"]]
        outer = max(rings, key=lambda ring: ring.area)
        region = Polygon(outer.exterior, [ring.exterior for ring in rings if ring is not outer])
        lands.append((index, origin, normal, uv, region))
    return lands


def _locate_bolt(point, axis, radius, lands):
    marks = []
    if axis is None:
        return marks
    for index, origin, normal, uv, region in lands:
        cosine = normal @ axis
        if abs(cosine) < 1e-6:
            continue
        center = point + axis * (((origin-point) @ normal) / cosine)
        if not region.covers(Point((center-origin) @ uv)):
            continue
        mark = dict(face=index, center=center.tolist())
        if radius:
            # Project the nominal cylinder rim along the bolt axis onto this face.
            radial = basis(axis) * radius
            mark["radii"] = (radial-np.outer(axis, normal @ radial)/cosine).T.tolist()
        marks.append(mark)
    return marks


def hole_sites(part, axes, stud_ids):
    """Serialize measurements and their group/opening references before interpretation."""
    sites = []
    markers = dict(rims=[], bolts=[], unlocated=0)
    for group in part["boltGroups"]:
        gid = group["id"]
        if gid in stud_ids:
            continue
        axis = axes.get(gid)
        for index, xyz in enumerate(group["positions"]):
            point = np.asarray(xyz)
            for site in sites:
                delta = point-site["point"]
                other = site["axis"]
                if other is None or axis is None:
                    separation = np.linalg.norm(delta)
                elif abs(axis @ other) >= tol.PARALLEL_COS:
                    separation = np.linalg.norm(np.cross(delta,axis))
                else:
                    continue
                if separation <= SITE_MATCH_MM:
                    break
            else:
                site = dict(point=point, axis=axis, groupPositions=[], groups=[], openings=[])
                sites.append(site)
                separation = 0.
            site["groupPositions"].append(dict(groupId=gid,index=index,offsetMm=float(separation)))
            if gid not in site["groups"]:
                site["groups"].append(gid)
    face_index = {face["id"]:i for i,face in enumerate(part["finalFaces"])}
    openings = []
    matched = set()
    for j, opening in enumerate(part["openings"]):
        rims = opening["rims"]
        for rim in rims:
            i = face_index[rim["face"]]
            k = next(k for k,loop in enumerate(part["finalFaces"][i]["loops"]) if loop["id"]==rim["loop"])
            markers["rims"].append([i,k])
        normal = np.asarray(part["finalFaces"][face_index[rims[0]["face"]]]["normal"])
        matches, unknown = [], []
        for i,site in enumerate(sites):
            axis = site["axis"]
            if axis is None:
                distance = np.linalg.norm(np.cross(np.asarray(rims[0]["center"])-site["point"],normal))
                if distance <= SITE_MATCH_MM:
                    unknown.append(i)
                continue
            dist = max(np.linalg.norm(np.cross(np.asarray(r["center"])-site["point"],axis)) for r in rims)
            if dist <= SITE_MATCH_MM:
                matches.append(dict(site=i,maxOffsetMm=float(dist)))
                matched.add(i)
        if len(matches)==1:
            sites[matches[0]["site"]]["openings"].append(j)
        openings.append(dict(opening=j,matches=matches,unorientedSites=unknown))
    groups = {g["id"]:g for g in part["boltGroups"]}
    lands = _hole_lands(part["finalFaces"]) if len(matched)<len(sites) else []
    for i,site in enumerate(sites):
        sizes = {groups[gid].get("declaredHole", {}).get("baseDiameterMm") for gid in site["groups"]}
        diameter = next(iter(sizes)) if len(sizes)==1 else None
        if i not in matched:
            marks = _locate_bolt(site["point"],site["axis"],diameter/2 if diameter else None,lands)
            if marks:
                markers["bolts"].append(marks)
            else:
                markers["unlocated"] += 1
        site["point"] = site["point"].tolist()
        site["axis"] = site["axis"].tolist() if site["axis"] is not None else None
    return dict(sites=sites,openings=openings,markers=markers,siteMatchMm=SITE_MATCH_MM)


# Historical hole-record association distance. Kept visible in each fact for the tolerance review.
SITE_MATCH_MM = tol.HOLE_SITE_MATCH_MM
