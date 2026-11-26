"""Analytic curve support and source-anchored circular-cut reconstruction trial."""
import copy
import hashlib
import json
from pathlib import Path

import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Section
from OCP.BRepBuilderAPI import (BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeWire,
                               BRepBuilderAPI_MakeFace, BRepBuilderAPI_Transform, BRepBuilderAPI_MakeVertex)
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepLProp import BRepLProp_SLProps
from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
from OCP.BRepOffsetAPI import BRepOffsetAPI_MakePipe, BRepOffsetAPI_MakeOffset
from OCP.ChFi2d import ChFi2d_AnaFilletAlgo
from OCP.BRepTools import BRepTools
from OCP.GC import GC_MakeCircle
from OCP.GCPnts import GCPnts_AbscissaPoint
from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Ellipse, GeomAbs_Arc
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SHELL, TopAbs_WIRE
from OCP.TopoDS import TopoDS, TopoDS_Edge
from OCP.gp import gp_Pnt, gp_Dir, gp_Pln, gp_Ax2, gp_Vec, gp_Trsf, gp_Circ

from tools.planar_cad_trial import children, measure, build_solid, NUM
from zijinhua_tekla.classifiers.native_section_trial import prepare_part, read


def analytic_section(shape, origin, normal):
    section = BRepAlgoAPI_Section(shape, gp_Pln(gp_Pnt(*origin), gp_Dir(*normal)))
    if not section.IsDone():
        raise ValueError("ANALYTIC_SECTION_FAILED")
    rows = []
    for edge in children(section.Shape(), TopAbs_EDGE):
        curve = BRepAdaptor_Curve(TopoDS.Edge(edge))
        row = {"curveType": str(curve.GetType()), "firstParameter": curve.FirstParameter(),
               "lastParameter": curve.LastParameter(), "lengthMm": GCPnts_AbscissaPoint.Length_s(curve)}
        if curve.GetType() == GeomAbs_Circle:
            circle = curve.Circle()
            row.update(radiusMm=circle.Radius(), center=[circle.Location().X(), circle.Location().Y(), circle.Location().Z()])
        if curve.GetType() == GeomAbs_Ellipse:
            ellipse = curve.Ellipse()
            row.update(majorRadiusMm=ellipse.MajorRadius(), minorRadiusMm=ellipse.MinorRadius())
        rows.append(row)
    return rows


def unwrap(value):
    while isinstance(value, dict) and "status" in value:
        value = read(value)
    return value


def source_circle(geometry):
    contour = unwrap(geometry["modelingContour"])
    if not isinstance(contour, list) or len(contour) != 4 or not all(
            read(p["chamfer"]["Type"])["name"] == "CHAMFER_ARC_POINT" for p in contour):
        raise ValueError("NO_FOUR_NATIVE_ARC_POINTS")
    points = np.array([p["point"] for p in contour], float)
    shift = points.mean(axis=0)
    maker = GC_MakeCircle(*[gp_Pnt(*map(float, p-shift)) for p in points[:3]])
    if not maker.IsDone():
        raise ValueError("NATIVE_ARC_POINTS_DO_NOT_DEFINE_CIRCLE")
    circle = maker.Value()
    loc, direction = circle.Location(), circle.Axis().Direction()
    center = shift+np.array([loc.X(), loc.Y(), loc.Z()])
    normal = np.array([direction.X(), direction.Y(), direction.Z()])
    delta = points-center
    levels = delta @ normal
    radius = circle.Radius()
    residual = max(float(np.max(np.abs(levels))), float(np.max(np.abs(np.linalg.norm(delta-levels[:, None]*normal, axis=1)-radius))))
    if residual > .1:
        raise ValueError(f"NATIVE_ARC_POINTS_EXCEED_CIRCLE_BUDGET: residualMm={residual:.12g}")
    solid = read(geometry["rawSolid"])
    vertices = np.array([p for f in read(solid["faces"]) for loop in read(f["loops"]) for p in read(loop["vertices"])])
    height = (vertices-center) @ normal
    radial = np.linalg.norm(vertices-center-height[:, None]*normal, axis=1)
    boundary_residual = float(np.max(np.abs(radial-radius)))
    if boundary_residual > .1:
        raise ValueError("OPERATIVE_VERTICES_DO_NOT_SUPPORT_CIRCULAR_CYLINDER")
    return center, normal, radius, float(height.min()), float(height.max()), {
        "source": "NATIVE_ARC_POINT_CONTOUR_WITH_OPERATIVE_VERTEX_CHECK", "radiusMm": radius,
        "contourResidualMm": residual, "operativeVertexResidualMm": boundary_residual,
        "circleEvidence": "NUMERICALLY_CIRCULAR_SOURCE_POINTS" if max(residual, boundary_residual) <= NUM else "TOLERANCED_CIRCULAR_CANDIDATE",
        "pointResidualBudgetMm": .1,
        "sourceModelingIntentOnly": True}


