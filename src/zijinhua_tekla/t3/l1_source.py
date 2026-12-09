"""L1: read one frozen R1 batch - native source summaries and verified per-instance records."""
import argparse
from collections import Counter
import hashlib
from hashlib import sha256
import json
from pathlib import Path
import re

import numpy as np

from ..frozen_io import digest, read
from ..geometry_facts import final_arc_features
from ..geometry_facts.hole_sites import bolt_frames
from ..geometry_facts.instance_geometry_facts import face_points
from ..geometry_facts.material_boundary import material_support


def value(field):
    while isinstance(field, dict) and "status" in field:
        if field["status"] != "READ":
            return None
        field = field.get("value")
    return field


def solid_face_count(solid_field):
    solid = value(solid_field)
    faces = value(solid.get("faces")) if isinstance(solid, dict) else None
    return len(faces) if isinstance(faces, list) else None


def bolt_group_fact(group_field):
    group = value(group_field) or {}
    properties = value(group.get("properties")) or {}
    hole_type = value(properties.get("HoleType"))
    targets = value(group.get("targets")) or {}
    return {
        "id": value(group.get("id")),
        "runtimeType": value(group.get("runtimeType")),
        "positions": value(group.get("positions")),
        "holeEvidence": "BOLT_GROUP_HOLE_EVIDENCE",
        "holeType": hole_type.get("name") if isinstance(hole_type, dict) else None,
        "boltSizeMm": value(properties.get("BoltSize")),
        "toleranceMm": value(properties.get("Tolerance")),
        "slottedHoleXmm": value(properties.get("SlottedHoleX")),
        "slottedHoleYmm": value(properties.get("SlottedHoleY")),
        "boltObject": value(properties.get("Bolt")),
        "targets": {
            role: value(target).get("id") if isinstance(value(target), dict) else
            [item.get("id") for item in value(target) or [] if isinstance(item, dict)]
            for role, target in targets.items()
        },
    }


