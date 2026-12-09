"""L4: name per-instance machining features from the same batch's single-part facts."""
from ..classifiers.review_features import verify_feature_batch, part_features
from ..frozen_io import digest, read, write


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
