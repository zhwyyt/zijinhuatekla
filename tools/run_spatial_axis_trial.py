"""Run the finite boundary / spatial joint trial on frozen assembly direction groups."""
import argparse
import json
from pathlib import Path

import numpy as np

from zijinhua_tekla.frozen_io import digest, read
from zijinhua_tekla.geometry_facts.part_relations import load_relations, relation_issues
from zijinhua_tekla.geometry_facts.sections import end_lands_by_part
from zijinhua_tekla.geometry_facts.axis_support import group_support, opposing_boundaries


def axis_links(relations):
    links=[]
    for edge in relations:
        if edge["scope"]!="WITHIN_ASSEMBLY":
            continue
        patches = [h for h in edge["contacts"] if h["contactState"] in ("COPLANAR","CLEARANCE")]
        witnesses=[dict(points=[a,b],faces=h["faces"]) for h in patches
                   for a,b in zip(h["boundary"],h["boundary"][1:])]
        if witnesses:
            lands=[h["faces"] for h in patches if h["areaMm2"] > 0]
            links.append(dict(id="/".join(edge["parts"]),kind="geometry",parts=edge["parts"],
                              facePairs=lands,witnesses=witnesses))
    return links


def verify_path_handoff(assembly, parts):
    """Every measured path segment must reach a real candidate or carry a reason."""
    issues = []
    members = {m["candidateId"]: m for g in assembly["groups"] for m in g["members"]}
    by_part = {}
    for member in members.values():
        by_part.setdefault(member["parentPartId"], []).append(member)
    for part in assembly["parts"]:
        pid = part["partId"]
        expected = parts[pid].get("segments", [])
        paths = part.get("pathSegments", [])
        if len(expected) != len(paths):
            raise ValueError(f"{part['position']} 路径段交付不完整，请重建单件及方向分组")
        for member in by_part.get(pid, []):
            for idx in member.get("pathSegmentIndices", []):
                if not 1 <= idx <= len(paths) or member["candidateId"] not in paths[idx-1]["candidateIds"]:
                    raise ValueError(f"{pid}/{idx} 候选遗漏了对应的路径段")
        for i,(path, segment) in enumerate(zip(paths, expected), 1):
            if (path["segmentIndex"], path["controls"], path["kind"]) != (i, segment["controls"], segment["kind"]):
                raise ValueError(f"{pid}/{i} 路径与单件几何不符")
            ids = path["candidateIds"]
            if any(cid not in members or members[cid]["parentPartId"] != pid
                   or i not in members[cid].get("pathSegmentIndices", []) for cid in ids):
                raise ValueError(f"{pid}/{i} 路径引用无效方向候选")
            if path.get("curvedPathId") == pid:
                if (segment["kind"] != "三点圆弧" or ids or
                        not any(g.get("curvedPathId") == pid for g in assembly["groups"])):
                    raise ValueError(f"{pid}/{i} 圆弧缺少对应实材候选")
                continue
            if not ids:
                if not path["reason"]:
                    raise ValueError(f"{pid}/{i} 路径缺少方向及待核原因")
                issues.append(dict(partId=pid, position=part["position"], **path))
    return issues


def run(args):
    groups=read(args.groups)
    directions=read(args.directions)
    geometry=read(args.geometry)
    manifest=read(args.batch/"manifest.json")
    graph_path = args.interface/"relations.json" if args.interface.is_dir() else args.interface
    graph=load_relations(graph_path,args.geometry,args.batch)
    if (len({groups["batchId"],directions["batchId"],geometry["batchId"],manifest["batchId"]})!=1
            or digest(args.directions)!=groups["directionReportSha256"] or digest(args.geometry)!=directions["sourceSha256"]):
        raise ValueError("Inconsistent inputs")
    links = axis_links(graph["relations"])
    lands=end_lands_by_part(graph["relations"])
    regions={reg["regionId"]:reg for r in directions["parts"] for reg in r["regions"]}
    parts={r["id"]:r for r in geometry["parts"]}
    bolts=graph["boltRelations"]
    assemblies=[]
    for a in groups["assemblies"]:
        ids={p["partId"] for p in a["parts"]}
        relationships=[w for w in links if set(w["parts"])<=ids]
        attached=[b for b in bolts if set(b["parts"])<=ids]
        results=[group_support(g,np.array(a["origin"]),parts,regions,relationships+attached) for g in a["groups"]]
        ranked=sorted(results,key=lambda g:-g["components"][0]["prioritySupportMm"])
        best=ranked[0]["components"][0]
        reference=ranked[0]["direction"]
        for group in ranked[1:]:
            for member in group["members"].values():
                evidence=[]
                for edge in member["edges"]:
                    evidence.extend(opposing_boundaries(parts[member["partId"]],edge,reference))
                if evidence:
                    member["oppositeBoundaryChecks"]=evidence
        path_issues = verify_path_handoff(a, parts)
        assemblies.append(dict(assembly=a["assembly"],origin=a["origin"], groups=results,
                               pathIssues=path_issues, relationIssues=relation_issues(graph, ids),
                               nextSectionDirection=ranked[0]["direction"] if best["prioritySupportMm"]>0 else None,
                               trialGroupOrder=[g["groupId"] for g in ranked],
                               endLandCandidates=[land for pid in sorted(ids) for land in lands[pid] if land["parts"][1] in ids],
                               geometryRelations=relationships, modelWelds=[w for w in graph["weldDeclarations"] if set(w["parts"])<=ids],
                               boltRelations=attached))
        if "platePairFacts" in graph:
            assemblies[-1]["platePairFacts"] = [f for f in graph["platePairFacts"] if f["part"] in ids and f["host"] in ids]
        print(a["assembly"],[(g["groupId"],round(g["components"][0]["prioritySupportMm"]),len(g["components"][0]["partIds"])) for g in ranked[:5]])
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(dict(batchId=groups["batchId"],geometrySha256=digest(args.geometry),
                                         relationsSha256=digest(graph_path),groupsSha256=digest(args.groups),
                                         groupIssues=groups.get("groupIssues", []),assemblies=assemblies),
                                      ensure_ascii=False,allow_nan=False),encoding="utf8")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("batch","interface","geometry","directions","groups","output"):
        parser.add_argument(name,type=Path)
    run(parser.parse_args())
