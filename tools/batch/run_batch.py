import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from audit_instance_geometry import explain, extract, unpack
from run_candidate_sections import sections
from run_native_model_representation_audit import run as audit_native
from run_section_main_material import run as identify_material
from run_spatial_axis_trial import run as identify_axes
from zijinhua_tekla.classifiers.instance_directions import instance_directions
from zijinhua_tekla.classifiers.local_direction_groups import group_instance_candidates
from zijinhua_tekla.classifiers.native_section_trial import prepare_part


def read(path):
    return json.loads(path.read_bytes())


def write(path, payload):
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")), encoding="utf-8")


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def geometry_stage(root):
    batch = root / "batch"
    manifest = read(batch / "manifest.json")
    selection = read(root / "selection/manifest.json")
    assert set(manifest["rootAssemblyIds"]) == set(selection["rootAssemblyIds"])
    assert manifest["model"] == selection["model"]
    assert manifest["selectionUnchanged"] and manifest["workPlaneRestored"]
    import run_native_model_representation_audit as native_reader
    original = native_reader.summarize_part
    def from_cache(record, checksum):
        path = root / "native-cache" / (str(record["partId"]) + ".json")
        if path.is_file():
            row = read(path)
            if row["sourceSha256"] == checksum and row["partId"] == str(record["partId"]):
                return row
        return original(record, checksum)
    native_reader.summarize_part = from_cache
    native = audit_native(batch)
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
    rows, directions, issues = [], [], []
    for row in extract(batch, native):
        row["assembly"] = names[f"part:{row['id']}"]
        unresolved = row["arcs"]["unresolved"]
        edge_only = [item for item in unresolved if not item.get("faceIds")]
        row["arcs"] = dict(row["arcs"], unresolved=[item for item in unresolved if item.get("faceIds")])
        try:
            facts = explain(row)
            facts["notes"].extend(
                f"局部圆弧邻接待核 {item['reason']}：{'/'.join(map(str, item['edgeIds']))}"
                for item in edge_only
            )
        except Exception as error:
            issues.append(dict(stage="几何解释", id=row["id"], part=row["part"], assembly=row["assembly"], reason=str(error)))
            continue
        rows.append(facts)
        try:
            directions.append(instance_directions(facts))
        except Exception as error:
            issues.append(dict(stage="方向解释", id=row["id"], part=row["part"], assembly=row["assembly"], reason=str(error)))
    geometry_path = root / "geometry/实例几何证据.json"
    directions_path = root / "directions/方向候选与实际跨度.json"
    write(geometry_path, dict(batchId=native["batchId"], units="mm", coordinateSpace="GLOBAL", parts=rows))
    write(directions_path, dict(batchId=native["batchId"], sourceSha256=digest(geometry_path), parts=directions))
    by_id = {row["partId"]: row for row in directions}
    groups = []
    for name in sorted({row["assembly"] for row in rows}):
        members = [row for row in rows if row["assembly"] == name]
        if any(row["id"] not in by_id for row in members) or any(
            issue["assembly"] == name for issue in issues
        ):
            continue
        try:
            group = group_instance_candidates(members, [by_id[row["id"]] for row in members])
            if not group["groups"]:
                raise ValueError("缺少主轴方向候选")
            groups.append(group)
        except Exception as error:
            issues.append(dict(stage="方向分组", assembly=name, reason=str(error)))
    write(root / "groups/构件方向分组.json", dict(batchId=native["batchId"], directionReportSha256=digest(directions_path), assemblies=groups))
    write(root / "names.json", names)
    write(root / "geometry-issues.json", issues)
    print("Geometry", len(rows), "directions", len(directions), "groups", len(groups), "issues", len(issues), flush=True)


def plate_span(ledger):
    previous, total = None, 0.0
    for frame in ledger["frames"]:
        current = (frame["scan"], frame["stationMm"]) if any(v != "整体型材段" for v in frame["roles"].values()) else None
        if previous and current and previous[0] == current[0]:
            total += current[1] - previous[1]
        previous = current
    return total


def load_shells(batch, record, batch_id):
    parts, hashes = [], {}
    for member in [record["mainPart"], *record["secondaries"]]:
        part_id = str(member["id"])
        path = f"parts/{part_id}.json"
        raw = (batch / path).read_bytes()
        data = json.loads(raw)
        if str(data["partId"]) != part_id or data["scopeRole"] != "TARGET":
            raise ValueError(f"目标零件实例不符 {part_id}")
        parts.append(prepare_part(part_id, data["evidence"]))
        hashes[path] = sha256(raw).hexdigest()
    return dict(batchId=batch_id, parts=parts, digests=hashes)


