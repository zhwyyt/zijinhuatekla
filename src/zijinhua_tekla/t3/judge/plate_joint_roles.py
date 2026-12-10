"""Local joint evidence for the staged part-role ledger (millimetres)."""
from ... import tolerances as tol
from ...interpretation.edge_connection import opposite_edge_connection
from ...geometry_facts.material_boundary import measured_vertices as solid_points, plate_data, plate_panel
from ...interpretation.panel_support import transverse_h_rib


def local_contacts(pid, row):
    result = []
    for root in row["roots"]:
        side = int(pid > root["host"])
        for h in root["contacts"]:
            result.append((root["host"], h["faces"][side], h["faces"][1-side], h))
    return result


def lifting_eye(facts):
    """A rounded head concentric with an eye that lies above the root edge, sizes not assumed."""
    if not facts:
        return None
    arcs = facts["arcs"]
    for pair in facts["arcPairs"]:
        eye, head = arcs[pair["concave"]], arcs[pair["convex"]]
        if (eye["sweepDeg"] >= tol.LUG_EYE_SWEEP_DEG and head["sweepDeg"] >= tol.LUG_HEAD_SWEEP_DEG
                and eye["centerMm"][1] > eye["radiusMm"] and head["radiusMm"] > eye["radiusMm"]
                and pair["centerOffsetMm"] <= tol.radius_fit_mm(eye["radiusMm"])):
            return dict(host=facts["host"], hostFace=facts["hostFace"], feet=facts["feet"],
                        eyeRadiusMm=eye["radiusMm"], eyeSweepDeg=eye["sweepDeg"], eyeHeightMm=eye["centerMm"][1],
                        headRadiusMm=head["radiusMm"], headSweepDeg=head["sweepDeg"], eccentricityMm=pair["centerOffsetMm"],
                        reason="竖立于主材外表面，头部圆弧与吊孔同心，孔心高于贴合边")
    return None


def opening_reinforcement(facts):
    """The plate lies on its host and an inner arc rims a host opening, concentric and clear of it.

    Example: T2-5GL-6 / T2-5GL-26 T2-5B-377 half rings around web openings. Sizes are not assumed.
    """
    for fact in facts:
        radius = fact["opening"]["radiusMm"]
        if (fact["arc"]["sweepDeg"] >= tol.OPENING_RIM_SWEEP_DEG
                and fact["centerOffsetMm"] <= tol.radius_fit_mm(radius)
                and fact["arc"]["radiusMm"] >= radius - tol.radius_fit_mm(radius)):
            return dict(host=fact["host"], opening=fact["opening"], rimRadiusMm=fact["arc"]["radiusMm"],
                        rimSweepDeg=fact["arc"]["sweepDeg"], centerOffsetMm=fact["centerOffsetMm"],
                        reason="贴于主材板面，内缘圆弧与宿主开孔同心且不遮挡开孔")
    return None


def transverse_rib(facts):
    """A transverse plate resting by its edges on two body faces, whatever the body is built from:
    perpendicular faces (web and flange), or two faces facing each other (both flanges) when the
    plate stays within both faces. A plate held between the flanges but reaching out past them
    is an outside attachment.

    Example: T2-5GL-26 T2-5B-228 on a rolled profile, T2-5GL-6 T2-5B-313/314 between flanges.
    """
    if not facts or facts["axisNormalCos"] < tol.ALIGNED_COS_20:
        return None
    for pair in sorted(facts["pairs"], key=lambda p: abs(p["normalCos"])):
        faces = [facts["faces"][i] for i in pair["faces"]]
        held = all(f["beyondFaceMm"] is not None and f["beyondFaceMm"] <= tol.COPLANAR_MM for f in faces)
        if abs(pair["normalCos"]) <= tol.PERP_COS_20 or (held and pair["normalCos"] <= -tol.OPPOSED_COS_20):
            return dict(orientation="横向", hosts=sorted({f["host"] for f in faces}), supportFaces=faces,
                        faceNormalCos=pair["normalCos"],
                        reason="横向板以板边贴合主材两个互相垂直或相对的板面")
    return None


def wall_diaphragm_rib(facts, body, diaphragms):
    """A longitudinal plate resting by its edges on a body wall and on a diaphragm face at right
    angles: a short rib between the wall and the diaphragm, whatever its length.

    Example: T2-3GKZ-4 T2-3P-416 / T2-3P-421 between the box walls and diaphragm T2-3P-219.
    """
    if not facts or facts["axisNormalCos"] > tol.PERP_COS_12:
        return None
    for pair in facts["pairs"]:
        faces = [facts["faces"][i] for i in pair["faces"]]
        hosts = {f["host"] for f in faces}
        if (abs(pair["normalCos"]) <= tol.PERP_COS_20 and hosts & body.keys() and hosts & diaphragms.keys()):
            return dict(orientation="纵向", hosts=sorted(hosts), supportFaces=faces, faceNormalCos=pair["normalCos"],
                        reason="纵向板以板边分别贴合箱壁与横向内隔板，两面互相垂直")
    return None


def rib_cap(diaphragm_faces, stem_edges):
    """A plate whose edge rests on a diaphragm and whose broad face takes the end edge of a rib."""
    if not diaphragm_faces or not diaphragm_faces["faces"] or not stem_edges:
        return None
    return dict(orientation="纵向", memberRole="加劲肋盖板", stems=stem_edges, supportFaces=diaphragm_faces["faces"],
                reason="板边贴合横向内隔板，板面承接加劲肋端边")


def opening_frame(facts):
    """A plate standing along a straight side of a host opening: parallel, covering the whole
    side, outside the opening and closer to it than its own standing height.

    Example: T2-4GKL-1 T2-4B-130 / T2-4B-131 framing a rectangular web opening. Sizes are not assumed.
    """
    for fact in facts:
        if (fact["outside"] and fact["rootAlignment"] >= tol.PARALLEL_COS
                and fact["coveredMm"] >= fact["sideLengthMm"] - tol.SNAP_MM
                and fact["gapMm"] < fact["standingHeightMm"]):
            return dict(fact, reason="竖立于主材板面，沿宿主开孔直边全长布置且紧邻洞边")
    return None


def erection_plate(standing, overhang, isolated):
    """A plate standing on the main material's outer face along the member axis, past the body end.

    Example: T2-4GKL-1 T2-4B-401 (user confirmed 2026-12-10). Sizes are not assumed.
    """
    if (not isolated or not standing or standing.get("axisNormalCos", 1.) > tol.PERP_COS_12
            or overhang["overhangMm"] <= tol.COPLANAR_MM):
        return None
    return dict(host=standing["host"], hostFace=standing["hostFace"], feet=standing["feet"],
                axisNormalCos=standing["axisNormalCos"], overhangMm=overhang["overhangMm"], endSide=overhang["endSide"],
                notches=[a for a in standing["arcs"] if a["kind"] == "CONCAVE"],
                reason="竖立于主材外表面，板面顺构件轴线，越过主体端头伸出，不与本次导出的其他零件连接")


def lifting_lug(eye_facts):
    """Accept the first measured template contour unless its eye clearance is obstructed."""
    contours = eye_facts.get("contours", [])
    if not contours or contours[0]["clearanceObstructed"]:
        return None
    first = contours[0]
    return {key: first[key] for key in ("host", "feet", "hostFace", "eyeCenter", "template")}