def moved(shape, offset):
    transform = gp_Trsf()
    transform.SetTranslation(gp_Vec(*map(float, offset)))
    return BRepBuilderAPI_Transform(shape, transform, True).Shape()


def prepare_raw(pid, evidence, raw_solid):
    candidate = copy.deepcopy(evidence)
    candidate["value"]["finalSolid"] = copy.deepcopy(raw_solid)
    return prepare_part(pid, candidate)


def boundary_vertex_distance(shape, points):
    shells = children(shape, TopAbs_SHELL)
    if len(shells) != 1:
        raise ValueError("RECONSTRUCTION_NOT_ONE_SHELL")
    distances = []
    for p in points:
        vertex = BRepBuilderAPI_MakeVertex(gp_Pnt(*map(float, p))).Vertex()
        distance = BRepExtrema_DistShapeShape(vertex, shells[0])
        if not distance.IsDone():
            raise ValueError("FINAL_VERTEX_CHECK_FAILED")
        distances.append(distance.Value())
    return max(distances)


def compare_faceted_boundary(shape, record, origin):
    part = prepare_part(str(record["partId"]), record["evidence"])
    shells = children(shape, TopAbs_SHELL)
    if len(shells) != 1:
        raise ValueError("RECONSTRUCTION_NOT_ONE_SHELL")
    checks = []
    for face in part["faces"]:
        samples = []
        for loop in face["loops"]:
            samples.extend((loop+np.roll(loop, -1, axis=0))/2)
        point = face["region"].representative_point()
        samples.append(face["origin"]+np.array([point.x, point.y]) @ face["uv"].T)
        observations = []
        for sample in samples:
            vertex = BRepBuilderAPI_MakeVertex(gp_Pnt(*map(float, sample-origin))).Vertex()
            distance = BRepExtrema_DistShapeShape(vertex, shells[0])
            if not distance.IsDone() or distance.NbSolution() == 0:
                raise ValueError("FACET_SAMPLE_BOUNDARY_CHECK_FAILED")
            support_type = str(distance.SupportTypeShape2(1)).rsplit(".", 1)[-1]
            observation = {"distanceMm": distance.Value(), "supportType": support_type}
            if support_type.endswith("IsInFace"):
                support = TopoDS.Face(distance.SupportOnShape2(1))
                surface = BRepAdaptor_Surface(support)
                observation["candidateSurfaceType"] = str(surface.GetType())
                u, v = distance.ParOnFaceS2(1)
                properties = BRepLProp_SLProps(surface, u, v, 1, 1e-8)
                if properties.IsNormalDefined():
                    normal = properties.Normal()
                    candidate_normal = np.array([normal.X(), normal.Y(), normal.Z()])
                    cosine = min(1., abs(float(face["normal"] @ candidate_normal)))
                    observation["unorientedNormalDifferenceDeg"] = float(np.rad2deg(np.arccos(cosine)))
            observations.append(observation)
        max_observation = max(observations, key=lambda item: item["distanceMm"])
        support_counts = {}
        surface_counts = {}
        for observation in observations:
            support_type = observation["supportType"]
            support_counts[support_type] = support_counts.get(support_type, 0) + 1
            surface = observation.get("candidateSurfaceType")
            if surface:
                surface_counts[surface] = surface_counts.get(surface, 0) + 1
        normal_differences = [item["unorientedNormalDifferenceDeg"] for item in observations
                              if "unorientedNormalDifferenceDeg" in item]
        checks.append({"sourceFaceId": face["id"], "sampleCount": len(samples),
                       "maxSampleDistanceMm": max_observation["distanceMm"],
                       "maxDistanceSampleGlobal": (samples[observations.index(max_observation)]).tolist(),
                       "nearestSupportCounts": support_counts, "nearestCandidateSurfaceCounts": surface_counts,
                       "maxUnorientedNormalDifferenceDegAtFaceSupports": max(normal_differences, default=None)})
    maximum = max(c["maxSampleDistanceMm"] for c in checks)
    return {"maxSampleDistanceMm": maximum, "faceChecks": checks,
            "state": "FACET_ANALYTIC_DISCREPANCY_EXCEEDS_0_1_MM" if maximum > .1 else "SAMPLED_BOUNDARY_WITHIN_BUDGET",
            "sampleDomain": "Every exported face loop edge midpoint and one interior representative point",
            "meaning": "Nearest support belongs to the candidate's finite trimmed boundary; this sparse bidirectional-free sampling cannot prove one-to-one face domains or continuous error"}


