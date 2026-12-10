"""Manually labelled benchmark sets: freeze an annotated workbook, then score any run of the same batch.

    python tools/regression/benchmark.py freeze <annotated xlsx> <truth json>
    python tools/regression/benchmark.py score <truth json> <batch run dir> [--detail <field>]

The truth keeps one label per instance and per assembly. Synonyms agreed with the user are folded
into one name on both sides, so a score counts real disagreements, not wording.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/"src"))
from zijinhua_tekla.frozen_io import read  # noqa: E402
from zijinhua_tekla.t3 import layout  # noqa: E402

# User decisions of 2026-12-09 and later (docs/verification/2026-12-09-benchmark-xuhui-t2.md).
SYNONYMS = {"发现场对夹板": "对接夹板", "发现场对接夹板": "对接夹板", "柱内隔板": "横向内隔板",
            "箱体外壁": "箱型柱壁", "臂端翼缘": "十字柱端部翼缘", "十字芯板": "十字柱柱身",
            "H 形": "H型", "箱形": "箱型", "开孔附加板": "开孔加强板"}
MAIN_ROLES = {"十字柱柱身", "十字柱端部翼缘", "箱型柱壁", "腹板", "上翼缘", "下翼缘", "整体型材段", "主体板", "分段主体板"}
STATE = {"MAIN": "主材", "OUTSIDE_BODY": "主体之外", "REVIEW": "待核"}
PART_FIELDS = ("state", "role", "shape", "holes", "bevel")
ASSEMBLY_FIELDS = ("section", "form", "axis", "bends", "corbels")


def name(value):
    return SYNONYMS.get(value, value) if isinstance(value, str) else value


def freeze(sheet_path, out, corrections=None):
    from openpyxl import load_workbook
    book = load_workbook(sheet_path, data_only=True)

    def rows(title):
        ws = book[title]
        header = [c.value for c in ws[1]]
        return [dict(zip(header, r)) for r in ws.iter_rows(min_row=2, values_only=True)]

    def pick(row, field):
        manual = row.get("人工" + field)
        return manual if manual not in (None, "") else row.get("自动" + field)

    parts = {}
    for r in rows("零件"):
        role = name(pick(r, "零件角色"))
        state = pick(r, "主材状态")
        # Every instance received a role; an automatic REVIEW whose role is not a main-material
        # role was confirmed to lie outside the body.
        if state == "待核" and role not in MAIN_ROLES:
            state = "主体之外"
        shape = pick(r, "外形")
        if isinstance(shape, str) and "（" in shape:
            shape = shape.split("（")[0]          # "异形（主要是厚度不一样）": the note is not the label
        parts[str(r["实例ID"])] = dict(assembly=r["构件"], position=r["零件编号"], state=state, role=role,
                                       shape=shape, holes=pick(r, "孔"), bevel=pick(r, "剖口"))
    assemblies = {}
    for r in rows("构件"):
        bends = pick(r, "折点数")
        assemblies[r["构件"]] = dict(section=name(pick(r, "截面")), form=pick(r, "主材形态"), axis=pick(r, "轴线"),
                                     bends=None if bends in (None, "") else int(bends),
                                     corbels=int(r["人工牛腿数"] or 0))
    applied = []
    if corrections:
        for pid, fix in json.loads(Path(corrections).read_text("utf-8"))["parts"].items():
            parts[pid].update({k: v for k, v in fix.items() if k != "source"})
            applied.append(dict(id=pid, **fix))
    truth = dict(source=str(sheet_path), corrections=applied, synonyms=SYNONYMS, assemblies=assemblies, parts=parts)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(truth, ensure_ascii=False, indent=1), encoding="utf-8")
    return len(assemblies), len(parts)


def automatic(root):
    roles = read(root/"roles/零件角色.json")
    features = read(root/layout.FEATURES)["features"]
    ledgers = {p["partId"]: p for f in (root/layout.LEDGERS).glob("*.json") for p in read(f)["parts"]}
    parts = {}
    for p in roles["parts"]:
        ledger, feature = ledgers.get(p["id"], {}), features.get(p["id"], {})
        parts[p["id"]] = dict(state=STATE.get(ledger.get("state"), ledger.get("state")), role=name(p["role"]),
                              shape=feature.get("shape"), holes=feature.get("holes"), bevel=feature.get("bevel"))
    units = Counter(u.get("assembly") or u["unitId"].split("/")[0] for u in roles.get("corbelUnits", []))
    assemblies = {}
    for label, s in read(root/"构件试跑汇总.json").items():
        form = s.get("bodyForm") or {}
        axis = form.get("axis") or {}
        assemblies[label] = dict(section=name(s["section"]), form=form.get("form"), axis=axis.get("shape"),
                                 bends=axis.get("bendCount"), corbels=units[label] + units[s["id"]])
    return assemblies, parts


def score(truth_path, root, detail=None):
    truth = json.loads(Path(truth_path).read_text("utf-8"))
    # Synonyms agreed after a truth file was frozen apply to it as well.
    for row in [*truth["parts"].values(), *truth["assemblies"].values()]:
        row.update({k: name(v) for k, v in row.items() if k in ("role", "section")})
    assemblies, parts = automatic(root)
    print(f"{'字段':8}{'一致':>8}{'总数':>6}")
    for field in PART_FIELDS:
        pairs = [(t[field], parts.get(pid, {}).get(field)) for pid, t in truth["parts"].items()]
        print(f"{'零件.'+field:10}{sum(a == b for a, b in pairs):6}{len(pairs):6}")
    for field in ASSEMBLY_FIELDS:
        pairs = [(t[field], assemblies.get(a, {}).get(field)) for a, t in truth["assemblies"].items()]
        print(f"{'构件.'+field:10}{sum(a == b for a, b in pairs):6}{len(pairs):6}")
    if detail in PART_FIELDS:
        wrong = Counter((t[detail], parts.get(pid, {}).get(detail)) for pid, t in truth["parts"].items()
                        if t[detail] != parts.get(pid, {}).get(detail))
        print(f"\n{detail} 不一致（人工 <- 自动）：")
        for (want, got), n in wrong.most_common():
            print(f"  {want!s:12} <- {got!s:12} {n}")
    elif detail in ASSEMBLY_FIELDS:
        print(f"\n{detail}：")
        for a, t in truth["assemblies"].items():
            got = assemblies.get(a, {}).get(detail)
            print(f"  {a:12} 人工 {t[detail]!s:20} 自动 {got!s:20} {'' if got == t[detail] else '×'}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    f = sub.add_parser("freeze")
    f.add_argument("sheet", type=Path)
    f.add_argument("out", type=Path)
    f.add_argument("--corrections", type=Path, help="user confirmations applied over the workbook")
    s = sub.add_parser("score")
    s.add_argument("truth", type=Path)
    s.add_argument("root", type=Path)
    s.add_argument("--detail")
    args = parser.parse_args()
    if args.command == "freeze":
        print(freeze(args.sheet, args.out, args.corrections))
    else:
        score(args.truth, args.root, args.detail)
