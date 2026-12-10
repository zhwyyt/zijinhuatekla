"""Publish the batch review page: main-material ledgers, L4 features and per-assembly summaries."""
from collections import Counter
import gzip
from hashlib import sha256
import json
from pathlib import Path
import re

from ..frozen_io import digest, read, target_ids, write
from ..geometry_facts.profile_shape import profile_section_facts
from ..reports import main_material_review
from . import layout
from .l1_source import unpack
from .l4_features import unavailable_parts
from .. import tolerances as tol


SECTION_TYPES = {"H": "H型", "BOX": "箱型", "带翼缘十字": "十字柱", "十字形": "十字柱"}
SECTION_ORDER = ("箱型", "H型", "十字柱")


def profile_section_type(facts):
    """Box or H from the measured shape of a single-profile section; None for anything else."""
    if not facts or facts["pieces"] != 1:
        return None
    if len(facts["hollows"]) == 1 and not facts["outlineIsCircle"]:
        return "BOX"
    # Two flanges joined by a web: two notches on opposite sides, each closed by material at both ends.
    if not facts["hollows"] and facts["notchesOpposed"] and all(facts["notchesBoundedBothEnds"]):
        return "H"
    return None


def section_name(ledger, sections=None):
    """Name the main-material section; several section types along the axis make a 复杂截面.

    A single-profile body is named from its measured section, not from the profile name.
    """
    system = ledger["system"]
    if system == "PROFILE":
        kind = profile_section_type(profile_section_facts(ledger, sections)) if sections else None
        return SECTION_TYPES.get(kind, "整体型材")
    if system in SECTION_TYPES:
        return SECTION_TYPES[system]
    kinds = {SECTION_TYPES.get(s["sectionType"], s["sectionType"]) for s in ledger.get("bodySegments") or []
             if not s["sectionType"].startswith("拼板（")}
    kinds = sorted(kinds, key=lambda k: (SECTION_ORDER.index(k) if k in SECTION_ORDER else len(SECTION_ORDER), k))
    if len(kinds) > 1:
        return "复杂截面（" + "+".join(kinds) + "）"
    return kinds[0] if kinds else system


