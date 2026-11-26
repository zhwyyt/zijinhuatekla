"""Audit one frozen R1 final solid; no assembly grouping or role assignment."""
import argparse
import hashlib
import json
from pathlib import Path

import numpy
import shapely

from zijinhua_tekla.classifiers.local_plate_geometry import analyze_local_plate_geometry
from zijinhua_tekla.classifiers.native_section_trial import prepare_part


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", required=True)
    parser.add_argument("--part-id", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    root, output = Path(args.batch), Path(args.output)
    if output.exists():
        raise FileExistsError(output)
    manifest_path = root/"manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    if manifest["units"] != "mm" or manifest["coordinateSpace"] != "GLOBAL":
        raise ValueError("unsupported coordinate space or units")
    relative = f"parts/{args.part_id}.json"
    payload = (root/relative).read_bytes()
    digest = hashlib.sha256(payload).hexdigest()
    declared = {item["path"]: item["sha256"] for item in manifest["files"]}
    if declared.get(relative) != digest:
        raise ValueError("frozen source digest mismatch")
    record = json.loads(payload)
    if str(record["partId"]) != args.part_id or record["scopeRole"] != "TARGET":
        raise ValueError("target instance mismatch")
    part = prepare_part(record["partId"], record["evidence"])
    result = analyze_local_plate_geometry(part)
    checkout = Path(__file__).resolve().parents[1]
    sources = ["src/zijinhua_tekla/classifiers/"+name+".py" for name in
               ("local_plate_geometry", "native_section_trial", "direction_groups")]
    sources.append("tools/run_local_plate_geometry.py")
    result.update(batchId=manifest["batchId"], sourcePath=str(root/relative), sourceSha256=digest,
                  manifestSha256=hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
                  implementationSha256={name: hashlib.sha256((checkout/name).read_bytes()).hexdigest() for name in sources},
                  runtimeVersions={"numpy": numpy.__version__, "shapely": shapely.__version__},
                  preparationState=part["state"], preparationReason=part.get("reason"),
                  maxPlaneResidualMm=part.get("maxPlaneResidualMm"))
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({key: result.get(key) for key in
                      ("partId", "position", "shapeState", "shapeType", "thicknessMm", "widthMm", "foldAnglesDeg")},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
