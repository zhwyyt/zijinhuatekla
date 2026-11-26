import gzip
import json
import re
from collections import Counter
from pathlib import Path
from hashlib import sha256
import sys

from run_batch import read, write, digest, unpack
from publish_review import empty_solids
from zijinhua_tekla.reports import main_material_review as review

root = Path(sys.argv[1]).resolve()
manifest = read(root / "batch/manifest.json")
names = read(root / "names.json")
cache = read(root / "features.json")
geometry = root / "geometry/实例几何证据.json"
targets = {str(p["id"]) for p in manifest["parts"] if p["scopeRole"] == "TARGET"}
assert digest(geometry) == cache["geometrySha256"] and set(cache["features"]) == targets
assemblies = unpack(read(root / "batch/assemblies.json"))
duplicates = Counter(a["position"] for a in assemblies)
business = {"3GZ":"柱","3HXZ":"柱","4GL":"梁","4GKL":"梁","4HXL":"梁"}
systems = {"H":"H 形","BOX":"箱形","PROFILE":"整体型材"}
summaries, display = {}, {}
missing = empty_solids(root)
for a in assemblies:
    identity, mark = str(a["identity"]["id"]), a["position"]
    key = names[identity]
    label = mark if mark and duplicates[mark] == 1 else f"{mark} [{identity}]"
    display[key] = label
    prefix = a["numbering"]["prefix"].upper()
    family = prefix.removeprefix("T3-").strip("-")
    kind = "埋件" if "MJ" in family else "隅撑" if "YC" in family else business[family]
    ledger = read(root/"ledgers"/(key+".json"))
    assert ledger["batchId"] == manifest["batchId"] and ledger["assembly"] == key
    members = {str(p["id"]) for p in [a["mainPart"], *a["secondaries"]]}
    absent = members & missing.keys()
    assert {p["partId"] for p in ledger["parts"]} == members - absent
    states = Counter(p["state"] for p in ledger["parts"])
    states["REVIEW"] += len(absent)
    evidence = read(root/"audit"/(key+".json"))
    if absent:
        assert not states["MAIN"]
        evidence["reason"] = "目标件 "+ "、".join(missing[i]["partPosition"] for i in sorted(absent))+" 的最终实体无面，缺少完整构件截面。"
    warning = ""
    if states["MAIN"]:
        files = root/"evidence"/key
        section = gzip.decompress((files/"slice.json.gz").read_bytes())
        axis = gzip.decompress((files/"axis.json.gz").read_bytes())
        assert sha256(section).hexdigest() == ledger["sectionsSha256"]
        assert json.loads(section)["candidateSha256"] == sha256(axis).hexdigest()
        trials = next(g["trials"] for g in evidence["axes"] if g["group"] == ledger["axisGroup"])
        competitors = {frozenset(t["members"]) for t in trials if t["length"] > .1}
        if any(x-y and y-x for x in competitors for y in competitors):
            warning = "本方向存在成员不同的主体候选，请对照三维复核。"
    summaries[label] = dict(id=identity, prefix=prefix, type=kind, section=systems.get(ledger["system"],ledger["system"]),
                            main=states["MAIN"],outside=states["OUTSIDE_BODY"],pending=states["REVIEW"],
                            previous=None,reason=evidence["reason"] if not states["MAIN"] else "",competition=warning)
assert len(summaries) == len(assemblies)
write(root/"构件试跑汇总.json",summaries)
original = review.write_review_page
def render(payload, path):
    assert payload["batch"] == manifest["batchId"] and set(payload["systems"]) == set(display)
    assert {p["id"] for p in payload["parts"]} == targets - missing.keys()
    for pid,m in missing.items():
        payload["parts"].append(dict(assembly=names["part:"+pid],id=pid,mark=m["partPosition"],state="REVIEW",
            features=cache["features"][pid],role=None,reason="Tekla 最终实体返回零个面，当前实例无三维实体可显示。",
            profile=m["profile"],scans=[],vertices=[],faces=[]))
    for p in payload["parts"]:
        assert names["part:"+p["id"]] == p["assembly"]
        p["assembly"] = display[p["assembly"]]
    for field in ("systems", "bodySegments"):
        payload[field] = {display[k]: v for k,v in payload[field].items()}
    count = original(dict(payload,assemblyResults=summaries),path)
    html = path.read_text(encoding="utf8")
    draw = '  const box=overview?all:focus,'
    assert html.count(draw)==1
    html=html.replace(draw,'  if(!overview && active.id && !active.vertices?.length){ctx.fillStyle="#334155";ctx.font="16px sans-serif";ctx.fillText("本实例的最终实体无面",16,38);return;}\n'+draw)
    key = '    if(part){\n      field("主材判定"'
    assert html.count(key) == 1
    path.write_text(html.replace(key,'    field("构件类型",data.assemblyResults[name].type);\n'
        '    if(data.assemblyResults[name].reason)field("整件待核原因",data.assemblyResults[name].reason,"warning");\n'
        '    if(data.assemblyResults[name].competition)field("候选分歧",data.assemblyResults[name].competition,"warning");\n'+key),encoding="utf8")
    print("Published", len(summaries), count, flush=True)
    return count
review.write_review_page = render
review.part_features = lambda p,*_: cache["features"][p["id"]]
review.export_main_material_review(root/"ledgers",geometry,root/"构件主材与零件特征复核.html")