def publish_current(root):
    """Formal publish stage of tools/batch/offline.py."""
    root = Path(root).resolve()
    manifest = read(root / "batch/manifest.json")
    names = read(root / layout.NAMES)
    cache = read(root / layout.FEATURES)
    geometry = root / layout.GEOMETRY
    targets = target_ids(manifest)
    if digest(geometry) != cache["geometrySha256"] or set(cache["features"]) != targets:
        raise ValueError("发布输入缺少同批零件特征，请重跑 geom")
    assemblies = unpack(read(root / "batch/assemblies.json"))
    duplicates = Counter(a["position"] for a in assemblies)
    # Business type comes from the letter code of the numbering prefix (T2-3GKZ- -> GKZ),
    # independent of project and floor. A batch may supply its own member-types.json.
    types_path = root / "member-types.json"
    if not types_path.exists():
        types_path = Path(__file__).resolve().parents[3] / "cases/member-types.json"
    business = read(types_path)
    axes_hash = digest(root / layout.CANDIDATES)
    summaries, display = {}, {}
    missing = unavailable_parts(read(geometry))
    for a in assemblies:
        identity, mark = str(a["identity"]["id"]), a["position"]
        key = names[identity]
        label = mark if mark and duplicates[mark] == 1 else f"{mark} [{identity}]"
        display[key] = label
        prefix = a["numbering"]["prefix"].upper()
        code = re.sub(r"^\d+", "", prefix.strip("-").split("-")[-1])
        kind = next((label for token,label in business["contains"].items() if token in prefix),
                    business["exact"].get(code, "业务类型待核"))
        ledger = read(root/layout.LEDGERS/(key+".json"))
        if (ledger["batchId"] != manifest["batchId"] or ledger["assembly"] != key
                or ledger.get("candidateSha256") != axes_hash):
            raise ValueError(f"{key} 主材结果缺少当前候选轴来源，需重跑 body")
        members = {str(p["id"]) for p in [a["mainPart"], *a["secondaries"]]}
        absent = members & missing.keys()
        assert {p["partId"] for p in ledger["parts"]} == members - absent
        states = Counter(p["state"] for p in ledger["parts"])
        states["REVIEW"] += len(absent)
        evidence = read(root/layout.AUDIT/(key+".json"))
        if absent:
            if states["MAIN"]:
                raise ValueError(f"{key} 缺少实材的待核批次与已确认主材结果冲突")
            evidence["reason"] = "、".join(f"{missing[i]['part']} [{i}] {missing[i]['reason']}" for i in sorted(absent))
        warning = ""
        slices = None
        if states["MAIN"]:
            files = root/layout.EVIDENCE/key
            section = gzip.decompress((files/"slice.json.gz").read_bytes())
            axis = gzip.decompress((files/"axis.json.gz").read_bytes())
            assert sha256(section).hexdigest() == ledger["sectionsSha256"]
            slices = json.loads(section)
            assert json.loads(section)["candidateSha256"] == sha256(axis).hexdigest()
            trials = next(g["trials"] for g in evidence["axes"] if g["group"] == ledger["axisGroup"])
            competitors = {frozenset(t["members"]) for t in trials if t["length"] > tol.SNAP_MM}
            if any(x-y and y-x for x in competitors for y in competitors):
                warning = "本方向存在成员不同的主体候选，请对照三维复核。"
        summaries[label] = dict(id=identity, prefix=prefix, type=kind, section=section_name(ledger, slices),
                                bodyForm=ledger.get("bodyForm"),main=states["MAIN"],outside=states["OUTSIDE_BODY"],pending=states["REVIEW"],
                                previous=None,reason=evidence["reason"] if not states["MAIN"] else "",competition=warning)
    assert len(summaries) == len(assemblies)
    write(root/"构件试跑汇总.json",summaries)
    def prepare_page(payload):
        assert payload["batch"] == manifest["batchId"] and set(payload["systems"]) == set(display)
        assert {p["id"] for p in payload["parts"]} == targets - missing.keys()
        for pid,m in missing.items():
            payload["parts"].append(dict(assembly=names["part:"+pid],id=pid,mark=m["part"],state="REVIEW",
                features=cache["features"][pid],role=None,reason=m["reason"],
                profile=m["profile"],scans=[],vertices=[],faces=[]))
        for p in payload["parts"]:
            assert names["part:"+p["id"]] == p["assembly"]
            p["assembly"] = display[p["assembly"]]
        for field in ("systems", "bodySegments", "bodyForms"):
            payload[field] = {display[k]: v for k,v in payload[field].items()}
        return dict(payload, assemblyResults=summaries)


    count = main_material_review.export_main_material_review(root/layout.LEDGERS,geometry,root/"构件主材与零件特征复核.html",
                                              features=cache["features"], prepare_page=prepare_page)
    print("Published", len(summaries), count, flush=True)


def publish(root, geometry_file, cache):
    source = read(cache)
    if source["geometrySha256"] != digest(geometry_file):
        raise ValueError("零件特征与几何批次不一致")
    features = source["features"]
    page = root / "构件主材与零件特征复核.html"
    count = main_material_review.export_main_material_review(root / layout.LEDGERS, geometry_file, page, root / "batch", features=features)
    payload = re.search(r'<script type="application/json" id="source">(.*?)</script>',
                        page.read_text(encoding="utf-8"), re.S)
    import json
    data = json.loads(payload.group(1))
    manifest = read(root / "batch/manifest.json")
    targets = target_ids(manifest)
    names = read(root / layout.NAMES)
    identities = {names[str(i)] for i in manifest["rootAssemblyIds"]}
    assert len(data["parts"]) == count == len(targets)
    assert {part["id"] for part in data["parts"]} == targets
    assert set(data["systems"]) == identities == {part["assembly"] for part in data["parts"]}
    assert all(names[f"part:{part['id']}"] == part["assembly"] for part in data["parts"])
    report = dict(assemblies=len(identities), parts=count,
                  material=dict(Counter(part["state"] for part in data["parts"])),
                  bevel=dict(Counter(part["features"]["bevel"] for part in data["parts"])),
                  systems=dict(Counter(data["systems"].values())))
    write(root / "summary.json", report)
    print(report, flush=True)
