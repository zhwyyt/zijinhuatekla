"""Write a manual-annotation workbook for one finished T3 batch run.

Each row carries the automatic result next to empty "人工" columns, so a reviewed copy can later
be compared field by field with any rerun of the same batch.

    python tools/regression/annotation_sheet.py <batch run dir> [--out <xlsx>]
"""
import argparse
from pathlib import Path
import sys

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/"src"))
from zijinhua_tekla.frozen_io import read  # noqa: E402
from zijinhua_tekla.t3 import layout  # noqa: E402

STATE = {"MAIN": "主材", "OUTSIDE_BODY": "主体之外", "REVIEW": "待核"}
MANUAL = PatternFill("solid", fgColor="FFF2CC")


def evidence_note(evidence):
    if not evidence:
        return ""
    if evidence.get("reason"):
        return evidence["reason"]
    if evidence.get("competing"):
        return "竞争：" + "、".join(evidence["competing"])
    hosts = evidence.get("hosts")
    return "宿主 " + "、".join(map(str, hosts)) if hosts else ""


def sheet(book, title, header, manual, rows, choices=None):
    ws = book.create_sheet(title)
    ws.append(header)
    for row in rows:
        ws.append(row)
    for cell in ws[1]:
        cell.font = Font(bold=True)
        if cell.value in manual:
            cell.fill = MANUAL
    for column in manual:
        index = header.index(column) + 1
        for (cell,) in ws.iter_rows(min_row=2, min_col=index, max_col=index):
            cell.fill = MANUAL
        if choices and column in choices:
            check = DataValidation(type="list", formula1='"' + ",".join(choices[column]) + '"', allow_blank=True)
            ws.add_data_validation(check)
            letter = ws.cell(row=1, column=index).column_letter
            check.add(f"{letter}2:{letter}{max(2, ws.max_row)}")
    ws.freeze_panes = "D2"
    ws.auto_filter.ref = ws.dimensions
    for column in ws.columns:
        width = max(len(str(c.value or "")) for c in column)
        ws.column_dimensions[column[0].column_letter].width = min(48, max(8, width * 1.6))
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(vertical="top")
    return ws


def build(root, out):
    summary = read(root/"构件试跑汇总.json")
    features = read(root/layout.FEATURES)["features"]
    roles = {p["id"]: p for p in read(root/"roles/零件角色.json")["parts"]}
    ledgers = {f.stem: {p["partId"]: p for p in read(f)["parts"]} for f in (root/layout.LEDGERS).glob("*.json")}
    corbels = read(root/"roles/零件角色.json").get("corbelUnits", [])
    book = Workbook()
    book.remove(book.active)

    assemblies = []
    for label, s in summary.items():
        form = s.get("bodyForm") or {}
        axis = form.get("axis") or {}
        # Built-up branch units carry the assembly only in their id, as in benchmark.py.
        units = [u for u in corbels if (u.get("assembly") or u["unitId"].split("/")[0]) in (label, s["id"])]
        assemblies.append([label, s["id"], s["type"], s["section"], form.get("form"), axis.get("shape"),
                           axis.get("bendCount"), s["main"], s["outside"], s["pending"], len(units),
                           s.get("reason") or s.get("competition") or "", "", "", "", "", "", ""])
    sheet(book, "构件",
          ["构件", "构件ID", "自动类型", "自动截面", "自动主材形态", "自动轴线", "自动折点数", "主材件数", "主体之外件数",
           "待核件数", "自动牛腿数", "自动说明", "人工截面", "人工主材形态", "人工轴线", "人工折点数", "人工牛腿数", "备注"],
          ["人工截面", "人工主材形态", "人工轴线", "人工折点数", "人工牛腿数", "备注"], assemblies)

    parts = []
    for pid, role in sorted(roles.items(), key=lambda item: (item[1]["assembly"], item[1]["position"], item[0])):
        ledger = ledgers.get(role["assembly"], {}).get(pid, {})
        feature = features.get(pid, {})
        parts.append([role["assembly"], role["position"], pid, ledger.get("profile", ""),
                      STATE.get(ledger.get("state"), ledger.get("state") or ""), ledger.get("role") or "",
                      role["role"], evidence_note(role.get("evidence")),
                      feature.get("form", ""), feature.get("shape", ""), feature.get("holes", ""), feature.get("bevel", ""),
                      "", "", "", "", "", "", ""])
    sheet(book, "零件",
          ["构件", "零件编号", "实例ID", "规格", "自动主材状态", "自动主材角色", "自动零件角色", "自动角色依据",
           "自动形态", "自动外形", "自动孔", "自动剖口",
           "人工主材状态", "人工零件角色", "人工外形", "人工孔", "人工剖口", "人工确认", "备注"],
          ["人工主材状态", "人工零件角色", "人工外形", "人工孔", "人工剖口", "人工确认", "备注"], parts,
          choices={"人工主材状态": ["主材", "主体之外"], "人工剖口": ["无剖口", "有剖口"],
                   "人工外形": ["方块", "异形"], "人工确认": ["自动正确", "已改"]})
    book.save(out)
    return len(assemblies), len(parts)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("root", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    out = args.out or args.root/"基准标注表.xlsx"
    if out.exists():
        raise SystemExit(f"{out} 已存在，不覆盖")
    print(build(args.root, out), out)
