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
        if normal @ forward < np.cos(np.radians(tol.FACING_DEG)):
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
            np.max((np.asarray(loop["vertices"]) - origin) @ normal) > tol.SNAP_MM
            for face in profile["finalFaces"] for loop in face["loops"]
        ):
            continue
        overlaps, host_faces = [], []
        for host_face in host["finalFaces"]:
            if normal @ host_face["normal"] > -tol.PARALLEL_COS:
                continue
            offsets = (np.asarray(host_face["loops"][0]["vertices"]) - origin) @ normal
            if max(abs(offsets)) > tol.SNAP_MM:
                continue
            host_region = material(host_face)
            if not host_region.is_valid:
                continue
            overlap = profile_region.intersection(host_region)
            if overlap.area <= tol.AREA_PRESENT_MM2:
                continue
            if not full_face:
                return dict(faces=[profile_face["id"], host_face["id"]], overlapMm2=overlap.area)
            overlaps.append(overlap)
            host_faces.append(host_face["id"])
        if overlaps:
            covered = unary_union(overlaps)
            if covered.buffer(tol.SNAP_MM).covers(profile_region):
                return dict(faces=[profile_face["id"], *host_faces], overlapMm2=covered.area)
    return None


def junction_facts(pid, members, scan, near, tip, parts, lands):
    """Measure axial interfaces and the material present between two end stations."""
    frames = scan["frames"]
    anchor = unary_union([shape(frames[near]["sections"][member]) for member in members])
    corridor = anchor.convex_hull.intersection(shape(frames[tip]["sections"][pid]).convex_hull)
    if corridor.area <= tol.AREA_PRESENT_MM2:
        return {}
    if lands is None:
        return dict(issues=["缺少同批有限面接触，需重建跨件关系"])
    direction = np.sign(near-tip) * np.asarray(scan["direction"])
    limit = np.cos(np.radians(45))
    issues = set()

    def axial_faces(part_id, peer, sign):
        planes = parts[part_id].get("localGeometry", {}).get("facePlanes", {})
        faces = []
        for face_id in lands.get((part_id, peer), ()):
            normal = planes.get(face_id, {}).get("normal")
            if normal is None:
                issues.add(f"{part_id}/{face_id} 缺少面法向，需重建单件几何")
                faces.append(False)
            else:
                faces.append(float(np.dot(normal, direction)) * sign > limit)
        return faces

    direct = []
    for member in sorted(members):
        profile_faces = axial_faces(pid, member, 1)
        host_faces = axial_faces(member, pid, -1)
        if any(a and b for a, b in zip(profile_faces, host_faces)):
            direct.append(member)
    window = frames[min(near, tip):max(near, tip)+1]
    stations = []
    candidates = set()
    for i, frame in enumerate(window):
        material = {part_id for part_id, section in frame["sections"].items()
                    if shape(section).intersection(corridor).area > tol.AREA_PRESENT_MM2}
        candidates.update(material & parts.keys())
        if 0 < i < len(window)-1:
            stations.append(dict(material=sorted(material), issues=frame["issues"]))
    bridges = []
    for plate in sorted(candidates - members - {pid}):
        entry = [face for face, axial in zip(lands.get((plate, pid), ()), axial_faces(plate, pid, -1)) if axial]
        if not entry:
            continue
        exits = {}
        for member in sorted(members):
            faces = [face for face, axial in zip(lands.get((plate, member), ()), axial_faces(plate, member, 1)) if axial]
            if faces:
                exits[member] = faces
        bridges.append(dict(partId=plate, profileSideFaces=entry, bodySideFaces=exits))
    return dict(direct=direct, bridges=bridges, stations=stations, issues=sorted(issues))
