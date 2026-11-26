import argparse
from collections import Counter
from pathlib import Path
import re

from run_batch import digest, read, write
from zijinhua_tekla.classifiers.review_features import connection_context, part_features
from zijinhua_tekla.reports import main_material_review


def collect_features(root, geometry_file, output):
    geometry = read(geometry_file)
    parts = {part["id"]: part for part in geometry["parts"]}
    missing = empty_solids(root)
    axes, studs = connection_context(root / "batch", geometry, parts | missing)
    results, issues = {}, []
    for index, (identity, part) in enumerate(parts.items(), 1):
        try:
            result = part_features(part, axes, studs)
            if part["family"] == "弯折箱型材":
                result["form"] = "型材（弯折箱型材 " + part["native"]["profile"] + "）"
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
                            bevelReason="本批最终实体无面，无法核对加工边界",bevelFaceIndices=[])
        issues.append(dict(id=pid,part=p["partPosition"],reason=results[pid]["bevelReason"]))
    write(output, dict(geometrySha256=digest(geometry_file), features=results))
    write(root / "feature-issues.json", issues)
    print("Features", len(results), "issues", len(issues), flush=True)


def empty_solids(root):
    return {p["partId"]:p for p in read(root/"native.json")["parts"] if p["finalFaceCount"]==0}


def publish(root, geometry_file, cache):
    source = read(cache)
    if source["geometrySha256"] != digest(geometry_file):
        raise ValueError("零件特征与几何批次不一致")
    features = source["features"]
    main_material_review.part_features = lambda part, *_: features[part["id"]]
    page = root / "构件主材与零件特征复核.html"
    count = main_material_review.export_main_material_review(root / "ledgers", geometry_file, page, root / "batch")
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
