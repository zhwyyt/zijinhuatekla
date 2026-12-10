"""Finite contacts and edge spans for an oriented plate with identified neighbouring segments."""
import numpy as np

from shapely.geometry import Point, Polygon

from .material_boundary import plate_panel
from .sections import basis
from .. import tolerances as tol


def panel_supports(part, axis, roots, geometry):
    """Measure finite edge support independently of the engineering role of the host."""
    panel = plate_panel(part)
    if panel is None or not part["localGeometry"].get("facePlanes"):
        return dict(status="UNAVAILABLE", reason="板段或面法向缺失")
    supports = {}
    for root in roots:
        host = root["host"]
        side = int(part["id"] > host)
        lands = {r["regionId"]: r for r in geometry[host].get("localGeometry", {}).get("regions", [])
                 if r.get("plateNormal") is not None and r.get("broadFaceIds")}
        for h in root.get("interfaces", []):
            edge, land = h["faces"][side], h["faces"][1-side]
            ids = h.get("regionIds", [[], []])
            land_ids = [i for i in ids[1-side] if i in lands and land in lands[i]["broadFaceIds"]]
            if (panel["regionId"] not in ids[side] or not land_ids or not h.get("areaMm2")
                    or edge in panel["broadFaceIds"] or h["contactState"] not in ("COPLANAR", "CLEARANCE")
                    or abs(np.dot(part["localGeometry"]["facePlanes"][edge]["normal"], panel["plateNormal"])) >= tol.PERP_COS_20):
                continue
            supports[host] = dict(kind="板边与板面贴合" if h["contactState"]=="COPLANAR" else "板边投影落在母材上",
                                  faces=[edge,land],regionIds=[[panel["regionId"]],land_ids],
                                  areaMm2=h["areaMm2"],signedOffsetsMm=h["signedOffsetsMm"])
            break
        if host in supports:
            continue
        for h in sorted(root.get("edgeSupports", []),key=lambda h:-h["lengthMm"]):
            region = lands.get(h["regionIds"][1-side])
            if (h["edgeSide"] != side or h["regionIds"][side] != panel["regionId"] or not region
                    or h["faces"][1-side] not in region["broadFaceIds"]):
                continue
            direction = np.subtract(*h["boundary"])
            path = next((c["axis"] for c in region.get("candidates",[]) if c["source"]=="路径"),axis)
            depth = np.cross(path,region["plateNormal"])
            norm = np.linalg.norm(depth)
            if norm < .01:
                continue
            height = abs(direction @ (depth/norm))
            # A long transverse edge must span the panel, not just touch a corner.
            spans = [c["spanMm"] for c in panel.get("candidates",[])
                     if abs(np.dot(c["axis"],direction)) >= tol.SUPPORT_LENGTH_RATIO*h["lengthMm"]]
            if not spans or height < max(panel["thicknessMm"],max(spans)/2,abs(direction @ path)):
                continue
            supports[host] = dict(kind="成品板边沿深度承接",faces=[h["faces"][side],h["faces"][1-side]],
                                  regionIds=[[panel["regionId"]],[region["regionId"]]],
                                  supportedLengthMm=h["lengthMm"], depthSpanMm=float(height), alignedSpanMm=max(spans),
                                  signedOffsetsMm=h["signedOffsetsMm"],
                                  boundary=h["boundary"])
            break
    angle = float(np.degrees(np.arcsin(np.clip(abs(np.dot(panel["plateNormal"], axis)), 0, 1))))
    return dict(status="MEASURED", regionId=panel["regionId"], angleToAxisDeg=angle, hosts=supports)


def edge_support_faces(plate, contacts, geometry, axis):
    """Host faces a plate rests on through its edges, with their normals, whatever the host is.

    Normals come from the host's own final faces, so the web and flange faces of a single rolled
    profile count as separate faces exactly like separate web and flange plates.
    `contacts` are `(host, own face, host face, hit)` tuples.
    """
    if plate is None:
        return None
    faces = []
    for host, face, host_face, hit in contacts:
        if (face in plate["broadSurfaces"] or hit.get("areaMm2", 0) <= 0
                or hit.get("contactState") not in ("COPLANAR", "CLEARANCE") or host not in geometry):
            continue
        land = next((f for f in geometry[host].get("finalFaces", []) if f["id"] == host_face), None)
        if land is not None and all((host, host_face) != (f["host"], f["hostFace"]) for f in faces):
            # How far the plate reaches beyond this face when projected onto its plane.
            uv = basis(np.asarray(land["normal"], float))
            origin = np.asarray(land["loops"][0]["vertices"][0], float)
            outline = Polygon((np.asarray(land["loops"][0]["vertices"], float) - origin) @ uv)
            beyond = max(outline.distance(Point(q)) for q in (plate["points"] - origin) @ uv) if outline.is_valid else None
            faces.append(dict(host=host, hostFace=host_face, edgeFace=face, normal=[float(v) for v in land["normal"]],
                              areaMm2=float(hit["areaMm2"]), beyondFaceMm=beyond))
    pairs = [dict(faces=[i, j], normalCos=float(np.dot(a["normal"], b["normal"])))
             for i, a in enumerate(faces) for j, b in enumerate(faces) if i < j]
    return dict(axisNormalCos=float(abs(np.asarray(axis, float) @ plate["normal"])), faces=faces, pairs=pairs)
