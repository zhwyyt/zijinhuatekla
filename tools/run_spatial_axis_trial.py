"""Run the finite boundary / spatial joint trial on frozen assembly direction groups."""
import argparse
from hashlib import sha256
from itertools import combinations
import json
from pathlib import Path

import numpy as np
from shapely.geometry import Polygon, Point

from zijinhua_tekla.classifiers.spatial_axis_candidates import group_support, opposing_boundaries


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def weld_links(records, welds):
    declared={r["identity"]["id"]:[str(r[k]["value"]["id"]) for k in ("mainObject","secondaryObject")] for r in welds}
    if set(declared)!={w["id"] for w in records}:
        raise ValueError("Weld inventory mismatch")
    links=[]
    for r in records:
        pair=list(map(str,r["partIds"]))
        if pair!=declared[r["id"]]:
            raise ValueError("Weld participant mismatch")
        witnesses=[]
        if r["coordinateWitness"]=="FINITE_FACE_WITNESS":
            for seg in r["segments"]:
                for w in seg["supports"]:
                    if w["kind"]=="CROSSING_SLAB_EVENT" or w["lengthMm"]<=.1:
                        continue
                    witnesses.append(dict(points=[w["start"],w["end"]],faces=w["faces"]))
        links.append(dict(id=r["id"],kind="weld",parts=pair,witnesses=witnesses))
    return links


def bolt_face_hits(part, point, axis, reach):
    hits=[]
    for face in part["finalFaces"]:
        normal=np.array(face["normal"])
        cosine=normal@axis
        if abs(cosine)<1e-8:
            continue
        rings=[np.array(loop["vertices"]) for loop in face["loops"]]
        t=((rings[0][0]-point)@normal)/cosine
        if abs(t)>reach:
            continue
        keep=np.arange(3)!=np.argmax(abs(normal))
        at=point+t*axis
        flat=[ring[:,keep] for ring in rings]
        shell=max(flat,key=lambda p:Polygon(p).area)
        # A drilled hole can interrupt the face at the bolt centre. The face's
        # outer footprint locates the declared bolt on that ply.
        if Polygon(shell).covers(Point(at[keep])):
            hits.append((abs(t),face["id"],at.tolist()))
    return sorted(hits)


def bolt_relations(groups, geometry):
    rows=[]
    for group in groups:
        if group["properties"]["Bolt"]["value"] is not True:
            continue
        parts=[group[key]["value"] for key in ("partToBoltTo","partToBeBolted")]
        parts.extend(group["otherParts"]["value"])
        cs=group["coordinateSystem"]["value"]
        axis=np.cross(cs["axisX"],cs["axisY"])
        axis=axis/np.linalg.norm(axis)
        points=np.array(group["positions"]["value"])
        reach=group["properties"]["CutLength"]["value"]
        hits={str(p["id"]):[bolt_face_hits(geometry[str(p["id"])],v,axis,reach) for v in points]
              for p in parts if str(p["id"]) in geometry}
        for pair in combinations(sorted({str(p["id"]) for p in parts}),2):
            if any(pid not in hits for pid in pair):
                continue
            witnesses=[]
            for a,b in zip(hits[pair[0]],hits[pair[1]]):
                if a and b and np.linalg.norm(np.subtract(a[0][2],b[0][2]))<=reach:
                    witnesses.append(dict(points=[a[0][2],b[0][2]],faces=[a[0][1],b[0][1]]))
            rows.append(dict(id=group["identity"]["id"], parts=list(pair),kind="bolt",
                             witnesses=witnesses))
    return rows


def run(args):
    groups=read(args.groups)
    directions=read(args.directions)
    geometry=read(args.geometry)
    manifest=read(args.batch/"manifest.json")
    interface=read(args.interface/"summary.json")
    conn_path=args.batch/"connections.json"
    if (len({groups["batchId"],directions["batchId"],geometry["batchId"],interface["sourceBatchId"],manifest["batchId"]})!=1
            or digest(args.directions)!=groups["directionReportSha256"] or digest(args.geometry)!=directions["sourceSha256"]
            or digest(args.batch/"manifest.json")!=interface["sourceManifestSha256"]
            or digest(conn_path)!=next(f["sha256"] for f in manifest["files"] if f["path"]=="connections.json")):
        raise ValueError("Inconsistent inputs")
    conn=read(conn_path)
    welds=weld_links(read(args.interface/"welds.json"),conn["welds"])
    regions={reg["regionId"]:reg for r in directions["parts"] for reg in r["regions"]}
    parts={r["id"]:r for r in geometry["parts"]}
    bolts=bolt_relations(conn["boltGroups"],parts)
    assemblies=[]
    for a in groups["assemblies"]:
        ids={p["partId"] for p in a["parts"]}
        relationships=[w for w in welds if set(w["parts"])<=ids]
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
        assemblies.append(dict(assembly=a["assembly"],origin=a["origin"], groups=results,
                               nextSectionDirection=ranked[0]["direction"] if best["prioritySupportMm"]>0 else None,
                               trialGroupOrder=[g["groupId"] for g in ranked],
                               modelWelds=[dict(id=w["id"],parts=w["parts"],finiteWitnessCount=len(w["witnesses"])) for w in relationships],
                               boltRelations=attached))
        print(a["assembly"],[(g["groupId"],round(g["components"][0]["prioritySupportMm"]),len(g["components"][0]["partIds"])) for g in ranked[:5]])
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(dict(batchId=groups["batchId"],assemblies=assemblies),
                                      ensure_ascii=False,allow_nan=False),encoding="utf8")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("batch","interface","geometry","directions","groups","output"):
        parser.add_argument(name,type=Path)
    run(parser.parse_args())
