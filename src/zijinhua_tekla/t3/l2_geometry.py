"""L2: single-part geometry facts for every target instance of a frozen batch.

`geometry_stage` is the formal batch stage (L2 facts, then per-instance directions and
per-assembly direction groups for L6). `generate` is the older stand-alone writer used by
regression replays and the audit CLI.
"""
import argparse
from collections import Counter
import json
from pathlib import Path

from ..frozen_io import digest, read, write
from ..geometry_facts.directions import group_instance_candidates
from ..geometry_facts.single_part import explain, fmt
from ..interpretation.instance_directions import instance_directions
from .l1_source import assembly_context, extract, run as audit_native, summarize_part, unpack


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


def generate(batch, native_path, destination):
    audit=read(native_path)
    inputs=list(extract(batch,audit))
    context=assembly_context(batch,inputs)
    records=[dict(explain(row),assemblyId=row["assemblyId"]) for row in inputs]
    rows=[r for r in records if r.get("geometryStatus") != "UNAVAILABLE"]
    unavailable=[r for r in records if r.get("geometryStatus") == "UNAVAILABLE"]
    destination.mkdir(parents=True, exist_ok=True)
    details=destination/"实例几何证据.json"
    details.write_text(json.dumps(dict(batchId=audit["batchId"],units="mm",coordinateSpace="GLOBAL",
                                      parts=rows, unavailableParts=unavailable, contextParts=context),ensure_ascii=False,separators=(",",":"),allow_nan=False),encoding="utf8")
    lines=["# T3 三个构件逐实例几何说明","",
           "按零件编号或实例 ID 搜索。尺寸单位为 mm。主体栏中的路径和轮廓参数来自原生建模，成品范围取自最终实体。",
           "最大面一栏给出该面外边界，弧面离散时点数包含弧上采样点。包围尺寸依零件局部 X、Y、Z 排列。面号在同一实例内有效。",
           "螺栓孔按组的目标实例和孔位记录列出。一个组内孔位记录代表一条来源证据，跨组重合及与实体通孔重合时不能相加计算加工孔数。",
           "详细证据含每个最终面的法向、每个边环的原始顶点、通孔两侧中心、圆弧起止边和原生轮廓控制点。",""]
    for assembly in sorted({r["assembly"] for r in rows}):
        members=sorted([r for r in rows if r["assembly"]==assembly],key=lambda r:(r["part"],r["id"]))
        lines.extend([f"## {assembly} · {len(members)} 件","","| 零件编号 | 实例 ID | 主体形状 | 实体包围尺寸及最大面 | 局部特征 |","|---|---|---|---|---|"])
        for r in members:
            extent=" × ".join(fmt(v) for v in r["spanMm"])
            measured = r["geometryFeatures"]
            cuts = measured["thicknessCuts"]
            dimensions = [f"{c['faceId']} 厚度方向斜切（切深 {fmt(c['depthMm'])}、退让 {fmt(c['setbackMm'])}、剩余 "
                          + (fmt(c["landMm"])+" mm）" if c["landMm"] is not None else "待核）")
                          for c in cuts["faces"]]
            feature = "；".join([measured["form"], measured["shape"], *dimensions,
                                *("切割截面待核 "+p for p in cuts["unresolved"]), *r["features"], *r["notes"]])
            lines.append(f"| {r['part']} | {r['id']} | {r['family']}，{r['base']} | {extent}，{r['largestFace']} {r['outline']} | {feature} |")
        lines.append("")
    lines.extend(["## 局部材料测量", "",
                  "| 实例 / 零件 | 局部段 | 实体宽面 | 实测厚度 mm | 面内跨度 mm | 证据状态 |",
                  "|---|---|---|---:|---|---|"])
    for row in rows:
        for r in row["localGeometry"]["regions"]:
            if "status" in r:
                t = r.get("thicknessMm")
                spans = " / ".join(fmt(c["spanMm"]) for c in r["candidates"])
                lines.append(f"| {row['id']} / {row['part']} | {r['regionId']} | "
                             f"{', '.join(r.get('broadFaceIds', []))} | {fmt(t) if t is not None else '待核'} | "
                             f"{spans} | {r.get('reason', r['status'])} |")
    for r in unavailable:
        lines.append(f"| {r['id']} / {r['part']} | | | | | {r['reason']} |")
    (destination/"逐件几何说明.md").write_text("\n".join(lines),encoding="utf8")
    return rows


def main(argv=None):
    parser=argparse.ArgumentParser(description="Produce final-boundary explanations for the frozen selected instances.")
    parser.add_argument("batch",type=Path)
    parser.add_argument("audit",type=Path)
    parser.add_argument("destination",type=Path)
    args=parser.parse_args(argv)
    result=generate(args.batch,args.audit,args.destination)
    print(dict(Counter(r["assembly"] for r in result)))
    print("Unresolved local features:", [(r["id"],r["notes"]) for r in result if r["notes"]])
