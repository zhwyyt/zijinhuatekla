"""Run staged corbel recognition on a frozen batch and write its instance ledger."""
from collections import defaultdict
from fnmatch import fnmatchcase
import json
from pathlib import Path

from ..classifiers.profile_corbel_roles import recognize_assembly_corbels


def export_profile_corbels(geometry_file, attachments_dir, host_types_file, output_dir, sections_dir=None):
    geometry = json.loads(Path(geometry_file).read_bytes())
    rules = json.loads(Path(host_types_file).read_bytes())
    if not isinstance(rules, dict) or any(v not in ("柱", "梁") for v in rules.values()):
        raise ValueError("宿主配置应为编号匹配规则到柱或梁的映射")
    groups = defaultdict(dict)
    for part in geometry["parts"]:
        group = groups[part["assembly"]]
        if part["id"] in group:
            raise ValueError(f"重复零件实例 {part['id']}")
        group[part["id"]] = part

    results = []
    for name, parts in sorted(groups.items()):
        evidence = json.loads((Path(attachments_dir)/f"{name}.json").read_bytes())
        if (evidence["assembly"] != name or evidence["batchId"] != geometry["batchId"]
                or (set(evidence["bodyIds"]) | set(evidence["parts"])) != set(parts)):
            raise ValueError(f"{name} 的几何和分支快照不匹配")
        types = {kind for pattern, kind in rules.items() if fnmatchcase(name, pattern)}
        kind = types.pop() if len(types) == 1 else None
        axis = evidence.get("bodyAxis")
        if sections_dir:
            sections = json.loads((Path(sections_dir)/f"{name}.json").read_bytes())
            if sections["assembly"] != name or sections["batchId"] != geometry["batchId"]:
                raise ValueError(f"{name} 的切片轴与几何快照不匹配")
            axis = sections["primary"]["direction"]
        results.append(recognize_assembly_corbels(evidence, parts, kind, axis))

    result = dict(batchId=geometry["batchId"], assemblies=results,
                  unitCount=sum(len(r["units"]) for r in results),
                  uniquePartCount=sum(len(r["materialInstances"]) for r in results))
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    (output/"牛腿识别.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False),
                                     encoding="utf8")
    lines = ["# 牛腿与零件角色", "", f"共 {result['unitCount']} 个牛腿，{result['uniquePartCount']} 个零件实例。"]
    for r in results:
        lines.extend(["", f"## {r['assembly']}", "", f"牛腿 {len(r['units'])} 个，待核分支 {len(r['review'])} 条。",
                      "", "|类型|支路参照实例|局部截面|轴向跨度 mm|根部依据|", "|---|---|---|---:|---|"])
        for u in r["units"]:
            core = u["core"]
            mark = r["materialInstances"][core]["part"]
            lines.append(f"|{u['type']}|{mark} / {core}|{u['section']}|{u['spanMm']:.2f}|{u['rootState']}|")
        lines.extend([
                      "", "|编号|实例 ID|所属牛腿（主体实例）|单元内角色|", "|---|---|---|---|"])
        for pid, item in r["materialInstances"].items():
            parents = list(item["unitRoles"])
            cores = "、".join(u.rsplit("/", 1)[1] for u in parents)
            roles = "、".join(dict.fromkeys(item["unitRoles"].values()))
            lines.append(f"|{item['part']}|{pid}|{cores}|{roles}|")
        for pending in r["review"]:
            lines.append(f"\n待核分支 {pending['core']}，{pending['reason']}。")
    (output/"牛腿识别.md").write_text("\n".join(lines)+"\n", encoding="utf8")
    return result
