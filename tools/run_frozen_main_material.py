"""Run the candidate/section trial against a frozen R1 selection."""
import argparse
import gzip
from collections import defaultdict
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from shapely.geometry import shape

from hashlib import sha256
import json

from audit_instance_geometry import unpack
from run_candidate_sections import sections
from run_section_main_material import run as identify_material
from zijinhua_tekla.classifiers.native_section_trial import prepare_part
from zijinhua_tekla.classifiers.profile_body_sections import dominant_profile, stable_sections, scan_group
from zijinhua_tekla.classifiers.section_main_material import match_section, strip


def read(path):
    return json.loads(path.read_bytes())


def write(path, payload):
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")), encoding="utf-8")


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def load_shells(batch, record, batch_id):
    parts, hashes = [], {}
    for member in [record["mainPart"], *record["secondaries"]]:
        part_id = str(member["id"])
        path = f"parts/{part_id}.json"
        raw = (batch / path).read_bytes()
        data = json.loads(raw)
        if str(data["partId"]) != part_id or data["scopeRole"] != "TARGET":
            raise ValueError(f"目标零件实例不符 {part_id}")
        parts.append(prepare_part(part_id, data["evidence"]))
        hashes[path] = sha256(raw).hexdigest()
    return dict(batchId=batch_id, parts=parts, digests=hashes)


def primary_members(ledger):
    return {p["partId"] for p in ledger["parts"] if p["state"] == "MAIN"}


def continuity(ledger, scan_index=0):
    """Adjacent measured stations must retain a section spine or the native profile."""
    previous = {}
    length = 0.0
    for frame in ledger["frames"]:
        if frame["scan"] != scan_index:
            continue
        roles = frame["roles"]
        same = {pid for pid, role in roles.items() if previous.get(pid) == role}
        shared = {roles[pid] for pid in same}
        if ("整体型材段" in shared or sum(roles[p] == "箱体外壁" for p in same) >= 3
                or ("腹板" in shared and shared.intersection(("上翼缘", "下翼缘")))):
            length += frame["stationMm"] - last
        previous, last = roles, frame["stationMm"]
    return length


def geometry_reference(scan, normals, links, system):
    axis = np.asarray(scan["direction"])
    uv = np.asarray(scan["basis"])
    runs = {}
    longest = {}
    for frame in scan["frames"]:
        strips = []
        for pid, polygon in frame["sections"].items():
            if any(abs(np.dot(n, axis)) <= np.sin(np.radians(20)) for n in normals[pid]):
                item = strip(pid, shape(polygon))
                if item:
                    strips.append(item)
        centers = {s["pid"]: s["center"] for s in strips}
        active = {}
        for _, roles, _ in match_section(strips, system, links, None, uv[2]):
            members = tuple(sorted(roles))
            station = frame["stationMm"]
            start, points = runs.get(members, (station, []))
            points.append(np.mean([centers[pid] for pid in members], axis=0))
            active[members] = (start, points)
            if station - start > longest.get(members, (0,))[0]:
                longest[members] = station - start, points
        runs = active
    if not longest:
        return None
    ranked = sorted(longest, key=lambda m: -longest[m][0])
    span, points = longest[ranked[0]]
    if len(ranked) > 1 and span - longest[ranked[1]][0] <= .1 and set(ranked[0]).isdisjoint(ranked[1]):
        return None
    return (np.asarray(scan["origin"]) + uv @ np.median(points, axis=0)).tolist()


def profile_candidate(scan, group, parts):
    """Resolve a through profile whose short companions overlap only locally."""
    ids = {m["partId"] for m in group["members"].values() if m["source"] == "型材延伸"}
    ranges = {}
    for pid in ids:
        runs = []
        stable_sections(pid, parts[pid], scan, intervals=runs)
        ranges[pid] = runs
    leader = dominant_profile(ranges)
    if not leader:
        return None
    pid, stations = leader
    leading = group["components"][0]["prioritySupportMm"]
    if len([c for c in group["components"] if leading-c["prioritySupportMm"] <= .1]) != 1 or pid not in group["components"][0]["partIds"]:
        return None
    return dict(partIds=[pid], prioritySupportMm=stations[1]-stations[0], profileIntervals=[stations],
                referencePointAtZero=group["components"][0]["referencePointAtZero"],
                source="优先空间分量内原生纵向型材的实测稳定截面区间")


