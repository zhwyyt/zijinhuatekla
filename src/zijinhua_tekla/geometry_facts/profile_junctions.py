"""Finite end-face measurements used by profile continuity decisions."""
import numpy as np
from shapely.geometry import Polygon, shape
from shapely.ops import unary_union

from .. import tolerances as tol
from .sections import basis


def end_face_contact(profile, host, forward, *, full_face=False):
    """Measure opposing axial face overlap, optionally requiring full coverage."""
    forward = np.asarray(forward)
    for profile_face in profile["finalFaces"]:
        normal = np.asarray(profile_face["normal"])
        if normal @ forward < np.cos(np.radians(45)):
            continue
        origin = np.asarray(profile_face["loops"][0]["vertices"][0])
        uv = basis(normal)

        def material(face):
            rings = [(np.asarray(loop["vertices"]) - origin) @ uv for loop in face["loops"]]
            return Polygon(rings[0], rings[1:])

        profile_region = material(profile_face)
        if not profile_region.is_valid:
            continue
        if full_face and any(
            np.max((np.asarray(loop["vertices"]) - origin) @ normal) > .1
            for face in profile["finalFaces"] for loop in face["loops"]
        ):
            continue
        overlaps, host_faces = [], []
        for host_face in host["finalFaces"]:
            if normal @ host_face["normal"] > -tol.PARALLEL_COS:
                continue
            offsets = (np.asarray(host_face["loops"][0]["vertices"]) - origin) @ normal
            if max(abs(offsets)) > .1:
                continue
            host_region = material(host_face)
            if not host_region.is_valid:
                continue
            overlap = profile_region.intersection(host_region)
            if overlap.area <= .01:
                continue
            if not full_face:
                return dict(faces=[profile_face["id"], host_face["id"]], overlapMm2=overlap.area)
            overlaps.append(overlap)
            host_faces.append(host_face["id"])
        if overlaps:
            covered = unary_union(overlaps)
            if covered.buffer(.1).covers(profile_region):
                return dict(faces=[profile_face["id"], *host_faces], overlapMm2=covered.area)
    return None


def bridging_land(pid, members, scan, near, tip, corridor, parts, lands):
    """Measure a plate's opposing axial interfaces between two profile stations."""
    direction = np.sign(near - tip) * np.asarray(scan["direction"])
    window = scan["frames"][min(near, tip):max(near, tip) + 1]
    candidates = {part_id for frame in window for part_id, section in frame["sections"].items()
                  if (part_id, pid) in lands and shape(section).intersection(corridor).area > .01}
    for part_id in sorted(candidates - members - {pid}):
        normals = {face["id"]: np.asarray(face["normal"]) @ direction
                   for face in parts[part_id]["finalFaces"]}
        entry = [face_id for face_id in lands[part_id, pid]
                 if normals[face_id] < -np.cos(np.radians(45))]
        exits = {member: [face_id for face_id in lands.get((part_id, member), [])
                          if normals[face_id] > np.cos(np.radians(45))]
                 for member in members}
        exits = {member: face_ids for member, face_ids in exits.items() if face_ids}
        if entry and len(exits) >= min(2, len(members)):
            return dict(partId=part_id, profileSideFaces=entry, bodySideFaces=exits)
