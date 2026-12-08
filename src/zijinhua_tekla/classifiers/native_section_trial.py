"""Offline R1 planar-shell section evidence. No manufacturing role assignment."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

import numpy as np
from shapely.geometry import Polygon, mapping

from ..geometry_facts.planar_shell import prepare_faces
from .direction_groups import analyze_direction_groups

from ..geometry_facts.sections import NUM, PLANE_TOL, basis, polygons, line_segments, slice_part, section_evidence


def read(field):
    if not isinstance(field, dict) or field.get("status") != "READ":
        raise ValueError("required field not READ")
    return field["value"]


def prepare_part(part_id, evidence):
    """Reject incomplete/non-planar shells rather than silently dropping faces."""
    result = {"partId": str(part_id), "state": "UNRESOLVED", "faces": [], "points": np.empty((0, 3))}
    try:
        value = read(evidence)
        result.update(position=read(value["reports"]["PART_POS"]), profile=read(value["profile"]),
                      runtimeType=value["runtimeType"])
        faces = read(read(value["finalSolid"])["faces"])
        plain = [dict(id=f["id"], normal=read(f["normal"]),
                      loops=[dict(vertices=read(loop["vertices"])) for loop in read(f["loops"])]) for f in faces]
        result.update(prepare_faces(plain))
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