def trial(folder, section, candidate, geometry, dirs, system, tag):
    path = folder / tag
    write(path / "axis.json", dict(batchId=section["batchId"], assemblies=[candidate]))
    write(path / "slice.json", dict(section, candidateSha256=digest(path / "axis.json")))
    identify_material(SimpleNamespace(geometry=geometry, directions=dirs, candidates=path/"axis.json",
                                      section=path/"slice.json", output=path, system=system))
    return read(path / (section["assembly"] + ".json"))


def evaluate(folder, section, candidate, parts, dirs, normals):
    links = defaultdict(list)
    for relation in candidate["modelWelds"] + candidate["boltRelations"]:
        links[frozenset(relation["parts"])].append(relation["id"])
    results = []
    trace = []
    body = trial(folder, section, candidate, folder/"geo.json", dirs, "BODY", "membership")
    if body["bodySegments"]:
        span = sum(s["endMm"]-s["startMm"] for s in body["bodySegments"])
        trace.append(dict(system=body["system"],method="membership",length=round(span,2),
                          members=sorted(primary_members(body))))
        return body, trace
    for system in ("BOX", "H", "PROFILE"):
        def evaluate_one(axis, tag):
            ledger = trial(folder, section, axis, folder/"geo.json", dirs, system, tag)
            score = continuity(ledger)
            if "profileSegment" in section["primary"]:
                scans = [section["primary"], *section["local"]]
                pid = scans[0]["profileSegment"]["partId"]
                row = next(p for p in ledger["parts"] if p["partId"] == pid)
                if {e["scan"] for e in row.get("profileEvidence",[])} != set(range(len(scans))):
                    score = 0
                else:
                    score = sum(continuity(ledger,i) for i in range(len(scans)))
            members = primary_members(ledger)
            trace.append(dict(system=system, method=tag, length=round(score, 2), members=sorted(members)))
            if members and score > .1:
                results.append((score, system, members, ledger))
                return True
            return False
        if evaluate_one(candidate, system):
            continue
        axis = deepcopy(candidate)
        amended = False
        for scan in [section["primary"], *section["local"]]:
            group = scan_group(axis["groups"],scan)
            if system == "PROFILE":
                profile = profile_candidate(scan, group, parts)
                if profile is not None:
                    group["components"] = [profile]
                    amended = True
            else:
                center = geometry_reference(scan, normals, links, system)
                if center is not None:
                    group["components"][0]["referencePointAtZero"] = center
                    amended = True
        if amended:
            evaluate_one(axis, system + "-measured")
    if not results:
        return None, trace
    results.sort(key=lambda x: -x[0])
    top = [r for r in results if results[0][0] - r[0] <= .1]
    winners = [r for r in top if all(s[2] <= r[2] for s in top)]
    if not winners:
        return None, trace
    # Identical profile-only answers across three trials describe the same system.
    for r in winners:
        if r[1] == "PROFILE" and all(p["role"] == "整体型材段" for p in r[3]["parts"] if p["state"] == "MAIN"):
            return r[3], trace
    return winners[0][3], trace


