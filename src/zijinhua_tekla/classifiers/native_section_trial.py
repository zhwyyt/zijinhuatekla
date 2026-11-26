"""Offline R1 planar-shell section evidence. No manufacturing role assignment."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

import numpy as np
from shapely.geometry import LineString, Point, Polygon, mapping
from shapely.ops import polygonize_full, unary_union

from .direction_groups import analyze_direction_groups

NUM = 1e-6
PLANE_TOL = 0.1


def read(field):
    if not isinstance(field, dict) or field.get("status") != "READ":
        raise ValueError("required field not READ")
    return field["value"]


def polygons(geometry):
    if isinstance(geometry, Polygon):
        return [geometry] if not geometry.is_empty else []
    return [p for g in getattr(geometry, "geoms", []) for p in polygons(g)]


def line_segments(geometry):
    if isinstance(geometry, LineString):
        return [geometry] if geometry.length > NUM else []
    return [line for g in getattr(geometry, "geoms", []) for line in line_segments(g)]


def basis(normal):
    ref = np.eye(3)[np.argmin(np.abs(normal))]
    u = np.cross(normal, ref)
    u /= np.linalg.norm(u)
    return np.stack([u, np.cross(normal, u)], axis=1)


def prepare_part(part_id, evidence):
    """Reject incomplete/non-planar shells rather than silently dropping faces."""
    result = {"partId": str(part_id), "state": "UNRESOLVED", "faces": [], "points": np.empty((0, 3))}
    try:
        value = read(evidence)
        result.update(position=read(value["reports"]["PART_POS"]), profile=read(value["profile"]),
                      runtimeType=value["runtimeType"])
        faces = read(read(value["finalSolid"])["faces"])
        if not faces:
            raise ValueError("empty final solid")
        vertices, edges, prepared = [], Counter(), []
        for face in faces:
            normal = np.asarray(read(face["normal"]), float)
            normal /= np.linalg.norm(normal)
            loops = [np.asarray(read(loop["vertices"]), float) for loop in read(face["loops"])]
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
                vertices.extend(loop)
                for a, b in zip(loop, np.roll(loop, -1, axis=0)):
                    ka, kb = tuple(np.round(a / NUM).astype(np.int64)), tuple(np.round(b / NUM).astype(np.int64))
                    if ka != kb:
                        edges[tuple(sorted((ka, kb)))] += 1
            prepared.append({"id": face["id"], "origin": origin, "normal": normal,
                             "uv": uv, "region": region, "loops": loops, "residualMm": residual})
        if any(count != 2 for count in edges.values()):
            raise ValueError("non-closed planar shell edge incidence")
        result.update(state="PLANAR_SHELL_READY", faces=prepared,
                      points=np.unique(np.asarray(vertices), axis=0),
                      maxPlaneResidualMm=max(face["residualMm"] for face in prepared))
    except (KeyError, TypeError, ValueError, np.linalg.LinAlgError) as error:
        result["reason"] = str(error)
    return result


def load_batch(batch, assembly_id):
    root = Path(batch)
    assemblies = json.loads((root / "assemblies.json").read_text(encoding="utf-8"))
    by_id = {str(a["identity"]["id"]): a for a in assemblies}
    assembly = by_id[str(assembly_id)]
    members, pending, seen = set(), [assembly], set()
    while pending:
        current = pending.pop()
        ident = str(current["identity"]["id"])
        if ident in seen:
            continue
        seen.add(ident)
        members.add(str(read(current["mainPart"])["id"]))
        members.update(str(p["id"]) for p in read(current["secondaries"]))
        children = read(current["subAssemblies"]) if "subAssemblies" in current else []
        pending.extend(by_id[str(child["id"])] for child in children)
    parts, digests = [], {}
    for part_id in sorted(members):
        relative = f"parts/{part_id}.json"
        payload = (root / relative).read_bytes()
        digests[relative] = hashlib.sha256(payload).hexdigest()
        record = json.loads(payload)
        if str(record["partId"]) != part_id or record["scopeRole"] != "TARGET":
            raise ValueError("target instance mismatch")
        parts.append(prepare_part(part_id, record["evidence"]))
    for filename in ("manifest.json", "assemblies.json", "connections.json"):
        digests[filename] = hashlib.sha256((root / filename).read_bytes()).hexdigest()
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("coordinateSpace") != "GLOBAL" or manifest.get("units") != "mm":
        raise ValueError("unsupported coordinate space or units")
    declared = {f["path"]: f["sha256"] for f in manifest["files"]}
    if any(declared.get(path) != digest for path, digest in digests.items() if path != "manifest.json"):
        raise ValueError("frozen source digest mismatch")
    welds = []
    for weld in json.loads((root / "connections.json").read_text(encoding="utf-8"))["welds"]:
        a, b = str(read(weld["mainObject"])["id"]), str(read(weld["secondaryObject"])["id"])
        if a in members and b in members:
            welds.append({"id": str(weld["identity"]["id"]), "a": a, "b": b})
    return {"assemblyId": str(assembly_id), "position": read(assembly["position"]),
            "batchId": manifest["batchId"], "parts": parts, "welds": welds, "digests": digests}


def merged_intervals(intervals):
    merged = []
    for low, high in sorted(intervals):
        if merged and low <= merged[-1][1] + NUM:
            merged[-1][1] = max(high, merged[-1][1])
        else:
            merged.append([float(low), float(high)])
    return merged


def axis_candidates(parts):
    analysis = analyze_direction_groups(parts)
    result = [dict(group) for group in analysis["groups"][:2]]
    global_candidate = analysis["globalCandidate"]
    if global_candidate and global_candidate["direction"] is not None:
        result.append(dict(global_candidate))
    for index, item in enumerate(result):
        item.update(id=f"axis-{index+1}", state="CANDIDATE_ONLY")
    return result


def slice_part(part, origin, direction, station):
    """Intersect finite face material regions; preserve holes by parity."""
    origin, direction = np.asarray(origin), np.asarray(direction)
    uv = basis(direction)
    segments = []
    for face in part["faces"]:
        n, o = face["normal"], face["origin"]
        hits = []
        distances = [(loop-origin) @ direction - station for loop in face["loops"]]
        if all(np.max(np.abs(d)) < NUM for d in distances):
            return {"state": "COPLANAR_STATION", "geometry": Polygon()}
        for loop, ds in zip(face["loops"], distances):
            for a, b, da, db in zip(loop, np.roll(loop, -1, axis=0), ds, np.roll(ds, -1)):
                if abs(da) < 1e-10:
                    hits.append(a)
                if (da < 0 < db) or (db < 0 < da):
                    hits.append(a + (b-a)*(da/(da-db)))
        tangent = np.cross(n, direction)
        if len(hits) < 2 or np.linalg.norm(tangent) < 1e-10:
            continue
        ordered = []
        for hit in sorted(hits, key=lambda p: float(p @ tangent)):
            if not ordered or np.linalg.norm(hit-ordered[-1]) > NUM:
                ordered.append(hit)
        for a, b in zip(ordered, ordered[1:]):
            midpoint = ((a+b)/2-o) @ face["uv"]
            if not face["region"].covers(Point(midpoint)):
                continue
            points = (np.array([a, b])-origin) @ uv
            points = np.round(points / NUM) * NUM
            if np.linalg.norm(points[0]-points[-1]) > NUM:
                segments.append(LineString(points))
    if not segments:
        return {"state": "NO_INTERSECTION", "geometry": Polygon()}
    net = unary_union(segments)
    cells, cuts, dangles, invalid = polygonize_full(net)
    if cuts.length + dangles.length + invalid.length > 4*NUM:
        return {"state": "OPEN_SECTION", "geometry": Polygon(), "openLengthMm": cuts.length+dangles.length+invalid.length}
    # Every cell is bounded by section lines; ray parity against ALL source
    # boundaries distinguishes material cells from void cells (including holes).
    edges = [(np.array(a), np.array(b)) for line in line_segments(net)
             for a, b in zip(list(line.coords), list(line.coords)[1:])]
    material = []
    for cell in polygons(cells):
        point = cell.representative_point()
        crossings = sum(1 for a, b in edges if (a[1] > point.y) != (b[1] > point.y)
                        and point.x < a[0] + (point.y-a[1])*(b[0]-a[0])/(b[1]-a[1]))
        if crossings % 2:
            material.append(cell)
    if not material:
        return {"state": "EMPTY_MATERIAL_UNRESOLVED", "geometry": Polygon()}
    return {"state": "SECTION_READY", "geometry": unary_union(material)}


def section_evidence(part_sections):
    union = unary_union(list(part_sections.values()))
    components = []
    for component in sorted(polygons(union), key=lambda p: (-p.area, p.bounds)):
        # Exterior alone does not prove a main wall. Inner plate ends can also
        # touch it, so persist lengths without assigning manufacturing roles.
        exterior = component.exterior
        interiors = unary_union([LineString(ring.coords) for ring in component.interiors])
        contributors = []
        for part_id, section in part_sections.items():
            overlap = section.intersection(component).area
            if overlap > NUM*NUM:
                contributors.append({"partId": part_id, "materialAreaMm2": overlap,
                                     "exteriorLengthMm": section.boundary.intersection(exterior).length,
                                     "interiorLengthMm": section.boundary.intersection(interiors).length})
        components.append({"materialAreaMm2": component.area, "cavityCount": len(component.interiors),
                           "cavityAreaMm2": sum(Polygon(r).area for r in component.interiors),
                           "geometry": mapping(component), "contributors": contributors})
    return components


def run_trial(assembly, spacing=100.0, max_stations=500):
    if spacing <= 0 or max_stations < 1:
        raise ValueError("positive spacing and station budget required")
    parts = assembly["parts"]
    usable = [p for p in parts if p["state"] == "PLANAR_SHELL_READY"]
    candidates = axis_candidates(parts)
    results = []
    for candidate in candidates:
        direction, origin = np.array(candidate["direction"]), np.array(candidate["origin"])
        ranges = {p["partId"]: ((p["points"]-origin) @ direction) for p in usable}
        low, high = min(v.min() for v in ranges.values()), max(v.max() for v in ranges.values())
        baseline = list(np.arange(low+spacing/2, high, spacing))
        events = sorted({float(v) for values in ranges.values() for v in (values.min(), values.max())})
        extra = [e+delta for e in events for delta in (-0.2, 0.2) if low < e+delta < high]
        # Baseline first, evenly distributed event sample if budget exhausted.
        selected = baseline[:max_stations]
        room = max_stations-len(selected)
        if room and extra:
            selected.extend(extra[i] for i in sorted(set(np.linspace(0, len(extra)-1, min(room, len(extra)), dtype=int))))
        selected = sorted(set(selected))
        frames = []
        for station in selected:
            sections, states = {}, {}
            for part in usable:
                values = ranges[part["partId"]]
                if not values.min()-NUM <= station <= values.max()+NUM:
                    continue
                result = slice_part(part, origin, direction, station)
                states[part["partId"]] = result["state"]
                if result["state"] == "SECTION_READY":
                    sections[part["partId"]] = result["geometry"]
            frames.append({"stationMm": station, "partStates": states,
                           "partSections": {pid: mapping(geo) for pid, geo in sections.items()},
                           "components": section_evidence(sections)})
        support = set(candidate["supportIds"])
        candidate = dict(candidate, declaredWeldsAmongSupports=[w for w in assembly["welds"] if w["a"] in support and w["b"] in support])
        counts = Counter(state for frame in frames for state in frame["partStates"].values())
        results.append({"candidate": candidate, "frames": frames, "sectionStateCounts": dict(counts),
                        "eventSamplingComplete": len(selected) >= len(set(baseline+extra)),
                        "stationCount": len(frames),
                        "stationsWithCavity": sum(any(c["cavityCount"] for c in f["components"]) for f in frames)})
    return {"schema": "nativeSectionTrial.v1", "assemblyId": assembly["assemblyId"],
            "position": assembly["position"], "batchId": assembly["batchId"],
            "sourceDigests": assembly["digests"], "state": "GEOMETRY_TRIAL_ONLY",
            "parameters": {"spacingMm": spacing, "maxStationsPerAxis": max_stations,
                           "numericalGridMm": NUM, "planeResidualBudgetMm": PLANE_TOL},
            "parts": [{k: v for k, v in p.items() if k not in ("faces", "points")} | {"mainMaterial": "UNRESOLVED"} for p in parts],
            "axes": results,
            "limits": ["Polygonal planar-shell evidence, not an exact curved BREP",
                       "No convex hull or gap filling; declared welds do not create material",
                       "Finite samples do not prove intervals or manufacturing roles",
                       "Axis candidates are not selected body axes; no automatic main material labels"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", required=True)
    parser.add_argument("--assembly-id", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--spacing", type=float, default=100)
    parser.add_argument("--max-stations", type=int, default=500)
    args = parser.parse_args()
    output = Path(args.output)
    if output.exists():
        raise FileExistsError(output)
    result = run_trial(load_batch(args.batch, args.assembly_id), args.spacing, args.max_stations)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"parts": len(result["parts"]), "axes": [{"id": a["candidate"]["id"], "stations": a["stationCount"],
          "cavityStations": a["stationsWithCavity"], "sectionStates": a["sectionStateCounts"]} for a in result["axes"]]}))


if __name__ == "__main__":
    main()
