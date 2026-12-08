"""Present the frozen main-material ledger alongside the same instances' solids."""
import json

from ..classifiers.review_features import verify_feature_batch, part_features
from .part_role_review import _mesh, write_review_page


def export_main_material_review(ledgers_dir, geometry_file, out, batch_dir=None, *, features=None,
                                prepare_page=None):
    geometry = json.loads(geometry_file.read_bytes())
    batch = geometry.get("batchId")
    if not batch or (geometry.get("units"), geometry.get("coordinateSpace")) != ("mm", "GLOBAL"):
        raise ValueError("主材复核需要带批次的全局毫米实体")
    parts = {p["id"]: p for p in geometry["parts"]}
    if not parts or len(parts) != len(geometry["parts"]):
        raise ValueError("几何清单为空或存在重复实例")
    verify_feature_batch(batch_dir, geometry, parts)
    result, systems, segments, seen = [], {}, {}, set()
    forms = {}
    for ledger_file in sorted(ledgers_dir.glob("*.json")):
        ledger = json.loads(ledger_file.read_bytes())
        name = ledger_file.stem
        mark = name.rsplit(" [", 1)[0] if name.endswith("]") else name
        if (ledger["assembly"], ledger["batchId"]) != (name, batch):
            raise ValueError(f"{name} 主材清单批次或构件不一致")
        systems[name] = ledger["system"]
        if ledger.get("bodyForm"):
            forms[name] = ledger["bodyForm"]
        if ledger.get("bodySegments"):
            segments[name] = ledger["bodySegments"]
        for row in ledger["parts"]:
            pid = row["partId"]
            part = parts.get(pid)
            if (not part or pid in seen or part["assembly"] not in (name, mark) or row["position"] != part["part"]
                    or not part["finalFaces"] or row["state"] not in ("MAIN","OUTSIDE_BODY","REVIEW")):
                raise ValueError(f"{name}/{pid} 实例、最终实体或主材状态不符")
            seen.add(pid)
            vertices, faces = _mesh(part)
            hits = {}
            for hit in row["hits"]:
                hits.setdefault(hit["scan"], []).append(hit["stationMm"])
            result.append(dict(assembly=name, id=pid, mark=row["position"], state=row["state"],
                               features=features[pid] if features is not None else part_features(part),
                               role=row["role"], reason=row.get("reason",""), profile=row["profile"],
                               scans=[dict(axis=i,count=len(xs),lo=min(xs),hi=max(xs))
                                      for i,xs in sorted(hits.items())], vertices=vertices, faces=faces))
    if seen != parts.keys():
        raise ValueError("主材清单缺少实体实例")
    payload = dict(batch=batch, systems=systems, bodySegments=segments, bodyForms=forms, parts=result)
    if prepare_page is not None:
        payload = prepare_page(payload)
    return write_review_page(payload, out)