def summarize_part(record, source_hash):
    evidence = value(record.get("evidence")) or {}
    runtime_type = value(evidence.get("runtimeType"))
    runtime_type = runtime_type.rsplit(".", 1)[-1] if isinstance(runtime_type, str) else None
    profile = value(evidence.get("profile"))
    contour = value(evidence.get("modelingContour"))
    operations = value(evidence.get("operations"))
    coordinate_system = value(evidence.get("coordinateSystem"))

    row = {
        "partId": str(record.get("partId")),
        "partPosition": value((value(evidence.get("reports")) or {}).get("PART_POS")),
        "guid": value(evidence.get("guid")),
        "runtimeType": runtime_type,
        "profile": profile,
        "material": value(evidence.get("material")),
        "sourceSha256": source_hash,
        "rawFaceCount": solid_face_count(evidence.get("rawSolid")),
        "finalFaceCount": solid_face_count(evidence.get("finalSolid")),
        "operations": [],
        "boltGroupFacts": [],
        "nativeRepresentation": {"state": "UNRESOLVED"},
    }

    if runtime_type == "ContourPlate":
        groups = value(evidence.get("boltGroups"))
        row["boltGroupFacts"] = [bolt_group_fact(group) for group in groups] if isinstance(groups, list) else []

    for operation in operations if isinstance(operations, list) else []:
        operation = value(operation) or {}
        operation_type = value(operation.get("type"))
        row["operations"].append({
            "id": value(operation.get("id")),
            "runtimeType": value(operation.get("runtimeType")),
            "operationType": operation_type.get("name") if isinstance(operation_type, dict) else None,
        })

    row["finalArcEvidence"] = final_arc_features.explain_final_arcs(
        value(evidence.get("finalSolid")) or {},
        [op["id"] for op in row["operations"] if op["operationType"] == "BOOLEAN_CUT" and op["id"] is not None],
    )
    if not isinstance(operations, list):
        row["finalArcEvidence"]["state"] = "OPERATION_DATA_UNAVAILABLE"

    if not isinstance(profile, str) or row["finalFaceCount"] is None:
        row["nativeRepresentation"]["reason"] = "PROFILE_OR_FINAL_SOLID_UNAVAILABLE"
        return row

    if runtime_type == "Beam":
        if not isinstance(coordinate_system, dict):
            row["nativeRepresentation"]["reason"] = "BEAM_COORDINATE_SYSTEM_UNAVAILABLE"
            return row
        origin = np.asarray(coordinate_system.get("origin"), dtype=float)
        axis_x = np.asarray(coordinate_system.get("axisX"), dtype=float)
        length = float(np.linalg.norm(axis_x))
        raw_solid = value(evidence.get("rawSolid")) or {}
        points = []
        for face in value(raw_solid.get("faces")) or []:
            for loop in value(value(face).get("loops")) or []:
                points.extend(value(value(loop).get("vertices")) or [])
        if origin.shape != (3,) or axis_x.shape != (3,) or length == 0 or not points:
            row["nativeRepresentation"]["reason"] = "BEAM_PATH_OR_RAW_GEOMETRY_UNAVAILABLE"
            return row
        projection = (np.asarray(points, dtype=float) - origin) @ (axis_x / length)
        range_error = max(abs(float(projection.min())), abs(float(projection.max()) - length))
        row["nativeRepresentation"] = {
            "state": "SOURCE_FORM_READY" if range_error <= 0.1 else "SOURCE_FORM_NEEDS_REVIEW",
            "kind": "STRAIGHT_BEAM_PATH_AND_PROFILE",
            "pathStart": origin.tolist(),
            "pathEnd": (origin + axis_x).tolist(),
            "pathLengthMm": length,
            "rawSolidAxisRangeErrorMm": range_error,
            "profile": profile,
        }
    elif runtime_type in ("ContourPlate", "PolyBeam"):
        if not isinstance(contour, list):
            row["nativeRepresentation"]["reason"] = "MODELING_CONTOUR_UNAVAILABLE"
            return row
        points = []
        chamfers = Counter()
        contour_features = []
        for item in contour:
            item = value(item) or {}
            point = value(item.get("point"))
            if isinstance(point, list) and len(point) == 3:
                points.append(point)
            chamfer = value(item.get("chamfer")) or {}
            chamfer_type = value(chamfer.get("Type"))
            chamfer_name = chamfer_type.get("name", "UNKNOWN") if isinstance(chamfer_type, dict) else "UNKNOWN"
            chamfers[chamfer_name] += 1
            contour_features.append({
                "point": point,
                "chamferType": chamfer_name,
                "x": value(chamfer.get("X")),
                "y": value(chamfer.get("Y")),
                "dz1": value(chamfer.get("DZ1")),
                "dz2": value(chamfer.get("DZ2")),
            })
        kind = "CONTOUR_PLATE_OUTLINE_AND_PROFILE" if runtime_type == "ContourPlate" else "POLYBEAM_PATH_AND_PROFILE"
        row["nativeRepresentation"] = {
            "state": "SOURCE_FORM_READY" if points else "SOURCE_FORM_NEEDS_REVIEW",
            "kind": kind,
            "profile": profile,
            "contourPointCount": len(points),
            "contourPoints": points,
            "contourFeatures": contour_features,
            "chamferTypes": dict(chamfers),
        }
        if runtime_type == "ContourPlate" and points:
            thickness = re.fullmatch(r"PL([0-9]+(?:\.[0-9]+)?)", profile, re.IGNORECASE)
            axes = coordinate_system or {}
            axis_x = np.asarray(axes.get("axisX", []), dtype=float)
            axis_y = np.asarray(axes.get("axisY", []), dtype=float)
            normal = np.cross(axis_x, axis_y) if axis_x.shape == (3,) and axis_y.shape == (3,) else np.zeros(3)
            norm = float(np.linalg.norm(normal))
            if thickness is None or norm == 0:
                row["nativeRepresentation"]["state"] = "SOURCE_FORM_NEEDS_REVIEW"
                row["nativeRepresentation"]["reason"] = "PLATE_THICKNESS_OR_FRAME_UNRESOLVED"
            else:
                normal /= norm
                points_array = np.asarray(points, dtype=float)
                residual = float(np.max(np.abs((points_array-points_array[0]) @ normal)))
                row["nativeRepresentation"].update(
                    nominalThicknessMm=float(thickness.group(1)),
                    planeNormal=normal.tolist(),
                    contourPlanarityResidualMm=residual,
                    contourPlaneOrigin=points[0],
                )
                if residual > 0.1:
                    row["nativeRepresentation"]["state"] = "SOURCE_FORM_NEEDS_REVIEW"
                    row["nativeRepresentation"]["reason"] = "CONTOUR_NON_PLANAR_OVER_0_1_MM"
                raw_solid = value(evidence.get("rawSolid")) or {}
                raw_points = []
                for face in value(raw_solid.get("faces")) or []:
                    for loop in value(value(face).get("loops")) or []:
                        raw_points.extend(value(value(loop).get("vertices")) or [])
                if raw_points:
                    raw_heights = (np.asarray(raw_points, dtype=float)-points_array[0]) @ normal
                    raw_thickness = float(raw_heights.max()-raw_heights.min())
                    thickness_residual = abs(raw_thickness-float(thickness.group(1)))
                    row["nativeRepresentation"].update(
                        rawSolidThicknessMm=raw_thickness,
                        thicknessConsistencyResidualMm=thickness_residual,
                    )
                    if thickness_residual > 0.1:
                        row["nativeRepresentation"]["state"] = "SOURCE_FORM_NEEDS_REVIEW"
                        row["nativeRepresentation"]["reason"] = "PROFILE_RAW_SOLID_THICKNESS_MISMATCH"
                else:
                    row["nativeRepresentation"]["state"] = "SOURCE_FORM_NEEDS_REVIEW"
                    row["nativeRepresentation"]["reason"] = "RAW_SOLID_VERTICES_UNAVAILABLE_FOR_THICKNESS_CHECK"
        if not points:
            row["nativeRepresentation"]["reason"] = "EMPTY_MODELING_CONTOUR"
    else:
        row["nativeRepresentation"]["reason"] = "UNSUPPORTED_RUNTIME_TYPE"
    return row