def run(root, destination, stride, offset, only, analysis=None):
    analysis = analysis or root
    geo_path = root/"geometry/实例几何证据.json"
    dir_path = analysis/"directions/方向候选与实际跨度.json"
    geo, directions = read(geo_path), read(dir_path)
    axes_file = analysis/"candidates.json"
    cached_axes = root/"candidates.json"
    axes_digest = digest(cached_axes)
    axes = read(axes_file)
    grouped = read(analysis/"groups/构件方向分组.json")
    manifest = read(root/"batch/manifest.json")
    assert axes["batchId"] == grouped["batchId"] == directions["batchId"] == geo["batchId"] == manifest["batchId"]
    assert directions["sourceSha256"] == digest(geo_path) and grouped["directionReportSha256"] == digest(dir_path)
    group_data = {r["assembly"]:r["groups"] for r in grouped["assemblies"]}
    by_name = {a["assembly"]:a for a in axes["assemblies"]}
    previous = by_name if analysis==root else {a["assembly"]:a for a in read(cached_axes)["assemblies"]}
    names = read(root/"names.json")
    records = {names[str(r["identity"]["id"])]: r for r in unpack(read(root/"batch/assemblies.json"))}
    for index, (name, record) in enumerate(sorted(records.items())):
        if index % stride != offset or only and name not in only:
            continue
        parts = {p["id"]:p for p in geo["parts"] if p["assembly"] == name}
        dir_rows = [r for r in directions["parts"] if r["assembly"] == name]
        normals = {r["partId"]:[s["plateNormal"] for s in r["regions"] if s["plateNormal"] is not None] for r in dir_rows}
        folder = destination/"work"/str(offset)
        write(folder/"geo.json",dict(geo,parts=list(parts.values())))
        write(folder/"dir.json",dict(directions,sourceSha256=digest(folder/"geo.json"),parts=dir_rows))
        audit = []
        ledger = None
        reason = ""
        if name not in by_name:
            reason = "方向资料不完整：" + "、".join(parts[pid]["part"] for pid in parts.keys()-normals.keys())
        else:
            spatial = by_name[name]
            shell = None
            order = [spatial["trialGroupOrder"][0], *[g["groupId"] for g in group_data[name][:2]]]
            for group_id in dict.fromkeys(order):
                group = next(g for g in spatial["groups"] if g["groupId"]==group_id)
                candidate = dict(spatial, nextSectionDirection=group["direction"],
                                 trialGroupOrder=[group_id, *[k for k in spatial["trialGroupOrder"] if k!=group_id]])
                cached = root/"sections"/(name+".json")
                section = None
                has_profile_path = any(m["source"] == "型材路径直段" for m in group["members"].values())
                if cached.exists() and not has_profile_path and group_id == order[0] and previous.get(name)==spatial:
                    section = read(cached)
                    assert section["batchId"] == geo["batchId"] and section["candidateSha256"] == axes_digest
                    assert set(section["positions"]) == parts.keys()
                if section is None:
                    if shell is None:
                        shell = load_shells(root/"batch",record,geo["batchId"])
                    invalid = [parts[p["partId"]]["part"]+" / "+p["partId"] for p in shell["parts"] if p["state"]!="PLANAR_SHELL_READY"]
                    if invalid:
                        reason = "切片准备失败，涉及最终面：" + "、".join(invalid)
                        break
                    section = dict(assembly=name,batchId=geo["batchId"],**sections(shell,candidate,parts))
                result, evidence = evaluate(folder, section, candidate, parts, folder/"dir.json", normals)
                audit.append(dict(group=group_id, direction=group["direction"], trials=evidence))
                if result:
                    axis_support = next(g["components"][0]["prioritySupportMm"] for g in spatial["groups"] if g["groupId"]==order[0])
                    if group_id != order[0] and group["components"][0]["prioritySupportMm"] < axis_support:
                        reason = "其他方向出现截面，尚需区分主体与局部附件"
                        continue
                    ledger = result
                    ledger["axisGroup"] = group_id
                    for entry in evidence:
                        if entry["system"] != ledger["system"] or not entry["members"]:
                            continue
                        trial_dir = folder/entry["method"]
                        if digest(trial_dir/"slice.json") == ledger["sectionsSha256"]:
                            target = destination/"evidence"/name
                            target.mkdir(parents=True, exist_ok=True)
                            for filename in ("slice.json", "axis.json"):
                                (target/(filename+".gz")).write_bytes(gzip.compress((trial_dir/filename).read_bytes(), compresslevel=1, mtime=0))
                            break
                    else:
                        raise ValueError("Cannot trace accepted section " + name)
                    break
            if ledger is None and not reason:
                reason = "候选方向已切片，H、箱形和整体型材均未形成唯一且持续的主体证据"
        if ledger is None:
            ledger = dict(assembly=name,batchId=geo["batchId"],system="主体待核",frames=[],parts=[
                dict(partId=pid,position=p["part"],profile=p["native"]["profile"],state="REVIEW",role=None,hits=[],reason=reason)
                for pid,p in parts.items()])
        write(destination/"ledgers"/(name+".json"),ledger)
        write(destination/"audit"/(name+".json"),dict(reason=reason,axes=audit))
        print(name,ledger["system"],len(primary_members(ledger)),flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("root",type=Path)
    parser.add_argument("destination",type=Path)
    parser.add_argument("--stride",type=int,default=1)
    parser.add_argument("--offset",type=int,default=0)
    parser.add_argument("--only",nargs="*")
    parser.add_argument("--analysis",type=Path)
    args = parser.parse_args()
    run(args.root,args.destination,args.stride,args.offset,args.only,args.analysis)


if __name__ == "__main__":
    main()
