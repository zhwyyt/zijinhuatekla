import numpy as np
from shapely.geometry import Polygon


def face_area_facts(faces):
    """Measure finite planar face material area, subtracting nested loop regions."""
    results = {}
    for face in faces:
        face_id = face["id"]
        try:
            normal = np.asarray(face["normal"], dtype=float)
            normal_length = np.linalg.norm(normal)
            if not np.isfinite(normal).all() or normal_length <= 0:
                raise ValueError("invalid face normal")
            normal /= normal_length
            reference = np.eye(3)[np.argmin(np.abs(normal))]
            u = np.cross(normal, reference)
            u /= np.linalg.norm(u)
            v = np.cross(normal, u)
            origin = np.asarray(face["loops"][0]["vertices"][0], dtype=float)
            region = Polygon()
            for loop in face["loops"]:
                vertices = np.asarray(loop["vertices"], dtype=float)
                if vertices.ndim != 2 or vertices.shape[1] != 3 or not np.isfinite(vertices).all():
                    raise ValueError("invalid face loop")
                points = (vertices - origin) @ np.column_stack((u, v))
                polygon = Polygon(points)
                if not polygon.is_valid or polygon.area <= 0:
                    raise ValueError("invalid planar region")
                region = region.symmetric_difference(polygon)
            results[face_id] = dict(state="READY", areaMm2=float(region.area))
        except (KeyError, IndexError, TypeError, ValueError, np.linalg.LinAlgError) as error:
            results[face_id] = dict(state="UNRESOLVED", reason=str(error))
    state = "READY" if all(item["state"] == "READY" for item in results.values()) else "PARTIAL"
    return dict(state=state, faces=results)
