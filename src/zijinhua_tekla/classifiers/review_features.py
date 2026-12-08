"""Batch provenance and projection into the fact-only part feature interpreter."""
from hashlib import sha256
import json

from ..interpretation.part_features import part_features as interpret_features, _holes, _bevel_features

def verify_feature_batch(batch, geometry, parts):
    if batch is None:
        return
    manifest = json.loads((batch / "manifest.json").read_bytes())
    hashes = {f["path"]: f["sha256"] for f in manifest["files"]}
    raw = (batch / "connections.json").read_bytes()
    targets = {str(r["id"]) for r in manifest["parts"] if r["scopeRole"] == "TARGET"}
    if (manifest["batchId"] != geometry["batchId"] or targets != parts.keys()
            or sha256(raw).hexdigest() != hashes["connections.json"]
            or any(hashes.get(f"parts/{i}.json") != p["sourceSha256"] for i, p in parts.items())):
        raise ValueError("连接表与目标实例几何的批次或摘要不符")


def part_features(part, *_legacy_context):
    fields = ("family","geometryFeatures","holeSiteFacts","openings","boltGroups","openingIssues","rejectedBoltGroups")
    return interpret_features({k:part[k] for k in fields if k in part})
