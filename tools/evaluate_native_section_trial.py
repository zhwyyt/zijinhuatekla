"""Compare frozen geometric evidence with separately loaded positive labels."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re


def evaluate(trial_path, seed_path, case_id):
    payload = Path(trial_path).read_bytes()
    trial_digest = hashlib.sha256(payload).hexdigest()
    trial = json.loads(payload)
    labels = json.loads(Path(seed_path).read_text(encoding="utf-8"))
    case = next(item for item in labels["cases"] if item["case_id"] == case_id)
    positions = set(re.findall(r"\b[A-Za-z0-9]+-P-\d+\b", case["human_note"]))
    if not positions:
        raise ValueError("case has no explicit plate positions")
    part_by_id = {p["partId"]: p for p in trial["parts"]}
    binding = {position: sorted(pid for pid, part in part_by_id.items() if part.get("position") == position)
               for position in sorted(positions)}
    axes = []
    for axis in trial["axes"]:
        counts = defaultdict(Counter)
        for frame in axis["frames"]:
            for pid, state in frame["partStates"].items():
                counts[pid][state] += 1
            outer, inner = set(), set()
            for component in frame["components"]:
                if not component["cavityCount"]:
                    continue
                for contributor in component["contributors"]:
                    pid = contributor["partId"]
                    if contributor["exteriorLengthMm"] > 1e-6:
                        outer.add(pid)
                    if contributor["interiorLengthMm"] > 1e-6:
                        inner.add(pid)
            for pid in outer:
                counts[pid]["cavityExteriorStations"] += 1
            for pid in inner:
                counts[pid]["cavityInteriorStations"] += 1
            for pid in outer & inner:
                counts[pid]["bothBoundaryStations"] += 1
        rows = [{"partId": pid, "position": part.get("position"), "historicalPositivePosition": part.get("position") in positions,
                 "mainMaterial": part["mainMaterial"], **dict(counts[pid])} for pid, part in part_by_id.items()]
        observed = {r["position"] for r in rows if r["historicalPositivePosition"] and r.get("cavityExteriorStations", 0)}
        axes.append({"axisId": axis["candidate"]["id"], "source": axis["candidate"]["source"],
                     "stationCount": axis["stationCount"], "stationsWithCavity": axis["stationsWithCavity"],
                     "expectedPositionsWithExteriorEvidence": len(observed),
                     "expectedPositionsWithoutExteriorEvidence": sorted(positions-observed), "rows": rows})
    return {"trialSha256": trial_digest, "caseId": case_id, "positionBinding": binding,
            "expectedPositionCount": len(positions), "boundInstanceCount": sum(map(len, binding.values())),
            "precision": None, "recall": None, "falsePositives": None,
            "meaning": "Boundary evidence coverage only. Roles remain unresolved. Historical labels confirm positions, not independently relabeled duplicate instances. Unlisted positions have no negative truth labels.",
            "axes": axes}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trial", required=True)
    parser.add_argument("--seed", required=True)
    parser.add_argument("--case-id", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    output = Path(args.output)
    if output.exists():
        raise FileExistsError(output)
    result = evaluate(args.trial, args.seed, args.case_id)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"expectedPositions": result["expectedPositionCount"], "boundInstances": result["boundInstanceCount"],
                      "axes": [{k: v for k, v in a.items() if k != "rows"} for a in result["axes"]]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
