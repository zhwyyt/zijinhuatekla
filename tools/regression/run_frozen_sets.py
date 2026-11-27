"""Rerun the frozen main-material regression sets and compare per instance.

Usage: python -X utf8 tools/regression/run_frozen_sets.py <output-dir>

Inputs are pinned by the digests recorded in the frozen ledgers:
- 99 parts, 11-23 batch: T3-3GL-241 (H), two T3-2YPGL-5 (BOX)
- 37 main parts, 11-18 batch: T3-5GKZ-10, T3-5GKZ-2 (BOX), T3-6GL-199 (H)
"""
import json
import os
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
O23 = ROOT / "outputs/selected-review-20261123"
SETS = [
    dict(
        name="99",
        geometry=O23 / "geometry/实例分组.json",
        directions=O23 / "directions/方向候选与实际跨度.json",
        candidates=O23 / "candidates.json",
        sections=O23 / "sections",
        reference=O23 / "body-membership/ledgers",
        systems={"T3-3GL-241": "H", "T3-2YPGL-5 [63763426]": "BOX", "T3-2YPGL-5 [63788682]": "BOX"},
    ),
    dict(
        name="37",
        geometry=ROOT / "outputs/instance-geometry-20261118/实例几何证据.json",
        directions=ROOT / "outputs/instance-directions-20261118/方向候选与实际跨度.json",
        candidates=ROOT / "outputs/spatial-axis-20261118/候选证据.json",
        sections=ROOT / "outputs/candidate-sections-20261118",
        reference=O23 / "body-membership/regression",
        accepted=ROOT / "outputs/main-material-20261118",
        systems={"T3-5GKZ-10": "BOX", "T3-5GKZ-2": "BOX", "T3-6GL-199": "H"},
    ),
]


def roles(path):
    data = json.loads(Path(path).read_text(encoding="utf8"))
    return {str(p["partId"]): (p.get("state"), p.get("role")) for p in data.get("parts", [])}


def compare(label, new, ref):
    diff = sorted(k for k in set(new) | set(ref) if new.get(k) != ref.get(k))
    print(f"    vs {label}: parts {len(new)}/{len(ref)} | diff {len(diff)}")
    for k in diff[:20]:
        print(f"      {k}: {label}={ref.get(k)!r} new={new.get(k)!r}")
    return bool(diff)


def main(out):
    out = Path(out)
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
    failed = False
    for s in SETS:
        target = out / s["name"]
        for name, system in s["systems"].items():
            cmd = [sys.executable, "-X", "utf8", str(ROOT / "tools/run_section_main_material.py"),
                   str(s["geometry"]), str(s["directions"]), str(s["candidates"]),
                   str(s["sections"] / f"{name}.json"), str(target), "--system", system]
            r = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf8")
            if r.returncode:
                failed = True
                print(f"[{s['name']}] {name}: rc={r.returncode}\n{r.stderr[-2000:]}")
                continue
            new = roles(target / f"{name}.json")
            print(f"[{s['name']}] {name} {system}: {dict(Counter(new.values()))}")
            failed |= compare("frozen", new, roles(s["reference"] / f"{name}.json"))
            if "accepted" in s:
                failed |= compare("accepted-1118", new, roles(s["accepted"] / f"{name}.json"))
    print("RESULT", "FAIL" if failed else "PASS")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
