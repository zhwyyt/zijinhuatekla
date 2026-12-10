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


def lifting_lug(eye_facts):
    """Accept the first measured template contour unless its eye clearance is obstructed."""
    contours = eye_facts.get("contours", [])
    if not contours or contours[0]["clearanceObstructed"]:
        return None
    first = contours[0]
    return {key: first[key] for key in ("host", "feet", "hostFace", "eyeCenter", "template")}
