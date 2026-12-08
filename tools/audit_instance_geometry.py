"""Produce final-boundary explanations for the frozen selected instances."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

from run_native_model_representation_audit import value, bolt_group_fact
from zijinhua_tekla.frozen_io import read
from zijinhua_tekla.geometry_facts.hole_sites import bolt_frames
from zijinhua_tekla.geometry_facts.material_boundary import material_support
from zijinhua_tekla.geometry_facts.instance_geometry_facts import face_points
from zijinhua_tekla.geometry_facts.single_part import explain, openings, base_form, separation, fmt


def unpack(field):
    if isinstance(field, dict):
        if "status" in field and "value" in field:
            return unpack(value(field))
        return {key: unpack(item) for key, item in field.items()}
    if isinstance(field, list):
        return [unpack(item) for item in field]
    return field


def extract(batch, audit):
    manifest = read(batch / "manifest.json")
    if audit["manifestSha256"] != sha256((batch / "manifest.json").read_bytes()).hexdigest():
        raise ValueError("Audit and manifest differ")
    hashes = {f["path"]: f["sha256"] for f in manifest["files"]}
    owners = {}
    for assembly in unpack(read(batch / "assemblies.json")):
        for member in [assembly["mainPart"], *assembly["secondaries"]]:
            pid = str(member["id"])
            if pid in owners:
                raise ValueError(f"Duplicate member {pid}")
            owners[pid] = assembly["position"]
    axes, studs = bolt_frames(batch, manifest)
    rows = {}
    for native in audit["parts"]:
        pid = native["partId"]
        path = f"parts/{pid}.json"
        data = (batch / path).read_bytes()
        if sha256(data).hexdigest() != native["sourceSha256"] or hashes[path] != native["sourceSha256"]:
            raise ValueError(f"Source mismatch {pid}")
        record = json.loads(data)
        if record["scopeRole"] != "TARGET" or pid in rows or str(record["partId"]) != pid:
            raise ValueError(f"Invalid instance {pid}")
        e = value(record["evidence"])
        solid = unpack(e["finalSolid"])
        raw = unpack(e["rawSolid"])
        operations = unpack(e["operations"])
        for op in operations:
            geom = op.get("operativeGeometry")
            if geom:
                geom.pop("rawSolid", None)
        groups = [bolt_group_fact(g) for g in value(e["boltGroups"])]
        rows[pid] = dict(assembly=owners[pid], part=native["partPosition"], id=pid,
                         guid=native["guid"], sourceSha256=native["sourceSha256"],
                         material=native["material"], profile=native["profile"],
                         kind=native["runtimeType"], native=native["nativeRepresentation"],
                         frame=unpack(e["coordinateSystem"]), boltGroups=groups,
                         boltAxes={g["id"]:axes[g["id"]] for g in groups if g["id"] in axes},
                         studIds=studs.intersection(g["id"] for g in groups),
                         operations=operations, arcs=native["finalArcEvidence"],
                         faces=solid["faces"], rawFaces=raw["faces"])
    if set(rows) != set(owners) or len(rows) != manifest["counts"]["targetParts"]:
        raise ValueError("Assembly membership mismatch")
    return list(rows.values())


def assembly_context(batch, rows):
    """Publish the owning assembly and global final-face references for neighbour instances."""
    manifest = read(batch/"manifest.json")
    hashes = {f["path"]: f["sha256"] for f in manifest["files"]}
    raw = (batch/"assemblies.json").read_bytes()
    if sha256(raw).hexdigest() != hashes["assemblies.json"]:
        raise ValueError("构件归属摘要不符")
    owners = {}
    assemblies = unpack(json.loads(raw))
    marks = Counter(a["position"] for a in assemblies)
    names = {}
    for a in assemblies:
        aid, mark = str(a["identity"]["id"]), a["position"]
        names[aid] = f"{mark} [{aid}]" if marks[mark]>1 else mark
        for member in [a["mainPart"], *a["secondaries"]]:
            owners[str(member["id"])] = str(a["identity"]["id"])
    for row in rows:
        row["assemblyId"] = owners[row["id"]]
        if marks[row["assembly"]] > 1:
            row["assembly"] = names[row["assemblyId"]]
    context = []
    for ref in manifest["parts"]:
        if ref["scopeRole"] != "CONTEXT":
            continue
        path = ref["path"]
        raw = (batch/path).read_bytes()
        if sha256(raw).hexdigest()!=hashes[path]:
            raise ValueError(f"上下文实体摘要不符 {path}")
        record = json.loads(raw)
        if record["partId"]!=ref["id"] or record["scopeRole"]!="CONTEXT":
            raise ValueError(f"上下文实例不符 {path}")
        e = value(record["evidence"])
        solid = value(e["finalSolid"]) or {}
        assembly = value(e["assembly"]) or {}
        faces = unpack(solid.get("faces")) or []
        context.append(dict(id=str(ref["id"]),guid=value(e["guid"]),assemblyId=str(assembly["id"]) if "id" in assembly else None,
                            boltGroupRecords=value(e["boltGroups"]) or [],sourceSha256=hashes[path],
                            finalFaces=faces, localGeometry=material_support(face_points(faces))))
    return context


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


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch",type=Path)
    parser.add_argument("audit",type=Path)
    parser.add_argument("destination",type=Path)
    args=parser.parse_args()
    result=generate(args.batch,args.audit,args.destination)
    print(dict(Counter(r["assembly"] for r in result)))
    print("Unresolved local features:", [(r["id"],r["notes"]) for r in result if r["notes"]])