def reconstruct_rounded_rod_candidate(record, native_centerline=None):
    value = read(record["evidence"])
    if read(value["operations"]):
        raise ValueError("ROD_WITH_OPERATIONS_NOT_SUPPORTED_BY_THIS_TRIAL")
    contour = unwrap(value["modelingContour"])
    if not isinstance(contour, list) or len(contour) < 3:
        raise ValueError("NO_ROUNDED_PATH")
    if any(read(p["chamfer"]["Type"])["name"] != "CHAMFER_ROUNDING" for p in contour[1:-1]):
        raise ValueError("PATH_HAS_NON_ROUNDING_INTERNAL_VERTEX")
    part = prepare_part(str(record["partId"]), record["evidence"])
    if part["state"] != "PLANAR_SHELL_READY":
        raise ValueError("FINAL_REFERENCE_UNAVAILABLE")
    path = np.array([p["point"] for p in contour], float)
    tangent = path[1]-path[0]
    tangent /= np.linalg.norm(tangent)
    cap_candidates = [f for f in part["faces"] if abs(f["normal"] @ tangent) > np.cos(np.deg2rad(.01))
                      and len(f["loops"]) == 1 and len(f["loops"][0]) >= 6]
    if not cap_candidates:
        raise ValueError("NO_CIRCULAR_END_FACE_CANDIDATE")
    cap = min(cap_candidates, key=lambda f: np.linalg.norm(f["loops"][0].mean(axis=0)-path[0]))
    vertices = cap["loops"][0]
    origin = vertices.mean(axis=0)
    circle = GC_MakeCircle(*[gp_Pnt(*map(float, p-origin)) for p in vertices[:3]]).Value()
    c = circle.Location()
    offset = np.array([c.X(), c.Y(), c.Z()])
    radius = circle.Radius()
    cap_residual = float(np.max(np.abs(np.linalg.norm(vertices-origin-offset, axis=1)-radius)))
    if cap_residual > NUM:
        raise ValueError("END_FACE_NOT_NUMERICALLY_CIRCULAR")
    reference_to_center = origin+offset-path[0]
    path = path-origin
    _, _, vh = np.linalg.svd(path-path.mean(axis=0))
    normal = vh[-1]
    levels = (path-path[0]) @ normal
    residual = float(np.max(np.abs(levels)))
    if residual > NUM:
        raise ValueError("ROUNDED_PATH_NOT_PLANAR_WITHIN_NUMERIC_BUDGET")
    path -= levels[:, None]*normal
    plane = gp_Pln(gp_Pnt(*map(float, path[0])), gp_Dir(*map(float, normal)))
    edges = [BRepBuilderAPI_MakeEdge(gp_Pnt(*map(float, a)), gp_Pnt(*map(float, b))).Edge() for a, b in zip(path, path[1:])]
    arcs, arc_radii = [], []
    for i, point in enumerate(contour[1:-1]):
        fillet_radius = float(read(point["chamfer"]["X"]))
        fillet = ChFi2d_AnaFilletAlgo(edges[i], edges[i+1], plane)
        if fillet_radius <= 0 or not fillet.Perform(fillet_radius):
            raise ValueError("KERNEL_PATH_FILLET_FAILED")
        first, second = TopoDS_Edge(), TopoDS_Edge()
        arc = fillet.Result(first, second)
        edges[i], edges[i+1] = first, second
        arcs.append(arc)
        arc_radii.append(BRepAdaptor_Curve(arc).Circle().Radius())
    wire = BRepBuilderAPI_MakeWire()
    for i, edge in enumerate(edges):
        wire.Add(edge)
        if i < len(arcs):
            wire.Add(arcs[i])
    if not wire.IsDone():
        raise ValueError("ROUNDED_PATH_WIRE_FAILED")
    spine = wire.Wire()
    # A profile offset is a parallel curve, not a constant translation at bends.
    offset_distance = float(np.linalg.norm(reference_to_center))
    if offset_distance > NUM:
        candidates = []
        target = BRepBuilderAPI_MakeVertex(gp_Pnt(*map(float, offset))).Vertex()
        for sign in (1, -1):
            operation = BRepOffsetAPI_MakeOffset(spine, GeomAbs_Arc, True)
            operation.Perform(sign*offset_distance)
            if operation.IsDone():
                wires = children(operation.Shape(), TopAbs_WIRE)
                for candidate in wires:
                    distance = BRepExtrema_DistShapeShape(target, candidate)
                    if distance.IsDone():
                        candidates.append((distance.Value(), TopoDS.Wire(candidate)))
        candidates.sort(key=lambda item: item[0])
        if not candidates or candidates[0][0] > .1:
            raise ValueError("OFFSET_PATH_DOES_NOT_MATCH_FINAL_END_CENTER")
        if len(candidates) > 1 and candidates[1][0] <= .1:
            raise ValueError("AMBIGUOUS_OFFSET_PATH")
        spine = candidates[0][1]
    profile_circle = gp_Circ(gp_Ax2(gp_Pnt(*map(float, offset)), gp_Dir(*map(float, tangent))), radius)
    profile_wire = BRepBuilderAPI_MakeWire(BRepBuilderAPI_MakeEdge(profile_circle).Edge()).Wire()
    face = BRepBuilderAPI_MakeFace(profile_wire, True).Face()
    pipe = BRepOffsetAPI_MakePipe(spine, face)
    if not pipe.IsDone() or not BRepCheck_Analyzer(pipe.Shape()).IsValid():
        raise ValueError("INVALID_ROUNDED_ROD_SWEEP")
    shape = pipe.Shape()
    deviation = boundary_vertex_distance(shape, part["points"]-origin)
    centerline_deviation = None
    if native_centerline is not None:
        distances = []
        for point in np.asarray(native_centerline)-origin:
            vertex = BRepBuilderAPI_MakeVertex(gp_Pnt(*map(float, point))).Vertex()
            distance = BRepExtrema_DistShapeShape(vertex, spine)
            if not distance.IsDone():
                raise ValueError("CENTERLINE_DISTANCE_UNAVAILABLE")
            distances.append(distance.Value())
        centerline_deviation = max(distances) if distances else None
    return shape, {"state": "SOURCE_ANCHORED_ROUNDED_ROD_CANDIDATE", "origin": origin.tolist(),
                   "radiusMm": radius, "referencePathFilletRadiiMm": arc_radii,
                   "profileOffsetMm": offset_distance,
                   "centerlineArcRadiiMm": [BRepAdaptor_Curve(TopoDS.Edge(e)).Circle().Radius() for e in children(spine, TopAbs_EDGE)
                                             if BRepAdaptor_Curve(TopoDS.Edge(e)).GetType() == GeomAbs_Circle],
                   "capVertexRadiusResidualMm": cap_residual,
                   "pathPlaneResidualMm": residual, "volumeMm3": measure(shape, True),
                   "nativeCenterlineMaxDistanceMm": centerline_deviation,
                   "surfaces": [str(BRepAdaptor_Surface(TopoDS.Face(f)).GetType()) for f in children(shape, TopAbs_FACE)],
                   "maxFinalVertexBoundaryDistanceMm": deviation, "finalVertexCheck": "PASS" if deviation <= .1 else "FAIL",
                   "acceptance": "PENDING_FINAL_SURFACE_DOMAIN_AND_MODEL_PRECISION_PROOF"}