def run(batch_path, summarize=summarize_part):
    root = Path(batch_path)
    manifest_path = root / "manifest.json"
    manifest_bytes = manifest_path.read_bytes()
    manifest = json.loads(manifest_bytes)
    if manifest.get("coordinateSpace") != "GLOBAL" or manifest.get("units") != "mm":
        raise ValueError("unsupported coordinate space or units")
    declared = {item["path"]: item["sha256"] for item in manifest["files"]}
    rows = []
    for path in sorted((root / "parts").glob("*.json")):
        payload = path.read_bytes()
        relative = f"parts/{path.name}"
        digest = hashlib.sha256(payload).hexdigest()
        if declared.get(relative) != digest:
            raise ValueError(f"frozen source digest mismatch: {relative}")
        record = json.loads(payload)
        if record.get("scopeRole") == "TARGET":
            rows.append(summarize(record, digest))

    readiness = Counter(row["nativeRepresentation"]["state"] for row in rows)
    types = Counter(row["runtimeType"] for row in rows)
    profiles = {key: dict(Counter(row["profile"] for row in rows if row["runtimeType"] == key))
                for key in sorted(types)}
    operations = Counter(operation["runtimeType"] for row in rows for operation in row["operations"])
    bolt_holes = [group for row in rows for group in row["boltGroupFacts"]]
    return {
        "schema": "nativeModelRepresentationAudit.v4",
        "batchId": manifest["batchId"],
        "manifestSha256": hashlib.sha256(manifest_bytes).hexdigest(),
        "implementationSha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "finalArcImplementationSha256": hashlib.sha256(Path(final_arc_features.__file__).read_bytes()).hexdigest(),
        "sourceExporterVersion": manifest.get("exporterVersion"),
        "units": manifest["units"],
        "coordinateSpace": manifest["coordinateSpace"],
        "targetCount": len(rows),
        "runtimeTypeCounts": dict(types),
        "sourceFormStateCounts": dict(readiness),
        "contourPlateFactStateCounts": dict(Counter(
            row["nativeRepresentation"].get("state") for row in rows
            if row["runtimeType"] == "ContourPlate")),
        "profileCountsByRuntimeType": profiles,
        "operationRuntimeTypeCounts": dict(operations),
        "finalArcStateCounts": dict(Counter(row["finalArcEvidence"]["state"] for row in rows)),
        "finalArcFeatureCount": sum(len(row["finalArcEvidence"]["features"]) for row in rows),
        "boltGroupHoleEvidenceCount": len(bolt_holes),
        "boltGroupHoleTypeCounts": dict(Counter(group["holeType"] for group in bolt_holes)),
        "boltObjectCounts": dict(Counter(str(group["boltObject"]) for group in bolt_holes)),
        "parts": rows,
        "scope": "Native source inventory and open circular strips on final Boolean-cut boundaries.",
    }


def unpack(field):
    if isinstance(field, dict):
        if "status" in field and "value" in field:
            return unpack(value(field))
        return {key: unpack(item) for key, item in field.items()}
    if isinstance(field, list):
        return [unpack(item) for item in field]
    return field


