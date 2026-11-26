"""Isolated OCP evaluation of exported planar polygonal solids; no shape labels."""
import argparse
from collections import Counter
import hashlib
import importlib.metadata
import json
from pathlib import Path
import time

import numpy as np
from shapely.geometry import LineString, Polygon
from shapely.geometry.polygon import orient
from shapely.ops import polygonize_full, unary_union

from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
from OCP.BRepBuilderAPI import (BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon,
                               BRepBuilderAPI_MakeSolid, BRepBuilderAPI_MakeVertex, BRepBuilderAPI_Sewing)
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepGProp import BRepGProp
from OCP.BRepLib import BRepLib
from OCP.BRepTools import BRepTools
from OCP.GCPnts import GCPnts_AbscissaPoint
from OCP.GProp import GProp_GProps
from OCP.GeomAbs import GeomAbs_Line
from OCP.TopAbs import TopAbs_FACE, TopAbs_SHELL, TopAbs_EDGE, TopAbs_IN, TopAbs_ON
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Pnt, gp_Dir, gp_Pln

from zijinhua_tekla.classifiers.native_section_trial import prepare_part, read, basis, slice_part
from zijinhua_tekla.classifiers.local_plate_geometry import analyze_local_plate_geometry

NUM = 1e-5  # mm; strict trial construction budget, not model/assembly tolerance


def children(shape, kind):
    explorer = TopExp_Explorer(shape, kind)
    result = []
    while explorer.More():
        result.append(explorer.Current())
        explorer.Next()
    return result


def measure(shape, volume=False):
    properties = GProp_GProps()
    if volume:
        BRepGProp.VolumeProperties_s(shape, properties)
    else:
        BRepGProp.SurfaceProperties_s(shape, properties)
    return float(properties.Mass())


def make_wire(points):
    builder = BRepBuilderAPI_MakePolygon()
    for p in points:
        builder.Add(gp_Pnt(*map(float, p)))
    builder.Close()
    if not builder.IsDone():
        raise ValueError("WIRE_BUILD_FAILED")
    return builder.Wire()


def build_solid(part):
    if part["state"] != "PLANAR_SHELL_READY":
        raise ValueError("SOURCE_SHELL_NOT_READY: "+part.get("reason", ""))
    if part["maxPlaneResidualMm"] > NUM:
        raise ValueError("FACE_NOT_PLANAR_WITHIN_STRICT_TRIAL_BUDGET")
    origin = (part["points"].min(axis=0)+part["points"].max(axis=0))/2
    sewing = BRepBuilderAPI_Sewing(NUM)
    face_checks = []
    for face in part["faces"]:
        # Existing face-plane representation is used only within the recorded NUM budget.
        # No automatic healing, convex hull, face removal or tolerance escalation.
        if not isinstance(face["region"], Polygon):
            raise ValueError("MULTI_REGION_FACE_REQUIRES_SEPARATE_VALIDATION")
        region = orient(face["region"], sign=1.0)
        plane = gp_Pln(gp_Pnt(*map(float, face["origin"]-origin)), gp_Dir(*map(float, face["normal"])))
        def wire(ring):
            points = face["origin"]-origin+np.array(ring.coords)[:-1] @ face["uv"].T
            return make_wire(points)
        builder = BRepBuilderAPI_MakeFace(plane, wire(region.exterior), True)
        for hole in region.interiors:
            builder.Add(wire(hole))
        if not builder.IsDone() or not BRepCheck_Analyzer(builder.Face()).IsValid():
            raise ValueError("INVALID_FACE: "+face["id"])
        built = builder.Face()
        area = measure(built)
        if abs(area-region.area) > NUM*max(region.length, 1):
            raise ValueError("FACE_AREA_MISMATCH: "+face["id"])
        face_checks.append({"sourceFaceId": face["id"], "sourceAreaMm2": region.area,
                            "kernelAreaMm2": area, "ringCount": 1+len(region.interiors)})
        sewing.Add(built)
    sewing.Perform()
    shells = children(sewing.SewedShape(), TopAbs_SHELL)
    if sewing.NbFreeEdges() or sewing.NbMultipleEdges() or len(shells) != 1:
        raise ValueError(f"SEWING_NOT_SINGLE_CLOSED_SHELL: free={sewing.NbFreeEdges()}, multiple={sewing.NbMultipleEdges()}, shells={len(shells)}")
    shell = TopoDS.Shell(shells[0])
    if not BRepCheck_Analyzer(shell).IsValid():
        raise ValueError("INVALID_SEWED_SHELL")
    solid = BRepBuilderAPI_MakeSolid(shell).Solid()
    if not BRepLib.OrientClosedSolid_s(solid) or not BRepCheck_Analyzer(solid).IsValid():
        raise ValueError("INVALID_SOLID")
    if len(children(solid, TopAbs_FACE)) != len(face_checks):
        raise ValueError("FACE_COUNT_CHANGED")
    deviation = 0.
    for point in part["points"]-origin:
        vertex = BRepBuilderAPI_MakeVertex(gp_Pnt(*map(float, point))).Vertex()
        distance = BRepExtrema_DistShapeShape(vertex, shell)
        distance.Perform()
        if not distance.IsDone():
            raise ValueError("BOUNDARY_DISTANCE_UNAVAILABLE")
        deviation = max(deviation, distance.Value())
    if deviation > NUM:
        raise ValueError("SOURCE_VERTEX_BOUNDARY_DEVIATION")
    volume, area = measure(solid, True), measure(solid)
    if volume <= NUM**3:
        raise ValueError("NONPOSITIVE_VOLUME")
    return solid, origin, {"state": "VALID_PLANAR_SOLID", "faceChecks": face_checks,
                           "volumeMm3": volume, "areaMm2": area, "origin": origin.tolist(),
                           "maxSourceVertexBoundaryDeviationMm": deviation,
                           "sourcePlaneResidualMm": part["maxPlaneResidualMm"], "constructionToleranceMm": NUM,
                           "freeEdges": sewing.NbFreeEdges(), "multipleEdges": sewing.NbMultipleEdges()}