def reconstruct_cut_candidate(record):
    evidence = record["evidence"]
    value = read(evidence)
    base = prepare_raw(str(record["partId"]), evidence, value["rawSolid"])
    shape, origin, base_report = build_solid(base)
    operations = []
    for operation in read(value["operations"]):
        if read(operation["type"])["name"] != "BOOLEAN_CUT":
            raise ValueError("NON_CUT_OPERATION_REQUIRES_SEPARATE_VALIDATION")
        geometry = read(operation["operativeGeometry"])
        contour = unwrap(geometry["modelingContour"])
        arc = isinstance(contour, list) and any(read(p["chamfer"]["Type"])["name"] == "CHAMFER_ARC_POINT" for p in contour)
        if arc:
            center, normal, radius, low, high, proof = source_circle(geometry)
            cutter = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(*map(float, center-origin+low*normal)),
                                                     gp_Dir(*map(float, normal))), radius, high-low).Shape()
            proof["axisDirection"] = normal.tolist()
            proof["centerGlobal"] = center.tolist()
        else:
            part = prepare_raw(str(operation["id"]), evidence, geometry["rawSolid"])
            cutter, cutter_origin, proof = build_solid(part)
            cutter = moved(cutter, cutter_origin-origin)
        cut = BRepAlgoAPI_Cut(shape, cutter)
        if not cut.IsDone() or not BRepCheck_Analyzer(cut.Shape()).IsValid():
            raise ValueError("INVALID_BOOLEAN_RESULT")
        shape = cut.Shape()
        operations.append({"operationId": operation["id"], "circular": arc, "proof": proof})
    final_part = prepare_part(str(record["partId"]), evidence)
    if final_part["state"] != "PLANAR_SHELL_READY":
        raise ValueError("FINAL_REFERENCE_UNAVAILABLE")
    shells = children(shape, TopAbs_SHELL)
    if len(shells) != 1:
        raise ValueError("RECONSTRUCTION_NOT_ONE_SHELL")
    max_distance = 0.
    for p in final_part["points"]-origin:
        vertex = BRepBuilderAPI_MakeVertex(gp_Pnt(*map(float, p))).Vertex()
        distance = BRepExtrema_DistShapeShape(vertex, shells[0])
        if not distance.IsDone():
            raise ValueError("FINAL_VERTEX_CHECK_FAILED")
        max_distance = max(max_distance, distance.Value())
    surfaces = [str(BRepAdaptor_Surface(TopoDS.Face(f)).GetType()) for f in children(shape, TopAbs_FACE)]
    sections = []
    for operation in operations:
        if operation["circular"]:
            proof = operation["proof"]
            center = (final_part["points"].mean(axis=0)-origin).tolist()
            sections.append({"normal": proof["axisDirection"], "edges": analytic_section(shape, center, proof["axisDirection"])})
    return shape, {"state": "SOURCE_ANCHORED_CURVED_CANDIDATE", "origin": origin.tolist(),
                   "volumeMm3": measure(shape, True), "areaMm2": measure(shape),
                   "surfaces": surfaces, "operations": operations, "sections": sections,
                   "maxFinalVertexBoundaryDistanceMm": max_distance,
                   "finalVertexCheck": "PASS" if max_distance <= .1 else "FAIL",
                   "acceptance": "PENDING_FINAL_SURFACE_DOMAIN_AND_MODEL_PRECISION_PROOF",
                   "baseProof": base_report}


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", required=True)
    parser.add_argument("--part-ids", nargs="+", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--supplement")
    args = parser.parse_args()
    root, out = Path(args.batch), Path(args.output)
    if out.exists():
        raise FileExistsError(out)
    manifest = json.loads((root/"manifest.json").read_bytes())
    declared = {x["path"]: x["sha256"] for x in manifest["files"]}
    supplemental = {}
    supplemental_sha = None
    if args.supplement:
        payload = Path(args.supplement).read_bytes()
        supplemental_sha = hashlib.sha256(payload).hexdigest()
        supplemental = {str(p["partId"]): p for p in json.loads(payload)["parts"]}
    rows = []
    for pid in args.part_ids:
        payload = (root/f"parts/{pid}.json").read_bytes()
        digest = hashlib.sha256(payload).hexdigest()
        assert digest == declared[f"parts/{pid}.json"]
        record = json.loads(payload)
        assert str(record["partId"]) == pid and record["scopeRole"] == "TARGET"
        row = {"partId": pid, "sourceSha256": digest}
        try:
            if read(read(record["evidence"])["operations"]):
                shape, result = reconstruct_cut_candidate(record)
            else:
                native_centerline = None
                if pid in supplemental:
                    captured = supplemental[pid]
                    value = read(record["evidence"])
                    if captured["guid"].lower() != read(value["guid"]).lower() or captured["guidAfter"] != captured["guid"]:
                        raise ValueError("SUPPLEMENT_GUID_MISMATCH")
                    old_faces = read(read(value["finalSolid"])["faces"])
                    new_faces = captured["normal"]["faces"]
                    if len(old_faces) != len(new_faces):
                        raise ValueError("SUPPLEMENT_FINAL_FACE_COUNT_CHANGED")
                    for before, after in zip(old_faces, new_faces):
                        if len(read(before["loops"])) != len(after["loops"]):
                            raise ValueError("SUPPLEMENT_LOOP_COUNT_CHANGED")
                        for loop, vertices in zip(read(before["loops"]), after["loops"]):
                            a, b = np.array(read(loop["vertices"])), np.array(vertices)
                            if a.shape != b.shape or np.max(np.linalg.norm(a-b, axis=1)) > NUM:
                                raise ValueError("SUPPLEMENT_FINAL_GEOMETRY_CHANGED")
                    native_centerline = captured["centerLineWithoutCuts"]
                shape, result = reconstruct_rounded_rod_candidate(record, native_centerline)
            row.update(result)
            row["facetedBoundaryComparison"] = compare_faceted_boundary(shape, record, np.array(row["origin"]))
            out.parent.mkdir(parents=True, exist_ok=True)
            brep = out.parent/f"{out.stem}-{pid}.brep"
            if brep.exists():
                raise FileExistsError(brep)
            if not BRepTools.Write_s(shape, str(brep)):
                raise ValueError("BREP_WRITE_FAILED")
            row["brep"] = str(brep)
            row["brepSha256"] = hashlib.sha256(brep.read_bytes()).hexdigest()
        except (ValueError, RuntimeError) as error:
            row.update(state="UNRESOLVED", reason=str(error))
        rows.append(row)
        print(json.dumps({k: v for k, v in row.items() if k in ["partId", "state", "reason", "finalVertexCheck", "maxFinalVertexBoundaryDistanceMm", "surfaces"]}), flush=True)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"schema": "curvedCadTrial.v1", "batchId": manifest["batchId"],
                              "supplementSha256": supplemental_sha,
                              "implementationSha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                              "results": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
