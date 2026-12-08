"""Recognize beam-side support brackets from one frozen T3 role run."""
import argparse
from collections import defaultdict
from fnmatch import fnmatchcase
from hashlib import sha256
from html import escape
import json
from pathlib import Path

from ..geometry_facts.part_relations import SCHEMA
from ..interpretation.support_brackets import group_supports


def recognize(geometry_file, attachments, roles_file, types_file):
    raw = geometry_file.read_bytes()
    geometry = json.loads(raw)
    checksum = sha256(raw).hexdigest()
    roles = json.loads(roles_file.read_bytes())
    types = json.loads(types_file.read_bytes())
    by_name = defaultdict(dict)
    for part in geometry["parts"]:
        by_name[part["assembly"]][part["id"]] = part
    labels = {row["id"]:row for row in roles["parts"]}
    target = {p["id"] for p in geometry["parts"] + geometry.get("unavailableParts",[])}
    if (roles["batchId"] != geometry["batchId"] or labels.keys() != target
            or len(labels) != len(roles["parts"])):
        raise ValueError("角色清单和几何实例批次不符")
    reserved = {p for unit in roles["corbelUnits"] for p in unit["members"]}
    groups, status = [], {}
    for name,parts in by_name.items():
        kinds = {kind for pattern,kind in types.items() if fnmatchcase(name,pattern)}
        if kinds != {"梁"}:
            status[name] = "非梁或宿主类型待核"
            continue
        if not any(labels[p]["main"] is True for p in parts):
            status[name] = "主材待核"
            continue
        att = json.loads((attachments/(name+".json")).read_bytes())
        expected = {p for p in parts if labels[p]["main"] is not None}
        if (att.get("relationSchema") != SCHEMA or att["batchId"] != geometry["batchId"]
                or att["assembly"] != name or att["geometrySha256"] != checksum
                or set(att["bodyIds"]) != {p for p in parts if labels[p]["main"] is True}
                or set(att["bodyIds"]) | set(att["parts"]) != expected):
            raise ValueError(f"{name} 的附件、角色与单件几何不匹配")
        if "bodySideRelations" not in att:
            status[name] = "缺少相对主材侧面的几何关系，请从同批输入重建"
            continue
        facts = att["bodySideRelations"]
        occupied = reserved | {p for p in parts if labels[p]["role"] != "待核"}
        found = group_supports(name,facts,occupied)
        for g in found:
            g["positions"] = {p:parts[p]["part"] for p in g["roles"]}
        groups.extend(found)
        status[name] = f"已识别 {len(found)} 组"
    return dict(batchId=roles["batchId"],geometrySha256=checksum,assemblies=status,groups=groups)


def review_page(result):
    lines = ['<!doctype html><html lang="zh"><meta charset="utf-8"><title>梁侧承托架</title>',
             '<style>body{font:16px/1.6 system-ui;margin:3% auto;max-width:62rem;padding:0 1rem}'
             'table{border-collapse:collapse;width:100%}th,td{text-align:left;border-bottom:1px solid #ccc;padding:.4rem}</style>',
             '<h1>梁侧承托架</h1>']
    for name,status in result["assemblies"].items():
        lines.append(f'<h2>{escape(name)}</h2><p>{escape(status)}</p>')
        for group in (g for g in result["groups"] if g["assembly"]==name):
            carrier = group["carrier"]
            label = escape(group["positions"][carrier])
            lines.append(f'<h3>{label} · {escape(carrier)}</h3><p>{len(group["supports"])} 道支撑，'
                         f'{len(group["roles"])} 件，主体实例 {escape(group["host"])}</p>'
                         '<table><thead><tr><th>零件编号</th><th>实例 ID</th><th>角色</th></tr></thead><tbody>')
            for pid,role in group["roles"].items():
                lines.append(f'<tr><td>{escape(group["positions"][pid])}</td><td>{escape(pid)}</td><td>{escape(role)}</td></tr>')
            lines.append('</tbody></table><details><summary>逐道支撑的接触面</summary><ol>')
            for path in group["supports"]:
                refs = [' 与 '.join(f'{pid}/{fid}' for pid,fid in zip(w["parts"],w["faces"]))
                        for w in path["witnesses"]]
                lines.append(f'<li>{escape("；".join(refs))}</li>')
            lines.append('</ol></details>')
    return '\n'.join(lines)+'</html>'


def export_support_brackets(geometry, attachments, roles, host_types, out):
    result = recognize(geometry,attachments,roles,host_types)
    out.mkdir(parents=True,exist_ok=True)
    (out/"承托架.json").write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf8")
    (out/"承托架复核.html").write_text(review_page(result),encoding="utf8")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("geometry","attachments","roles","host-types","out"):
        parser.add_argument("--"+option,required=True,type=Path)
    args = parser.parse_args()
    result = export_support_brackets(args.geometry,args.attachments,args.roles,args.host_types,args.out)
    print(f"Brackets={len(result['groups'])} Output={args.out}")


if __name__ == "__main__":
    main()
