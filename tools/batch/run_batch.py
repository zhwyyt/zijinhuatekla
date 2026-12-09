import argparse
from collections import Counter
from pathlib import Path


from audit_instance_geometry import assembly_context, explain, extract, unpack
from run_native_model_representation_audit import run as audit_native, summarize_part
from zijinhua_tekla.frozen_io import digest, read, write
from zijinhua_tekla.interpretation.instance_directions import instance_directions
from zijinhua_tekla.classifiers.local_direction_groups import group_instance_candidates


def geometry_stage(root):
    batch = root / "batch"
    manifest = read(batch / "manifest.json")
    selection = read(root / "selection/manifest.json")
    assert set(manifest["rootAssemblyIds"]) == set(selection["rootAssemblyIds"])
    assert manifest["model"] == selection["model"]
    assert manifest["selectionUnchanged"] and manifest["workPlaneRestored"]
    def from_cache(record, checksum):
        path = root / "native-cache" / (str(record["partId"]) + ".json")
        if path.is_file():
            row = read(path)
            if row["sourceSha256"] == checksum and row["partId"] == str(record["partId"]):
                return row
        return summarize_part(record, checksum)
    native = audit_native(batch, summarize=from_cache)
    write(root / "native.json", native)
    assemblies = unpack(read(batch / "assemblies.json"))
    marks = Counter(assembly["position"] for assembly in assemblies)
    names = {}
    for assembly in assemblies:
        number = assembly["position"]
        identity = assembly["identity"]["id"]
        name = f"{number} [{identity}]" if marks[number] != 1 or not number else number
        name = str(identity) if any(c in name for c in '<>:"/\\|?*') else name
        names[str(identity)] = name
        for member in [assembly["mainPart"], *assembly["secondaries"]]:
            names[f"part:{member['id']}"] = name
    rows, unavailable, directions, issues = [], [], [], []
    for row in extract(batch, native):
        row["assembly"] = names[f"part:{row['id']}"]
        unresolved = row["arcs"]["unresolved"]
        edge_only = [item for item in unresolved if not item.get("faceIds")]
        row["arcs"] = dict(row["arcs"], unresolved=[item for item in unresolved if item.get("faceIds")])
        try:
            facts = explain(row)
            if facts.get("geometryStatus") == "UNAVAILABLE":
                unavailable.append(facts)
                issues.append(dict(stage="几何解释", id=row["id"], part=row["part"],
                                   assembly=row["assembly"], reason=facts["reason"]))
                continue
            facts["notes"].extend(
                f"局部圆弧邻接待核 {item['reason']}：{'/'.join(map(str, item['edgeIds']))}"
                for item in edge_only
            )
        except Exception as error:
            reason = f"单件几何生成失败：{error}"
            unavailable.append(dict(id=row["id"], part=row["part"], assembly=row["assembly"],
                                    sourceSha256=row["sourceSha256"], profile=row["profile"],
                                    geometryStatus="UNAVAILABLE", finalFaces=[], reason=reason))
            issues.append(dict(stage="几何解释", id=row["id"], part=row["part"],
                               assembly=row["assembly"], reason=reason))
            continue
        rows.append(facts)
        try:
            directions.append(instance_directions(facts))
        except ValueError as error:
            raise ValueError(f"{row['assembly']}/{row['part']} [{row['id']}] 方向交付失败：{error}") from error
    geometry_path = root / "geometry/实例几何证据.json"
    directions_path = root / "directions/方向候选与实际跨度.json"
    write(geometry_path, dict(batchId=native["batchId"], units="mm", coordinateSpace="GLOBAL", parts=rows, unavailableParts=unavailable, contextParts=assembly_context(batch, rows+unavailable)))
    write(directions_path, dict(batchId=native["batchId"], sourceSha256=digest(geometry_path), parts=directions))
    by_id = {row["partId"]: row for row in directions}
    groups = []
    for name in sorted({row["assembly"] for row in rows}):
        members = [row for row in rows if row["assembly"] == name]
        try:
            group = group_instance_candidates(members, [by_id[row["id"]] for row in members])
            if not group["groups"]:
                raise ValueError("缺少主轴方向候选")
            groups.append(group)
        except Exception as error:
            issues.append(dict(stage="方向分组", assembly=name, reason=str(error)))
    write(root / "groups/构件方向分组.json", dict(batchId=native["batchId"], directionReportSha256=digest(directions_path), assemblies=groups,
        groupIssues=[issue for issue in issues if issue["stage"] == "方向分组"]))
    write(root / "names.json", names)
    write(root / "geometry-issues.json", issues)
    print("Geometry", len(rows), "directions", len(directions), "groups", len(groups), "issues", len(issues), flush=True)


def material_stage(root, offset=0, stride=1):
    from run_frozen_main_material import run
    run(root, root, stride, offset, None)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("stage", choices=("geometry", "material"))
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--stride", type=int, default=1)
    args = parser.parse_args()
    if args.stage == "geometry":
        geometry_stage(args.root)
    else:
        material_stage(args.root, args.offset, args.stride)