def material_stage(root, offset=0, stride=1):
    batch = root / "batch"
    geo_path = root / "geometry/实例几何证据.json"
    directions_path = root / "directions/方向候选与实际跨度.json"
    candidate_path = root / "candidates.json"
    if not candidate_path.exists():
        if stride != 1:
            raise ValueError("并行切片需要同批次的主轴候选")
        identify_axes(SimpleNamespace(batch=batch, interface=root / "interfaces", geometry=geo_path,
                                      directions=directions_path, groups=root / "groups/构件方向分组.json",
                                      output=candidate_path))
    geometry = read(geo_path)
    directions = read(directions_path)
    spatial = read(candidate_path)
    names = read(root / "names.json")
    issues = read(root / "geometry-issues.json")
    candidates = {r["assembly"]: r for r in spatial["assemblies"]}
    assembly_ids = {name: key for key, name in names.items() if not key.startswith("part:")}
    records = {str(p["identity"]["id"]): p for p in unpack(read(batch / "assemblies.json"))}
    candidate_hash = digest(candidate_path)
    run_dir = root / "_material_inputs" / f"{stride}-{offset}"
    for number, (name, identity) in enumerate(sorted(assembly_ids.items()), 1):
        if (number - 1) % stride != offset:
            continue
        lookup = {p["id"]: p for p in geometry["parts"] if p["assembly"] == name}
        if not lookup:
            continue
        ledger_file = root / "ledgers" / f"{name}.json"
        if ledger_file.exists():
            try:
                existing = read(ledger_file)
            except (ValueError, OSError):
                existing = {}
            if (existing.get("batchId") == spatial["batchId"] and existing.get("assembly") == name
                    and {p["partId"] for p in existing["parts"]} == lookup.keys()):
                continue
        try:
            if name not in candidates:
                raise ValueError("方向分组未能确认")
            record = records[identity]
            if record["subAssemblies"]:
                raise ValueError("嵌套装配需单独解释主材边界")
            assembly = load_shells(batch, record, geometry["batchId"])
            bad = {r["partId"]: r["reason"] for r in assembly["parts"] if r["state"] != "PLANAR_SHELL_READY"}
            if bad:
                raise ValueError(f"最终实体未达到切片条件 {bad}")
            local_geo, local_dir, local_axes = (run_dir / filename for filename in ("geometry.json", "directions.json", "axes.json"))
            write(local_geo, dict(geometry, parts=list(lookup.values())))
            write(local_dir, dict(directions, sourceSha256=digest(local_geo),
                                  parts=[r for r in directions["parts"] if r["assembly"] == name]))
            write(local_axes, dict(spatial, assemblies=[candidates[name]]))
            section_data = sections(assembly, candidates[name], lookup)
            section_path = root / "sections" / f"{name}.json"
            write(section_path, dict(assembly=name, batchId=spatial["batchId"], candidateSha256=candidate_hash, **section_data))
            local_section = run_dir / "sections.json"
            write(local_section, dict(assembly=name, batchId=spatial["batchId"], candidateSha256=digest(local_axes), **section_data))
            trials = {}
            for system in ("H", "BOX", "PROFILE"):
                output = root / "trials" / system
                identify_material(SimpleNamespace(geometry=local_geo, directions=local_dir, candidates=local_axes,
                                                    section=local_section, output=output, system=system))
                trials[system] = read(output / f"{name}.json")
            ranked = sorted(("H", "BOX"), key=lambda system: -plate_span(trials[system]))
            first, second = (plate_span(trials[system]) for system in ranked)
            system = ranked[0] if first > .1 else "PROFILE"
            if first > .1 and first - second <= .1:
                comparable = [
                    (set(box_frame["roles"]), set(h_frame["roles"]))
                    for box_frame, h_frame in zip(trials["BOX"]["frames"], trials["H"]["frames"])
                    if box_frame["roles"] and h_frame["roles"]
                    and "整体型材段" not in box_frame["roles"].values()
                    and "整体型材段" not in h_frame["roles"].values()
                ]
                if not comparable or not all(h_parts < box_parts for box_parts, h_parts in comparable):
                    raise ValueError("H 与箱形截面跨站证据相当")
                system = "BOX"
            ledger = trials[system]
            if not any(r["state"] == "MAIN" for r in ledger["parts"]):
                raise ValueError("未取得稳定的主体截面")
        except Exception as error:
            issues.append(dict(stage="主材", assembly=name, reason=str(error)))
            ledger = dict(assembly=name, batchId=spatial["batchId"], system="主体待核", frames=[], parts=[
                dict(partId=p["id"], position=p["part"], profile=p["native"]["profile"],
                     state="REVIEW", role=None, hits=[], reason=str(error)) for p in lookup.values()
            ])
        write(ledger_file, ledger)
        print(number, name, ledger["system"], dict(Counter(p["state"] for p in ledger["parts"])), flush=True)
    write(root / f"issues-{stride}-{offset}.json", issues)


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

