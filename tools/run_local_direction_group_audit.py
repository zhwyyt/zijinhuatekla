"""Freeze local direction groups with complete instance and segment accounting."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

from zijinhua_tekla.classifiers.local_direction_groups import analyze_local_direction_groups
from zijinhua_tekla.classifiers.native_section_trial import load_batch


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", required=True)
    parser.add_argument("--assembly-id", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    output = Path(args.output)
    if output.exists():
        raise FileExistsError(output)
    assembly = load_batch(args.batch, args.assembly_id)
    result = analyze_local_direction_groups(assembly["parts"])
    if result != analyze_local_direction_groups(assembly["parts"][::-1]):
        raise AssertionError("input ordering changed local direction evidence")
    rows = result["rows"]
    assert {r["partId"] for r in rows} == {p["partId"] for p in assembly["parts"]}
    grouped = [sid for g in result["groups"] for sid in g["segmentIds"]]
    expected = {sid for r in rows for sid in r["groupedSegmentIds"]}
    assert set(grouped) == expected and len(grouped) == len(expected)
    pending = {u["localSegmentId"] for u in result["unresolved"] if u["localSegmentId"] is not None}
    all_segments = {s["localSegmentId"] for f in result["geometryFacts"] for s in f["localSegments"]}
    assert not expected.intersection(pending) and expected | pending == all_segments
    unresolved_parents = {u["partId"] for u in result["unresolved"]}
    assert all(r["partId"] in unresolved_parents for r in rows if r["state"] != "LOCAL_DIRECTIONS_READY")
    for group in result["groups"]:
        assert abs(group["envelopeSpanMm"]-group["coverageMm"]-group["totalGapMm"]) < 0.1
        assert all(m["anchorAngleDeg"] <= result["windowDeg"]+1e-9 for m in group["members"])
        assert group["parentCount"] == len(set(m["parentPartId"] for m in group["members"]))
    checkout = Path(__file__).resolve().parents[1]
    sources = ["src/zijinhua_tekla/classifiers/"+name+".py" for name in
               ("local_direction_groups", "local_plate_geometry", "direction_groups", "native_section_trial")]
    sources.append("tools/run_local_direction_group_audit.py")
    result.update(assemblyId=assembly["assemblyId"], position=assembly["position"], batchId=assembly["batchId"],
                  sourceDigests=assembly["digests"],
                  implementationSha256={name: hashlib.sha256((checkout/name).read_bytes()).hexdigest() for name in sources},
                  checks={name: "PASS" for name in ("instanceAccounting", "segmentAccounting", "uniqueSegmentMembership",
                                                    "parentDeduplication", "projectionSpanAccounting", "anchorWindow", "reverseInputOrder")},
                  stepAcceptance="NOT_ACCEPTED_SAMPLE_GEOMETRY_INCOMPLETE" if
                  any(r["shapeState"] != "SUPPORTED" for r in rows) else "PENDING_SAMPLE_DIRECTION_REVIEW")
    result["downstreamState"] = "BLOCKED_PENDING_SELECTED_SAMPLE_ACCEPTANCE"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"stepAcceptance": result["stepAcceptance"], "parts": len(rows),
                      "states": dict(Counter(r["state"] for r in rows)), "segments": len(all_segments),
                      "groupedSegments": len(grouped), "unresolvedEntries": len(result["unresolved"]),
                      "groups": [{"id": g["groupId"], "segments": g["segmentCount"], "parents": g["parentCount"],
                                  "coverageMm": g["coverageMm"], "gapMm": g["totalGapMm"]} for g in result["groups"]]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
