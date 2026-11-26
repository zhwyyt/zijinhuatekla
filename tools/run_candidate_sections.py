"""Sample actual material sections normal to an upstream spatial candidate."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
from shapely.geometry import mapping

from zijinhua_tekla.classifiers.native_section_trial import basis, load_batch, slice_part


def read(path):
    return json.loads(path.read_bytes())


def sample(assembly, origin, axis, events, span=None):
    parts=assembly["parts"]
    if any(p["state"]!="PLANAR_SHELL_READY" for p in parts):
        raise ValueError("Unprepared final geometry")
    extents={}
    for p in parts:
        proj=(p["points"]-origin)@axis
        extents[p["partId"]]=(float(proj.min()),float(proj.max()))
    low,high=span or (min(a for a,b in extents.values()),max(b for a,b in extents.values()))
    # Sample each nonempty part's projected range, including thin transverse plates.
    probes={max(low,a)+(min(high,b)-max(low,a))/2 for a,b in extents.values() if min(high,b)>max(low,a)}
    probes.update(np.arange(low+50,high,100))
    for x in events:
        probes.update([x-1,x+1])
    probes.update((x+y)/2 for x,y in zip(sorted(events),sorted(events)[1:]) if y-x>2)
    frames=[]
    for requested in sorted({round(float(x),6) for x in probes if low<round(float(x),6)<high}):
        # For degeneracy at a vertex use a nearby plane, keeping its actual station.
        for delta in (0,.013,-.013):
            station=float(requested+delta)
            if not low<station<high:
                continue
            sections,issues={},{}
            for part in parts:
                pid=part["partId"]
                a,b=extents[pid]
                if not a<station<b:
                    continue
                hit=slice_part(part,origin,axis,station)
                if hit["state"]=="SECTION_READY":
                    sections[pid]=mapping(hit["geometry"])
                elif hit["state"]!="NO_INTERSECTION":
                    issues[pid]=hit["state"]
            if not issues:
                break
        frames.append(dict(requestedMm=float(requested),stationMm=station,sections=sections,issues=issues))
    return dict(origin=origin.tolist(),direction=axis.tolist(),basis=basis(axis).tolist(),frames=frames)


def profile_path_scans(assembly, candidate, primary, lookup):
    leads = primary["components"][0]["candidateIds"]
    ids = {primary["members"][cid]["partId"] for cid in leads if primary["members"][cid]["source"] == "型材路径直段"}
    if len(ids) != 1:
        return []
    pid, = ids
    path = lookup[pid]["native"]["contourPoints"]
    scans = []
    for index, (a,b) in enumerate(zip(path,path[1:]),1):
        region_id = f"{pid}/{index}"
        group = next(g for g in candidate["groups"] if any(m["regionId"] == region_id for m in g["members"].values()))
        vector = np.subtract(b,a)
        length = np.linalg.norm(vector)
        axis = vector/length
        origin = np.asarray(candidate["origin"])
        lo = float((a-origin) @ axis)
        hi = lo + length
        scan = dict(group=group["groupId"],partIds=[pid],profileSegment=dict(partId=pid,index=index,start=a,end=b),
                    **sample(assembly,origin,axis,{lo,hi},span=(lo,hi)))
        scans.append(scan)
    return scans


def sections(assembly, candidate, lookup):
    origin = np.asarray(candidate["origin"])
    axis = np.asarray(candidate["nextSectionDirection"])
    if axis.shape != (3,):
        raise ValueError("缺少已支持的主体方向")
    if {pid: row["sourceSha256"] for pid, row in lookup.items()} != {
        p["partId"]: assembly["digests"][f"parts/{p['partId']}.json"] for p in assembly["parts"]
    }:
        raise ValueError("最终实体与装配实例不一致")
    primary = next(g for g in candidate["groups"] if g["groupId"] == candidate["trialGroupOrder"][0])
    path_scans = profile_path_scans(assembly,candidate,primary,lookup)
    if path_scans:
        return dict(primary=path_scans[0],local=path_scans[1:],
                    positions={p["partId"]:p["position"] for p in assembly["parts"]})
    main_regions = {(m["partId"], m["regionId"]) for m in primary["members"].values() if m["source"] == "路径"}
    events, turns = set(), []
    for group in candidate["groups"]:
        if group is primary:
            continue
        follow = {}
        for member in group["members"].values():
            for check in member.get("oppositeBoundaryChecks", []):
                events.update((np.array(check["slopeEnds"]) - origin) @ axis)
            part = lookup[member["partId"]]
            if part["family"] != "折板" or member["source"] != "路径":
                continue
            index = int(member["regionId"].split("/")[-1]) - 1
            if index < 1 or (part["id"], f"{part['id']}/{index}") not in main_regions:
                continue
            follow[part["id"]] = part["native"]["contourPoints"][index:index+2]
        if len(follow) >= 2:
            local = np.asarray(group["direction"])
            points = np.concatenate(list(follow.values()))
            stations = (points - origin) @ local
            events.update((points - origin) @ axis)
            turns.append(dict(group=group["groupId"], partIds=sorted(follow), **sample(
                assembly, origin, local, set(stations), span=(stations.min()-100, stations.max()+1))))
    return dict(primary=sample(assembly, origin, axis, events), local=turns,
                positions={p["partId"]: p["position"] for p in assembly["parts"]})


def run(batch, candidate_file, geometry_file, output):
    spatial=read(candidate_file)
    geometry=read(geometry_file)
    if spatial["batchId"]!=geometry["batchId"]:
        raise ValueError("Geometry batch mismatch")
    output.mkdir(exist_ok=True,parents=True)
    for record in read(batch/"assemblies.json"):
        assembly=load_batch(batch,record["identity"]["id"])
        if assembly["batchId"]!=spatial["batchId"]:
            raise ValueError("Candidate batch mismatch")
        name=assembly["position"]
        candidate=next(a for a in spatial["assemblies"] if a["assembly"]==name)
        lookup={p["id"]:p for p in geometry["parts"] if p["assembly"]==name}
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
