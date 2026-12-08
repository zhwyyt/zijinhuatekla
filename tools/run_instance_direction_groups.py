"""Audit assembly direction groups against the two frozen per-instance reports."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from zijinhua_tekla.classifiers.local_direction_groups import group_instance_candidates


def intervals(pairs):
    return "、".join(f"[{a:.2f}, {b:.2f}]" for a,b in pairs) or "无"


def write_tables(result, folder):
    summary = ["# 三个构件的方向分组", "",
               "窗口为锚方向两侧各 5°。方向向量使用模型全局 XYZ；区间以各构件统一原点投影，单位 mm。组号按投影并集长度排序。", ""]
    for assembly in result["assemblies"]:
        name = assembly["assembly"]
        detail = [f"# {name} 方向组成员", ""]
        summary.extend([f"## {name}", "", f"[成员、区间及空隙]({name}.md)", "",
                        "|组|全局方向 XYZ|候选数|独立零件|区间数|覆盖 mm|总空隙 mm|最大成员夹角|",
                        "|---|---|---:|---:|---:|---:|---:|---:|"])
        for i,g in enumerate(assembly["groups"],1):
            if "curvedPathId" in g:
                detail.extend([f"## 组 {i} 沿弧路径", "", f"实例 {g['curvedPathId']}，沿路径实材覆盖 {g['pathSupportMm']:.2f} mm。", ""])
                summary.append(f"|{i}|沿弧路径|—|1|—|{g['pathSupportMm']:.2f}（沿路径）|—|—|")
                continue
            vector = ", ".join(f"{n:.4f}" for n in g["direction"])
            summary.append(f"|{i}|{vector}|{g['candidateCount']}|{g['parentCount']}|{len(g['coverageIntervals'])}|"
                           f"{g['coverageMm']:.2f}|{g['totalGapMm']:.2f}|{g['maxPairAngleDeg']:.2f}°|")
            detail.extend([f"## 组 {i}", "", f"全局方向 ({vector})。覆盖区间 {intervals(g['coverageIntervals'])} mm。",
                           "", f"空隙 {intervals(g['gaps'])} mm。", "",
                           "|零件编号|实例 ID|局部段|方向依据|与锚偏角|组内投影区间 mm|",
                           "|---|---|---|---|---:|---|"])
            for m in g["members"]:
                detail.append(f"|{m['position']}|{m['parentPartId']}|{m['regionId']}|{m['source']}|"
                              f"{m['anchorAngleDeg']:.2f}°|{intervals([m['interval']])}|")
            detail.append("")
        detail.extend(["## 其他方向证据", "", "|零件编号|实例 ID|仅约束板面的区域数|曲段或圆角数|",
                       "|---|---|---:|---:|"])
        for r in assembly["parts"]:
            if r["curveCount"] or r["planeOnlyRegions"]:
                detail.append(f"|{r['position']}|{r['partId']}|{len(r['planeOnlyRegions'])}|{r['curveCount']}|")
        (folder/f"{name}.md").write_text("\n".join(detail), encoding="utf8")
        summary.append("")
    (folder/"方向分组总览.md").write_text("\n".join(summary),encoding="utf8")


def run(geometry_file, direction_file, output):
    raw = geometry_file.read_bytes()
    geometry = json.loads(raw)
    direction_bytes = direction_file.read_bytes()
    directions = json.loads(direction_bytes)
    if sha256(raw).hexdigest() != directions["sourceSha256"] or geometry["batchId"] != directions["batchId"]:
        raise ValueError("Directions were measured on different source geometry")
    names = {r["assembly"] for r in geometry["parts"]}
    if names != {r["assembly"] for r in directions["parts"]}:
        raise ValueError("Assembly membership differs")
    results = []
    for name in sorted(names):
        parts = [r for r in geometry["parts"] if r["assembly"] == name]
        rows = [r for r in directions["parts"] if r["assembly"] == name]
        assembly = group_instance_candidates(parts, rows)
        expected = {f"{reg['regionId']}/{i}" for r in rows for reg in r["regions"]
                    for i,_ in enumerate(reg["candidates"],1)}
        actual = [cid for g in assembly["groups"] for cid in g["candidateIds"]]
        if set(actual) != expected or len(actual) != len(expected):
            raise ValueError("Missing or duplicate candidate")
        for group in assembly["groups"]:
            if "curvedPathId" in group:
                continue
            if abs(group["coverageMm"]+group["totalGapMm"]-group["envelopeSpanMm"])>1e-6:
                raise ValueError("Coverage does not reconcile")
        results.append(assembly)
    result=dict(batchId=geometry["batchId"],directionReportSha256=sha256(direction_bytes).hexdigest(),assemblies=results)
    output.mkdir(parents=True,exist_ok=True)
    (output/"构件方向分组.json").write_text(json.dumps(result,ensure_ascii=False,allow_nan=False),encoding="utf8")
    write_tables(result, output)
    for a in results:
        print(a["assembly"],len(a["parts"]),a["candidateCount"],len(a["groups"]))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("geometry",type=Path)
    parser.add_argument("directions",type=Path)
    parser.add_argument("output",type=Path)
    args=parser.parse_args()
    run(args.geometry,args.directions,args.output)