def extract(batch, audit):
    manifest = read(batch / "manifest.json")
    if audit["manifestSha256"] != digest(batch / "manifest.json"):
        raise ValueError("Audit and manifest differ")
    hashes = {f["path"]: f["sha256"] for f in manifest["files"]}
    owners = {}
    for assembly in unpack(read(batch / "assemblies.json")):
        for member in [assembly["mainPart"], *assembly["secondaries"]]:
            pid = str(member["id"])
            if pid in owners:
                raise ValueError(f"Duplicate member {pid}")
            owners[pid] = assembly["position"]
    axes, studs = bolt_frames(batch, manifest)
    rows = {}
    for native in audit["parts"]:
        pid = native["partId"]
        path = f"parts/{pid}.json"
        data = (batch / path).read_bytes()
        if sha256(data).hexdigest() != native["sourceSha256"] or hashes[path] != native["sourceSha256"]:
            raise ValueError(f"Source mismatch {pid}")
        record = json.loads(data)
        if record["scopeRole"] != "TARGET" or pid in rows or str(record["partId"]) != pid:
            raise ValueError(f"Invalid instance {pid}")
        e = value(record["evidence"])
        solid = unpack(e["finalSolid"])
        raw = unpack(e["rawSolid"])
        operations = unpack(e["operations"])
        for op in operations:
            geom = op.get("operativeGeometry")
            if geom:
                geom.pop("rawSolid", None)
        groups = [bolt_group_fact(g) for g in value(e["boltGroups"])]
        rows[pid] = dict(assembly=owners[pid], part=native["partPosition"], id=pid,
                         guid=native["guid"], sourceSha256=native["sourceSha256"],
                         material=native["material"], profile=native["profile"],
                         kind=native["runtimeType"], native=native["nativeRepresentation"],
                         frame=unpack(e["coordinateSystem"]), boltGroups=groups,
                         boltAxes={g["id"]:axes[g["id"]] for g in groups if g["id"] in axes},
                         studIds=studs.intersection(g["id"] for g in groups),
                         operations=operations, arcs=native["finalArcEvidence"],
                         faces=solid["faces"], rawFaces=raw["faces"])
    if set(rows) != set(owners) or len(rows) != manifest["counts"]["targetParts"]:
        raise ValueError("Assembly membership mismatch")
    return list(rows.values())


def assembly_context(batch, rows):
    """Publish the owning assembly and global final-face references for neighbour instances."""
    manifest = read(batch/"manifest.json")
    hashes = {f["path"]: f["sha256"] for f in manifest["files"]}
    raw = (batch/"assemblies.json").read_bytes()
    if sha256(raw).hexdigest() != hashes["assemblies.json"]:
        raise ValueError("构件归属摘要不符")
    owners = {}
    assemblies = unpack(json.loads(raw))
    marks = Counter(a["position"] for a in assemblies)
    names = {}
    for a in assemblies:
        aid, mark = str(a["identity"]["id"]), a["position"]
        names[aid] = f"{mark} [{aid}]" if marks[mark]>1 else mark
        for member in [a["mainPart"], *a["secondaries"]]:
            owners[str(member["id"])] = str(a["identity"]["id"])
    for row in rows:
        row["assemblyId"] = owners[row["id"]]
        if marks[row["assembly"]] > 1:
            row["assembly"] = names[row["assemblyId"]]
    context = []
    for ref in manifest["parts"]:
        if ref["scopeRole"] != "CONTEXT":
            continue
        path = ref["path"]
        raw = (batch/path).read_bytes()
        if sha256(raw).hexdigest()!=hashes[path]:
            raise ValueError(f"上下文实体摘要不符 {path}")
        record = json.loads(raw)
        if record["partId"]!=ref["id"] or record["scopeRole"]!="CONTEXT":
            raise ValueError(f"上下文实例不符 {path}")
        e = value(record["evidence"])
        solid = value(e["finalSolid"]) or {}
        assembly = value(e["assembly"]) or {}
        faces = unpack(solid.get("faces")) or []
        context.append(dict(id=str(ref["id"]),guid=value(e["guid"]),assemblyId=str(assembly["id"]) if "id" in assembly else None,
                            boltGroupRecords=value(e["boltGroups"]) or [],sourceSha256=hashes[path],
                            finalFaces=faces, localGeometry=material_support(face_points(faces))))
    return context


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    output = Path(args.output)
    if output.exists():
        raise FileExistsError(output)
    report = run(args.batch)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({key: report[key] for key in
                      ("batchId", "targetCount", "runtimeTypeCounts", "sourceFormStateCounts",
                       "finalArcStateCounts", "finalArcFeatureCount")},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