def kernel_section(solid, direction, station):
    direction = np.asarray(direction, float)
    uv = basis(direction)
    plane = gp_Pln(gp_Pnt(*map(float, direction*station)), gp_Dir(*map(float, direction)))
    operation = BRepAlgoAPI_Section(solid, plane)
    if not operation.IsDone():
        raise ValueError("KERNEL_SECTION_FAILED")
    edges, lengths = [], []
    for shape in children(operation.Shape(), TopAbs_EDGE):
        curve = BRepAdaptor_Curve(TopoDS.Edge(shape))
        if curve.GetType() != GeomAbs_Line:
            raise ValueError("CURVED_SECTION_OUT_OF_SCOPE")
        points = [curve.Value(t) for t in (curve.FirstParameter(), curve.LastParameter())]
        xyz = np.array([[p.X(), p.Y(), p.Z()] for p in points])
        projected = np.round((xyz @ uv)/NUM)*NUM
        edges.append(LineString(projected))
        lengths.append(GCPnts_AbscissaPoint.Length_s(curve))
    if not edges:
        return Polygon(), {"edgeCount": 0, "lengthMm": 0}
    cells, cuts, dangles, invalid = polygonize_full(unary_union(edges))
    if cuts.length+dangles.length+invalid.length > 4*NUM:
        raise ValueError("OPEN_KERNEL_SECTION")
    material = []
    for cell in cells.geoms:
        point = cell.representative_point()
        xyz = np.array([point.x, point.y]) @ uv.T+direction*station
        classifier = BRepClass3d_SolidClassifier(solid, gp_Pnt(*map(float, xyz)), NUM)
        if classifier.State() in (TopAbs_IN, TopAbs_ON):
            material.append(cell)
    return unary_union(material), {"edgeCount": len(edges), "lengthMm": sum(lengths)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", required=True)
    parser.add_argument("--part-ids", nargs="+", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    root, output = Path(args.batch), Path(args.output)
    if output.exists():
        raise FileExistsError(output)
    manifest_bytes = (root/"manifest.json").read_bytes()
    manifest = json.loads(manifest_bytes)
    if manifest["units"] != "mm" or manifest["coordinateSpace"] != "GLOBAL":
        raise ValueError("UNSUPPORTED_SOURCE_UNITS_OR_FRAME")
    declared = {x["path"]: x["sha256"] for x in manifest["files"]}
    results = []
    for pid in args.part_ids:
        start = time.perf_counter()
        relative = f"parts/{pid}.json"
        payload = (root/relative).read_bytes()
        digest = hashlib.sha256(payload).hexdigest()
        if digest != declared.get(relative):
            raise ValueError("SOURCE_DIGEST_MISMATCH")
        raw = json.loads(payload)
        if str(raw["partId"]) != pid or raw["scopeRole"] != "TARGET":
            raise ValueError("SOURCE_INSTANCE_MISMATCH")
        evidence = read(raw["evidence"])
        part = prepare_part(pid, raw["evidence"])
        source_edges = read(read(evidence["finalSolid"])["edges"])
        edge_types = dict(Counter(e.get("apiType", "UNKNOWN") for e in source_edges))
        row = {"partId": pid, "position": part.get("position"), "sourceSha256": digest,
               "sourceEdgeTypes": edge_types, "geometryScope": "EXPORTED_PLANAR_STRAIGHT_REPRESENTATION",
               "surfaceTypeEvidence": "R1_NATIVE_SURFACE_CLASS_NOT_PROVEN", "kernelState": "UNRESOLVED"}
        results.append(row)
        try:
            if any(kind != "EDGE_TYPE_NORMAL" for kind in edge_types):
                row.update(kernelState="DEFERRED_CURVE_SURFACE_EVIDENCE", reason="NON_NORMAL_SOURCE_EDGE_TYPE")
                continue
            old = analyze_local_plate_geometry(part)
            row.update(previousShapeState=old["shapeState"], previousShapeType=old["shapeType"])
            solid, origin, report = build_solid(part)
            row.update(kernelState=report.pop("state"), reconstruction=report)
            # Fixed model-axis stations are operation checks, not inferred member axes.
            sections = []
            for axis in np.eye(3):
                levels = (part["points"]-origin) @ axis
                for fraction in (.23, .51, .79):
                    station = float(levels.min()+fraction*np.ptp(levels))
                    section, details = kernel_section(solid, axis, station)
                    legacy = slice_part(part, origin, axis, station)
                    check = {"direction": axis.tolist(), "stationMm": station, "kernelAreaMm2": section.area,
                             "legacyState": legacy["state"], **details}
                    if legacy["state"] == "SECTION_READY" and not section.is_empty:
                        other = legacy["geometry"]
                        delta = section.symmetric_difference(other).area
                        boundary = section.boundary.hausdorff_distance(other.boundary)
                        check.update(areaDifferenceMm2=delta, boundaryDeviationMm=boundary,
                                     comparison="PASS" if boundary <= .1 and delta <= .1*max(section.length, other.length) else "FAIL")
                    elif legacy["state"] == "NO_INTERSECTION" and section.is_empty:
                        check["comparison"] = "PASS_EMPTY"
                    else:
                        check["comparison"] = "REVIEW"
                    sections.append(check)
            row["sections"] = sections
            row["sectionComparison"] = dict(Counter(s["comparison"] for s in sections))
            output.parent.mkdir(parents=True, exist_ok=True)
            brep = output.parent/f"{output.stem}-{pid}.brep"
            if brep.exists():
                raise FileExistsError(brep)
            if not BRepTools.Write_s(solid, str(brep)):
                raise ValueError("BREP_WRITE_FAILED")
            row["localCoordinateBrep"] = str(brep)
            row["brepSha256"] = hashlib.sha256(brep.read_bytes()).hexdigest()
        except (ValueError, RuntimeError) as error:
            row["reason"] = str(error)
            row["trialState"] = "FAILED_OR_INCOMPLETE"
        finally:
            row["elapsedSeconds"] = time.perf_counter()-start
            print(json.dumps({k: row[k] for k in ("partId", "position", "kernelState", "sectionComparison", "reason") if k in row}, ensure_ascii=False), flush=True)
    sources = [Path(__file__), Path("src/zijinhua_tekla/classifiers/native_section_trial.py"),
               Path("src/zijinhua_tekla/classifiers/local_plate_geometry.py")]
    report = {"schema": "planarCadKernelTrial.v1", "batchId": manifest["batchId"],
              "manifestSha256": hashlib.sha256(manifest_bytes).hexdigest(),
              "packageVersion": importlib.metadata.version("cadquery-ocp-novtk"),
              "implementationSha256": {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in sources},
              "results": results, "recognitionAcceptance": "NOT_EVALUATED_KERNEL_OPERATIONS_ONLY"}
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
