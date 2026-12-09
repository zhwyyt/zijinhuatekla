"""Replay accepted main-material ledgers from frozen snapshots through the T3 relation stage."""
import argparse
import json
from pathlib import Path
import sys
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT/"tools"), str(ROOT/"src")]
from zijinhua_tekla.t3.l2_geometry import generate
from run_candidate_sections import run as sections
from run_section_main_material import run as material
from run_spatial_axis_trial import run as axes
from zijinhua_tekla.frozen_io import digest, read
from zijinhua_tekla.interpretation.instance_directions import instance_directions
from zijinhua_tekla.classifiers.local_direction_groups import group_instance_candidates
from zijinhua_tekla.geometry_facts.part_relations import export_relations


def write(path, data):
    path.write_text(json.dumps(data,ensure_ascii=False,allow_nan=False),encoding="utf8")


def replay(batch, native, reference, out, other_reference=None):
    generate(batch,native,out)
    geometry = out/"实例几何证据.json"
    relations = out/"relations.json"
    export_relations(batch,geometry,relations)
    facts = read(geometry)
    rows = list(map(instance_directions,facts["parts"]))
    directions,groups,candidates = (out/f for f in ("directions.json","groups.json","axes.json"))
    write(directions,dict(batchId=facts["batchId"],sourceSha256=digest(geometry),parts=rows))
    groups_by_assembly = []
    for name in sorted({p["assembly"] for p in rows}):
        parts = [p for p in facts["parts"] if p["assembly"]==name]
        groups_by_assembly.append(group_instance_candidates(parts,[r for r in rows if r["assembly"]==name]))
    write(groups,dict(batchId=facts["batchId"],directionReportSha256=digest(directions),assemblies=groups_by_assembly))
    axes(SimpleNamespace(batch=batch,geometry=geometry,interface=relations,directions=directions,groups=groups,output=candidates))
    sections(batch,candidates,geometry,out/"sections")
    def labels(data):
        return {p["partId"]:(p["state"],p["role"]) for p in data["parts"]}
    differences = []
    for assembly in groups_by_assembly:
        f = assembly["assembly"]+".json"
        material(SimpleNamespace(geometry=geometry,directions=directions,candidates=candidates,
                                 section=out/"sections"/f,output=out/"ledgers",system="BODY"))
        actual = labels(read(out/"ledgers"/f))
        for directory in [reference] + ([other_reference] if other_reference else []):
            expected = labels(read(directory/f))
            changes = [dict(id=p,expected=expected.get(p),actual=actual.get(p),reference=str(directory))
                       for p in sorted(expected.keys()|actual.keys()) if expected.get(p)!=actual.get(p)]
            print(f,len(expected),"instances,",len(changes),"differences",flush=True)
            differences.extend(changes)
    write(out/"main-material-comparison.json",differences)
    return differences


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out",type=Path)
    parser.add_argument("--batch-511", type=Path, default=ROOT/"outputs/recognition-validation-20261114/t3-03")
    args = parser.parse_args()
    sample = ROOT/"outputs/selected-review-20261123"
    diffs = replay(sample/"batch",sample/"native.json",sample/"body-membership/ledgers",args.out/"99")
    diffs += replay(args.batch_511,ROOT/"outputs/final-arc-audit-20261118/t3-03-cut-scope.json",
                    ROOT/"outputs/main-material-20261118",args.out/"511",sample/"body-membership/regression")
    sys.exit(int(bool(diffs)))
