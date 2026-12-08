"""Prepare a closed planar shell once, then deliver finite faces to arbitrary section stations."""
from collections import Counter

import numpy as np
from shapely.geometry import Polygon, mapping, shape

from .sections import NUM, PLANE_TOL, basis


def prepare_faces(faces, *, collect_points=True):
    if not faces:
        raise ValueError("empty final solid")
    vertices, edges, prepared = [], Counter(), []
    for face in faces:
        normal = np.array(face["normal"], dtype=float)
        normal /= np.linalg.norm(normal)
        loops = [np.asarray(loop["vertices"], float) for loop in face["loops"]]
        if not loops or any(p.ndim != 2 or p.shape[1] != 3 or len(p) < 3 or not np.isfinite(p).all() for p in loops):
            raise ValueError("invalid face loop")
        origin = loops[0][0]
        residual = max(float(np.max(np.abs((loop-origin) @ normal))) for loop in loops)
        if np.isfinite(normal).all() and residual > PLANE_TOL:
            # The exported normal through the first corner can overstate
            # warp. Fit only the working plane; retain the original 3D edges.
            points = np.unique(np.concatenate(loops), axis=0)
            origin = points.mean(axis=0)
            _, _, axes = np.linalg.svd(points-origin, full_matrices=False)
            fitted = axes[-1]
            normal = fitted if normal @ fitted >= 0 else -fitted
            residual = float(np.max(np.abs((points-origin) @ normal)))
        if not np.isfinite(normal).all() or residual > PLANE_TOL:
            raise ValueError("non-planar or invalid face")
        uv = basis(normal)
        region = Polygon()
        for loop in loops:
            ring = Polygon((loop-origin) @ uv)
            if not ring.is_valid or ring.area <= NUM*NUM:
                raise ValueError("invalid planar ring")
            region = region.symmetric_difference(ring)
            if collect_points:
                vertices.extend(loop)
            for a, b in zip(loop, np.roll(loop, -1, axis=0)):
                ka, kb = tuple(np.round(a / NUM).astype(np.int64)), tuple(np.round(b / NUM).astype(np.int64))
                if ka != kb:
                    edges[tuple(sorted((ka, kb)))] += 1
        prepared.append({"id": face["id"], "origin": origin, "normal": normal,
                         "uv": uv, "region": region, "loops": loops, "residualMm": residual})
    if any(count != 2 for count in edges.values()):
        raise ValueError("non-closed planar shell edge incidence")
    result = dict(state="PLANAR_SHELL_READY", faces=prepared,
                  maxPlaneResidualMm=max(face["residualMm"] for face in prepared))
    if collect_points:
        result["points"] = np.unique(np.asarray(vertices), axis=0)
    return result


def section_shell_facts(part):
    """Store the working planes, finite regions and source loop references for L7."""
    try:
        shell = prepare_faces(part["finalFaces"], collect_points=False)
    except (KeyError, TypeError, ValueError, np.linalg.LinAlgError) as error:
        return dict(state="UNRESOLVED", reason=str(error))
    material = part["localGeometry"]["materialVertices"]
    index = {tuple(point): i for i,point in enumerate(material)}
    records = []
    for f in shell["faces"]:
        records.append(dict(faceId=f["id"], normal=f["normal"].tolist(), origin=f["origin"].tolist(),
            axes=f["uv"].tolist(), region=mapping(f["region"]), residualMm=f["residualMm"],
            loopVertexIndices=[[index[tuple(pt)] for pt in ring] for ring in f["loops"]]))
    result = dict(state=shell["state"], faces=records, maxPlaneResidualMm=shell["maxPlaneResidualMm"])
    if part.get("family") == "带弧段型材路径":
        from .curved_path import measure_curved_path
        result["curvedPath"] = measure_curved_path(part, shell["faces"])
    return result


def assembly_shell(member_ids, lookup, manifest, digests):
    """Restore the frozen working faces. Every loop refers to published material vertices."""
    if len(member_ids) != len(lookup) or set(member_ids) != lookup.keys():
        raise ValueError("构件成员实例与单件事实不符")
    parts = []
    for pid in member_ids:
        item = lookup[pid]
        path = f"parts/{pid}.json"
        if digests.get(path) != item["sourceSha256"]:
            raise ValueError(f"{pid} 单件几何来源摘要与冻结清单不符")
        shell = item.get("sectionShell")
        if shell is None:
            raise ValueError(f"{pid} 缺少切片用有限面，请重建单件几何")
        part = dict(partId=pid, position=item["part"], state=shell["state"])
        if shell["state"] == "PLANAR_SHELL_READY":
            points = np.asarray(item["localGeometry"]["materialVertices"])
            part.update(points=points, faces=[dict(id=f["faceId"], normal=np.asarray(f["normal"]),
                origin=np.asarray(f["origin"]), uv=np.asarray(f["axes"]), region=shape(f["region"]),
                loops=[points[indices] for indices in f["loopVertexIndices"]]) for f in shell["faces"]])
        else:
            part["reason"] = shell["reason"]
            local = item.get("localGeometry", {})
            points = np.asarray(local.get("materialVertices", []), dtype=float)
            bounds = local.get("boundsGlobalMm")
            if (points.ndim == 2 and points.shape[1] == 3 and len(points)
                    and np.isfinite(points).all() and bounds is not None
                    and np.allclose([points.min(axis=0), points.max(axis=0)], bounds)):
                part["points"] = points
            else:
                part["impactUnknown"] = True
        parts.append(part)
    return dict(parts=parts, batchId=manifest["batchId"], digests=digests)
