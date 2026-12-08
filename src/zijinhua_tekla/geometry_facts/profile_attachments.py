import numpy as np

from .. import tolerances as tol
from .material_boundary import plate_panel


def profile_branch_position_facts(part, axis_origin, body_axis, roots, end_roots=()):
    """Measure candidate branch geometry from L2 and L3 facts."""
    if part.get("family") not in ("直型材", "整体 H 型钢"):
        return dict(state="NOT_APPLICABLE")
    local = part.get("localGeometry", {})
    planes = local.get("facePlanes")
    extremes = part.get("straightBeamAxialExtremeVertices")
    native = part.get("native", {})
    if (planes is None or extremes is None or not native.get("pathStart")
            or not native.get("pathEnd")):
        return dict(state="UNAVAILABLE", reason="缺少型材端点、轴线或局部面法向事实")
    axis = np.subtract(native["pathEnd"], native["pathStart"]).astype(float)
    axis_length = np.linalg.norm(axis)
    if axis_length <= 0:
        return dict(state="UNRESOLVED", reason="型材轴线长度为零")
    axis /= axis_length
    ends = np.array([np.mean(points, axis=0) for points in extremes])
    body_axis = np.asarray(body_axis)
    radial = ends - axis_origin
    radii = np.linalg.norm(radial - np.outer(radial @ body_axis, body_axis), axis=1)
    root_witnesses = []
    for root in roots:
        side = int(part["id"] > root["host"])
        for hit in root["interfaces"]:
            face_id = hit["faces"][side]
            face = planes.get(face_id)
            if face is None:
                continue
            root_witnesses.append(dict(host=root["host"], faces=[face_id, hit["faces"][1-side]],
                overlapMm2=hit["areaMm2"], signedOffsetsMm=hit["signedOffsetsMm"], point=hit["point"],
                kind=hit["kind"], axisAlignment=abs(float(np.dot(face["normal"], axis))),
                axisPositionMm=float(np.dot(hit["point"], axis))))
    root_witnesses.sort(key=lambda hit: -hit["overlapMm2"])
    contact_points = [hit["point"] for root in roots for hit in root["contacts"]]
    contact_anchor = np.mean(contact_points, axis=0) if contact_points else None
    return dict(state="READY", axis=axis.tolist(), bodyAxis=body_axis.tolist(),
                bodyAxisAlignment=abs(float(np.dot(axis, body_axis))), ends=ends.tolist(),
                endVertices=extremes,
                axisPositionsMm=(ends @ axis).tolist(), radialDistancesMm=radii.tolist(),
                rootWitnesses=root_witnesses, contactAnchor=contact_anchor.tolist() if contact_anchor is not None else None,
                contactAnchorAxisPositionMm=float(np.dot(contact_anchor, axis)) if contact_anchor is not None else None,
                contactRootHosts=sorted({root["host"] for root in roots if root["contacts"]}),
                rootHosts=sorted({root["host"] for root in roots}),
                endRoots=[dict(root, axisPositionMm=float(np.dot(root["point"], axis))) for root in end_roots])


def profile_plate_position(plate, core, dimensions, hits, side, tolerance_mm):
    """Measure plate position and H-profile contact faces from published facts."""
    plate_local = plate.get("localGeometry", {})
    core_local = core.get("localGeometry", {})
    plate_faces = plate_local.get("facePlanes")
    core_faces = core_local.get("facePlanes")
    vertices = plate_local.get("materialVertices")
    if plate_faces is None or core_faces is None or vertices is None:
        return dict(state="UNAVAILABLE", reason="缺少局部面与材料顶点事实，需重建单件几何")

    panel = plate_panel(plate)
    if panel is None:
        return dict(state="NO_PANEL_FACT")

    frame = core["frame"]
    axis_x = np.asarray(frame["axisX"], dtype=float)
    axis_x /= np.linalg.norm(axis_x)
    axis_y = np.asarray(frame["axisY"], dtype=float)
    axis_z = np.cross(axis_x, axis_y)
    axis_z /= np.linalg.norm(axis_z)
    axes = np.column_stack((axis_x, np.cross(axis_z, axis_x), axis_z))

    plate_normal = np.asarray(panel["plateNormal"])
    if abs(plate_normal @ axes[:, 0]) < tol.PARALLEL_COS:
        return dict(state="NOT_ALIGNED")

    height, width, web, flange = dimensions
    origin = np.asarray(frame["origin"])
    transverse = (np.asarray(vertices) - origin) @ axes[:, 2]
    overhang = float(max(abs(transverse)) - width / 2)
    web_faces, flange_faces = [], []
    for hit in hits:
        face_id = hit["faces"][side]
        face_normal = np.asarray(core_faces[face_id]["normal"]) @ axes
        _, y_offset, z_offset = (np.asarray(hit["point"]) - origin) @ axes
        if abs(face_normal[2]) >= tol.PARALLEL_COS and abs(abs(z_offset) - web / 2) <= tolerance_mm:
            web_faces.append(face_id)
        if abs(face_normal[1]) >= tol.PARALLEL_COS and abs(abs(y_offset) - (height / 2 - flange)) <= tolerance_mm:
            flange_faces.append(face_id)

    on_web_side = (transverse.min() >= web / 2 - tolerance_mm
                   or transverse.max() <= -web / 2 + tolerance_mm)
    return dict(state="READY", beyondFlangeMm=overhang, webFaces=web_faces,
                flangeFaces=flange_faces, onWebSide=bool(on_web_side))
