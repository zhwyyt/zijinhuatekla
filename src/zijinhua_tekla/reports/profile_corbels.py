"""Run staged corbel recognition on a frozen batch and write its instance ledger."""
from collections import defaultdict
from fnmatch import fnmatchcase
import json
from pathlib import Path
from hashlib import sha256

from ..geometry_facts.part_relations import SCHEMA
from ..classifiers.profile_corbel_roles import assembly_corbel_roles, prepare_corbel_evidence


def export_profile_corbels(geometry_file, attachments_dir, host_types_file, output_dir, sections_dir=None):
    geometry_raw = Path(geometry_file).read_bytes()
    geometry = json.loads(geometry_raw)
    geometry_hash = sha256(geometry_raw).hexdigest()
    rules = json.loads(Path(host_types_file).read_bytes())
    if not isinstance(rules, dict) or any(v not in ("柱", "梁") for v in rules.values()):
        raise ValueError("宿主配置应为编号匹配规则到柱或梁的映射")
    groups = defaultdict(dict)
    for part in geometry["parts"]:
        group = groups[part["assembly"]]
        if part["id"] in group:
            raise ValueError(f"重复零件实例 {part['id']}")
        group[part["id"]] = part

    unavailable = defaultdict(set)
    for part in geometry.get("unavailableParts", []):
        unavailable[part["assembly"]].add(part["id"])
    results = []
    for name in sorted(groups.keys() | unavailable.keys()):
        parts = groups[name]
        path = Path(attachments_dir)/f"{name}.json"
        if not path.is_file():
            raise ValueError(f"{name} 缺少附件清单，请从同批主材台账重新生成")
        evidence = json.loads(path.read_bytes())
        if evidence.get("relationSchema") != SCHEMA or evidence.get("geometrySha256") != geometry_hash:
            raise ValueError("请从同批几何重新生成构件关系与附件清单")
        pending = evidence.get("pendingParts", {})
        body, other = set(evidence["bodyIds"]), set(evidence["parts"])
        if (evidence["assembly"] != name or evidence["batchId"] != geometry["batchId"]
                or body & other or (body | other) & pending.keys()
                or not unavailable[name].issubset(pending)
                or body | other | set(pending) != parts.keys() | unavailable[name]):
            raise ValueError(f"{name} 的几何和分支快照不匹配")
        types = {kind for pattern, kind in rules.items() if fnmatchcase(name, pattern)}
        kind = types.pop() if len(types) == 1 else None
        if evidence.get("inputState") == "REVIEW":
            if body or other or not pending:
                raise ValueError(f"{name} 待核附件清单与实例不符")
            results.append(dict(assembly=name, hostType=kind, inputState="REVIEW", reason=evidence["reason"],
                                pendingParts=pending, units=[], review=[], materialInstances={}))
            continue
        axis = evidence.get("bodyAxis")
        if sections_dir:
            section_raw = (Path(sections_dir)/f"{name}.json").read_bytes()
            if evidence.get("sectionsSha256") != sha256(section_raw).hexdigest():
                raise ValueError(f"{name} 切片摘要不符或旧附件缺少摘要，请重建同批附件清单")
            sections = json.loads(section_raw)
            if sections["assembly"] != name or sections["batchId"] != geometry["batchId"]:
                raise ValueError(f"{name} 的切片轴与几何快照不匹配")
            axis = sections["primary"]["direction"]
        evidence = prepare_corbel_evidence(evidence, parts, axis)
        result = assembly_corbel_roles(evidence, parts, kind, axis)
        result.update(inputState="PARTIAL" if pending else "READY", pendingParts=pending)
        results.append(result)

    result = dict(batchId=geometry["batchId"], assemblies=results,
                  unitCount=sum(len(r["units"]) for r in results),
                  uniquePartCount=sum(len(r["materialInstances"]) for r in results))
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    (output/"牛腿识别.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False),
                                     encoding="utf8")
    lines = ["# 牛腿与零件角色", "", f"已确认 {result['unitCount']} 个牛腿，{result['uniquePartCount']} 个零件实例。"]
    for r in results:
        lines.extend(["", f"## {r['assembly']}", "", f"牛腿 {len(r['units'])} 个，待核分支 {len(r['review'])} 条。",
                      "", "|类型|支路参照实例|局部截面|轴向跨度 mm|根部依据|", "|---|---|---|---:|---|"])
        if r["pendingParts"]:
            lines.extend(["", r.get("reason") or "部分主材成员待核",
                          *[f"- {pid} {reason}" for pid, reason in r["pendingParts"].items()]])
        for u in r["units"]:
            core = u["core"]
            mark = r["materialInstances"][core]["part"]
            lines.append(f"|{u['type']}|{mark} / {core}|{u['section']}|{u['spanMm']:.2f}|{u['rootState']}|")
        lines.extend([
                      "", "|编号|实例 ID|所属牛腿（主体实例）|单元内角色|待核原因|", "|---|---|---|---|---|"])
        for pid, item in r["materialInstances"].items():
            parents = list(item["unitRoles"])
            cores = "、".join(u.rsplit("/", 1)[1] for u in parents)
            roles = "、".join(dict.fromkeys(item["unitRoles"].values()))
            reason = item.get("memberReview", "")
            lines.append(f"|{item['part']}|{pid}|{cores}|{roles}|{reason}|")
        for pending in r["review"]:
            lines.append(f"\n待核分支 {pending['core']}，{pending['reason']}。")
    (output/"牛腿识别.md").write_text("\n".join(lines)+"\n", encoding="utf8")
    return result
