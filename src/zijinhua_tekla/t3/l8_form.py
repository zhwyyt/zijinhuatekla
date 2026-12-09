"""L8: name the section of each fixed main-material segment; membership is already settled by L7."""
from .judge.section_main_material import name_plate_segment


def describe_body(plate_groups, frames, ledger, main_ids):
    """Attach names to existing hits. Segment membership comes directly from the trace."""
    segments = []
    local_roles = None
    for members, indices in plate_groups:
        stations = ((frames[i]["stationMm"], frames[i].get("plateLayout")) for i in indices)
        kind, roles = name_plate_segment(members, stations)
        segments.append(dict(startMm=frames[indices[0]]["stationMm"],endMm=frames[indices[-1]]["stationMm"],
                             partIds=sorted(members),sectionType=kind))
        for i in indices:
            for pid in members:
                frames[i]["roles"][pid] = roles[pid]
        local_roles = roles
    names = {s["sectionType"] for s in segments}
    if len(names)==1 and len({members for members,_ in plate_groups})==1:
        for frame in frames:
            if frame["scan"]:
                for pid in frame["roles"].keys() & local_roles.keys():
                    frame["roles"][pid] = local_roles[pid]
    by_station = {(f["scan"],f["stationMm"]):f["roles"] for f in frames}
    for pid in main_ids:
        for hit in ledger[pid]["hits"]:
            hit["role"] = by_station[hit["scan"],hit["stationMm"]][pid]
    if not segments:
        return segments, "PROFILE" if main_ids else "主体待核"
    return segments, next(iter(names)) if len(names)==1 else "分段拼板"
