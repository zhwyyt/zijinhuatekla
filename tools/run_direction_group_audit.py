"""Step 1 only: freeze complete direction groups and validate accounting."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

from zijinhua_tekla.classifiers.direction_groups import analyze_direction_groups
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
    result = analyze_direction_groups(assembly["parts"])
    if result != analyze_direction_groups(assembly["parts"][::-1]):
        raise AssertionError("input ordering changed direction evidence")
    members = [pid for group in result["groups"] for pid in group["supportIds"]]
    eligible = {r["partId"] for r in result["rows"] if r["state"] == "DIRECTION_CANDIDATE"}
    assert set(members) == eligible and len(members) == len(eligible)
    assert {r["partId"] for r in result["rows"]} == {p["partId"] for p in assembly["parts"]}
    for group in result["groups"]:
        assert abs(group["envelopeSpanMm"]-group["coverageMm"]-group["totalGapMm"]) < 0.1
        assert all(m["anchorAngleDeg"] <= result["windowDeg"]+1e-9 for m in group["members"])
    source = Path(__file__).resolve().parents[1]/"src/zijinhua_tekla/classifiers/direction_groups.py"
    result.update(schema="directionGroupStep1.v1", assemblyId=assembly["assemblyId"],
                  position=assembly["position"], batchId=assembly["batchId"], sourceDigests=assembly["digests"],
                  implementationSha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                  checks={"instanceAccounting": "PASS", "noDuplicateMembership": "PASS", "projectionSpanAccounting": "PASS",
                          "anchorWindow": "PASS", "reverseInputOrder": "PASS"},
                  downstreamState="BLOCKED_LOCAL_GEOMETRY_AND_SEGMENT_DIRECTIONS_NOT_ANALYZED")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"stepAcceptance": result["stepAcceptance"], "bodyGroupingAllowed": result["bodyGroupingAllowed"],
                      "parts": len(result["rows"]), "states": dict(Counter(r["state"] for r in result["rows"])),
                      "groups": [{"id": g["groupId"], "members": len(g["members"]), "coverageMm": g["coverageMm"],
                                  "gapMm": g["totalGapMm"], "maxPairAngleDeg": g["maxPairAngleDeg"]} for g in result["groups"]]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
