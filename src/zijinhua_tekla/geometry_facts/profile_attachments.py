import numpy as np

from .. import tolerances as tol
from .material_boundary import plate_panel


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
