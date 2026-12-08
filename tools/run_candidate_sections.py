"""Sample actual material sections normal to an upstream spatial candidate."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

from audit_instance_geometry import unpack
from zijinhua_tekla.frozen_io import read
from zijinhua_tekla.geometry_facts.planar_shell import assembly_shell
from zijinhua_tekla.geometry_facts.sections import sample, profile_path_scans, sections


def run(batch, candidate_file, geometry_file, output):
    spatial=read(candidate_file)
    geometry=read(geometry_file)
    if spatial["batchId"]!=geometry["batchId"]:
        raise ValueError("Geometry batch mismatch")
    output.mkdir(exist_ok=True,parents=True)
    owner_names = {p["assemblyId"]: p["assembly"] for p in geometry["parts"] if p.get("assemblyId")}
    manifest = read(batch/"manifest.json")
    digests = {f["path"]:f["sha256"] for f in manifest["files"]}
    records_raw = (batch/"assemblies.json").read_bytes()
    if (manifest["batchId"] != spatial["batchId"] or manifest["units"] != "mm"
            or manifest["coordinateSpace"] != "GLOBAL"
            or sha256(records_raw).hexdigest() != digests["assemblies.json"]
            or spatial.get("geometrySha256") != sha256(geometry_file.read_bytes()).hexdigest()):
        raise ValueError("候选轴、构件清单与单件几何批次或来源不符")
    records = {str(r["identity"]["id"]):r for r in unpack(json.loads(records_raw))}
    for aid, record in records.items():
        name=owner_names.get(aid,record["position"])
        candidate=next(a for a in spatial["assemblies"] if a["assembly"]==name)
        lookup={p["id"]:p for p in geometry["parts"] if p["assembly"]==name}
        owners, members, pending = set(), set(), [aid]
        while pending:
            key = pending.pop()
            if key in owners:
                continue
            owners.add(key)
            r = records[key]
            members.update(str(p["id"]) for p in [r["mainPart"], *r["secondaries"]])
            pending.extend(str(child["id"]) for child in r.get("subAssemblies", []))
        assembly = assembly_shell(sorted(members), lookup, manifest, digests)
        result=dict(assembly=name,batchId=spatial["batchId"],candidateSha256=sha256(candidate_file.read_bytes()).hexdigest(),
                    **sections(assembly,candidate,lookup))
        (output/f"{name}.json").write_text(json.dumps(result,ensure_ascii=False,allow_nan=False),encoding="utf8")
        for scan in [result["primary"],*result["local"]]:
            print(name,len(scan["frames"]),Counter(i for f in scan["frames"] for i in f["issues"].values()),flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ("batch","candidate_file","geometry_file","output"):
        parser.add_argument(key,type=Path)
    run(**vars(parser.parse_args()))
