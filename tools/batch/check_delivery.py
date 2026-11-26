import json
import re
from collections import Counter, defaultdict
from pathlib import Path
import sys
from openpyxl import load_workbook

root = Path(sys.argv[1]).resolve()
page = root / "构件主材与零件特征复核.html"
data = json.loads(re.search(r'<script type="application/json" id="source">(.*?)</script>',page.read_text(encoding="utf8"),re.S).group(1))
manifest=json.loads((root/"batch/manifest.json").read_bytes())
selection=json.loads((root/"selection/manifest.json").read_bytes())
targets = {str(p["id"]) for p in manifest["parts"] if p["scopeRole"] == "TARGET"}
assemblies = data["assemblyResults"]
assert data["batch"] == manifest["batchId"] and selection["model"] == manifest["model"]
assert {a["id"] for a in assemblies.values()} == set(map(str,selection["rootAssemblyIds"]))
expected={}
for p in data["parts"]:
    f=p["features"]
    assert p["id"] not in expected
    expected[p["id"]]=(p["assembly"],p["mark"],p["id"],dict(MAIN="是",OUTSIDE_BODY="否",REVIEW="待复核")[p["state"]],f["shape"],f["holes"],f["form"],p["profile"],f["bevel"],f["bevelReason"],p["role"] or "",p["reason"] or "",assemblies[p["assembly"]]["type"])
assert expected.keys() == targets
book = load_workbook(root/"构件主材与零件特征复核.xlsx",read_only=True,data_only=True)
rows = list(book["零件特征"].iter_rows(min_row=3,values_only=True))
assert len(rows) == len(targets)
assert {str(r[2]):tuple(x if x is not None else "" for x in r) for r in rows} == expected
overview = list(book["构件总览"].iter_rows(min_row=2,values_only=True))
assert len(overview)==len(assemblies)
for name,identity,kind,section,main,outside,pending,previous,reason,competition in overview:
    assert [identity,kind,section,main,outside,pending,previous,reason or "",competition or ""] == [assemblies[name][k] for k in ("id","type","section","main","outside","pending","previous","reason","competition")]
print("Checked",len(expected),"individual rows and",len(overview),"assemblies")
groups = defaultdict(Counter)
for a in assemblies.values():
    c=groups[a["type"]]
    c.update(assemblies=1,withMain=int(bool(a["main"])),main=a["main"],outside=a["outside"],pending=a["pending"],partial=int(bool(a["main"] and a["pending"])))
print(dict(groups))
print("Bevel",Counter(p["features"]["bevel"] for p in data["parts"]))
print("Review reasons (assemblies)", Counter(a["reason"][:55] for a in assemblies.values() if not a["main"]).most_common(8))
print("Fully pending examples", [(k,v["reason"][:65]) for k,v in assemblies.items() if not v["main"]][:12])
