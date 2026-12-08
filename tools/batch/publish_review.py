import argparse
from collections import Counter
from pathlib import Path
import re

from zijinhua_tekla.frozen_io import digest, read, write
from zijinhua_tekla.classifiers.review_features import verify_feature_batch, part_features
from zijinhua_tekla.reports import main_material_review


def collect_features(root, geometry_file, output):
    geometry = read(geometry_file)
    parts = {part["id"]: part for part in geometry["parts"]}
    missing = unavailable_parts(geometry)
    verify_feature_batch(root / "batch", geometry, parts | missing)
    results, issues = {}, []
    for index, (identity, part) in enumerate(parts.items(), 1):
        try:
            result = part_features(part)
        except Exception as error:
            reason = type(error).__name__ + " " + str(error)
            issues.append(dict(id=identity, part=part["part"], assembly=part["assembly"], reason=reason))
            result = dict(shape="待复核", holes="待复核", form=part["family"], bevel="待复核",
                          bevelReason=reason, bevelFaceIndices=[])
        results[identity] = result
        if index % 1000 == 0:
            print("Part features", index, flush=True)
    for pid,p in missing.items():
        results[pid] = dict(shape="待复核",holes="待复核",form="型材（原生规格 "+p["profile"]+"）",bevel="待复核",
                            bevelReason=p["reason"],bevelFaceIndices=[])
        issues.append(dict(id=pid,part=p["part"],reason=results[pid]["bevelReason"]))
    write(output, dict(geometrySha256=digest(geometry_file), features=results))
    write(root / "feature-issues.json", issues)
    print("Features", len(results), "issues", len(issues), flush=True)


def unavailable_parts(geometry):
    if "unavailableParts" not in geometry:
        raise ValueError("缺少不可测实例清单，请重跑单件几何")
    return {p["id"]:p for p in geometry["unavailableParts"]}


def publish(root, geometry_file, cache):
    source = read(cache)
    if source["geometrySha256"] != digest(geometry_file):
        raise ValueError("零件特征与几何批次不一致")
    features = source["features"]
    page = root / "构件主材与零件特征复核.html"
    count = main_material_review.export_main_material_review(root / "ledgers", geometry_file, page, root / "batch", features=features)
    payload = re.search(r'<script type="application/json" id="source">(.*?)</script>',
                        page.read_text(encoding="utf-8"), re.S)
    import json
    data = json.loads(payload.group(1))
    manifest = read(root / "batch/manifest.json")
    targets = {str(part["id"]) for part in manifest["parts"] if part["scopeRole"] == "TARGET"}
    names = read(root / "names.json")
    identities = {names[str(i)] for i in manifest["rootAssemblyIds"]}
    assert len(data["parts"]) == count == len(targets)
    assert {part["id"] for part in data["parts"]} == targets
    assert set(data["systems"]) == identities == {part["assembly"] for part in data["parts"]}
    assert all(names[f"part:{part['id']}"] == part["assembly"] for part in data["parts"])
    report = dict(assemblies=len(identities), parts=count,
                  material=dict(Counter(part["state"] for part in data["parts"])),
                  bevel=dict(Counter(part["features"]["bevel"] for part in data["parts"])),
                  systems=dict(Counter(data["systems"].values())))
    write(root / "summary.json", report)
    print(report, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("stage", choices=("features", "publish"))
    args = parser.parse_args()
    geometry_file = args.root / "geometry/实例几何证据.json"
    cache = args.root / "features.json"
    (collect_features if args.stage == "features" else publish)(args.root, geometry_file, cache)
