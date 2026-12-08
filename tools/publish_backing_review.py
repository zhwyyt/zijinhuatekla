"""Publish a self-contained backing review from frozen roles, geometry and relations."""
import argparse
import base64
import gzip
from hashlib import sha256
import json
from pathlib import Path
from collections import defaultdict

from zijinhua_tekla.reports.part_role_review import _mesh


def read(path):
    return json.loads(Path(path).read_bytes())


def packed(key, value):
    raw = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf8")
    encoded = base64.b64encode(gzip.compress(raw, compresslevel=5, mtime=0)).decode("ascii")
    return f'<script type="application/octet-stream" id="{key}">{encoded}</script>'


def linked_parts(relations):
    links = defaultdict(list)
    for edge in relations["relations"]:
        contacts = [[c["kind"], c.get("faces", []), c.get("signedOffsetsMm"), c.get("areaMm2"),
                     c.get("lengthMm"), c.get("contactState")] for c in edge["contacts"]]
        for side, pid in enumerate(edge["parts"]):
            links[pid].append([edge["parts"][1-side], edge["scope"], side, contacts])
    for bolt in relations["boltRelations"]:
        if len(bolt["parts"]) == 2 and bolt.get("witnesses"):
            for side, pid in enumerate(bolt["parts"]):
                links[pid].append([bolt["parts"][1-side], "BOLT", side, bolt["id"]])
    return links


def publish_batch(key, spec, annotations):
    raw = Path(spec["geometry"]).read_bytes()
    digest = sha256(raw).hexdigest()
    geometry = json.loads(raw)
    del raw
    roles = read(spec["roles"])
    relations = read(spec["relations"])
    batch = roles["batchId"]
    if geometry["batchId"] != batch or relations["batchId"] != batch or relations["geometrySha256"] != digest:
        raise ValueError(f"批次 {key} 的角色、关系和成品实体来源不一致")
    if (geometry["units"], geometry["coordinateSpace"]) != ("mm", "GLOBAL"):
        raise ValueError(f"批次 {key} 缺少全局毫米坐标")
    labels = {}
    for path in Path(spec["attachments"]).glob("*.json"):
        attachment = read(path)
        if attachment["geometrySha256"] != digest or attachment["batchId"] != batch:
            raise ValueError(f"{path} 与几何来源不一致")
        labels.update(attachment["sourceLabels"])
    changes = {r["id"]: r for r in read(spec["changes"])}
    links = linked_parts(relations)
    del relations
    metadata, chunks, chunk = {}, [], {}
    for p in geometry["parts"] + geometry["contextParts"]:
        pid = p["id"]
        if pid in metadata:
            raise ValueError(f"重复实体 {pid}")
        label = labels.get(pid, {})
        meta = [p.get("part") or label.get("position", ""), p.get("assembly") or str(p.get("assemblyId", "")),
                p.get("native", {}).get("profile", ""), bool(p.get("finalFaces")), None]
        metadata[pid] = meta
        if meta[3]:
            vertices, faces = _mesh(p)
            meta[4] = f"g{key}_{len(chunks)}"
            chunk[pid] = [vertices, faces, [f["id"] for f in p["finalFaces"]]]
            if len(chunk) == 48:
                chunks.append(packed(meta[4], chunk))
                chunk = {}
    if chunk:
        chunks.append(packed(f"g{key}_{len(chunks)}", chunk))
    rows = []
    for p in roles["parts"]:
        pid, role = p["id"], p["role"]
        manual = annotations.get((key, pid))
        if role not in ("焊接垫板", "待核") and not (manual or p.get("weldBacking")):
            continue
        if pid not in metadata:
            if pid not in {str(v["id"]) for v in geometry["unavailableParts"]}:
                raise ValueError(f"缺少实例记录 {pid}")
            metadata[pid] = [p["position"], p["assembly"], "", False, None]
        if metadata[pid][:2] != [p["position"], p["assembly"]]:
            raise ValueError(f"构件或零件号与角色不符 {pid}")
        changed = changes.get(pid, {})
        rows.append(dict(b=key, id=pid, role=role, name=labels.get(pid, {}).get("name", ""),
                         manual=manual, backing=p.get("weldBacking"), e=p["evidence"],
                         fresh=role=="焊接垫板" and bool(changed) and not manual,
                         formerRole=changed.get("before"), neighbors=links[pid]))
    return batch, rows, metadata, chunks


def publish(specification, out):
    template = (Path(__file__).resolve().parents[1] / "src/zijinhua_tekla/reports/backing_review.html").read_text("utf8")
    spec = read(specification)
    annotations = {(str(a["batch"]), a["id"]): a["reviewRole"] for a in read(spec["manual"])}
    catalog = dict(parts={}, batches={}, rows=[])
    blocks = []
    for key, paths in spec["batches"].items():
        batch, rows, parts, chunks = publish_batch(key, paths, annotations)
        catalog["batches"][key] = batch
        catalog["parts"][key] = parts
        catalog["rows"].extend(rows)
        blocks.extend(chunks)
        print(key, len(rows), "条审核记录", flush=True)
    blocks.append(packed("catalog", catalog))
    version = sha256(blocks[-1].encode("ascii")).hexdigest()[:16]
    out.parent.mkdir(parents=True, exist_ok=True)
    temp = out.with_suffix(".tmp")
    temp.write_text(template.replace("__PACKED__", "\n".join(blocks)).replace("__VERSION__", version),
                    encoding="utf8")
    temp.replace(out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sources", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    publish(args.sources, args.out)
