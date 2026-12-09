"""Evaluate internal partitions and ribs against the measured local body sections."""
from collections import defaultdict

from ...geometry_facts.compound_ribs import compound_rib_measurements
from ... import tolerances as tol


def section_findings(facts, plate_ids, excluded, weld_hosts=None):
    """Assign internal plate roles from same-batch station evidence."""
    findings = defaultdict(lambda: defaultdict(list))
    for pid in plate_ids:
        part = (facts or {}).get(pid)
        if part is None or not {"cellSplits", "wallSeats", "capRuns", "transverseCoverage"} <= part.keys():
            findings[pid]["sectionIssue"] = "缺少该板的箱腔站位事实，需重建附件清单"
            continue
        rows = findings[pid]
        welds = (weld_hosts or {}).get(pid, set())
        if part["cellSplits"]:
            rows["纵向分腔板"] = part["cellSplits"]
        if part["wallSeats"]:
            rows["纵向加劲"] = [dict(hit, modelWeld=hit["hosts"][0] in welds) for hit in part["wallSeats"]]
        for hit in part["capRuns"]:
            if hit["stem"] in excluded or hit["cap"] in excluded:
                continue
            if hit["coverageMm"] > rows.get("teeRib", {}).get("coverageMm", 0):
                rows["teeRib"] = dict(hit, orientation="纵向")
        if part["transverseCoverage"]:
            rows["横向内隔板"] = [dict(hit, weldedWallIds=sorted(set(hit["hosts"]) & welds))
                             for hit in part["transverseCoverage"]]
    return findings


def compound_ribs(findings, plates, attachment, axis):
    """The edge of a rooted longitudinal rib supports the broad face of a second plate."""
    confirmed = {p for p, roles in findings.items() if sustained(roles.get("纵向加劲", []))}
    result = {}
    for fact in compound_rib_measurements(plates, attachment, axis):
        root, member = fact["root"], fact["member"]
        if root not in confirmed or member in confirmed:
            continue
        if (abs(fact["rootNormalAlignment"]) > tol.PERP_COS_12
                or abs(fact["memberAxisAlignment"]) > tol.PERP_COS_12
                or fact["memberSpatialState"] != "主体包络内"
                or fact["memberReachMm"] < 2 * fact["memberThicknessMm"]):
            continue
        if (abs(fact["faceNormalAlignment"]) >= tol.ALIGNED_COS_0_8
                and fact["overlapAreaMm2"] >= tol.RIB_ROOT_CONTACT_RATIO * fact["rootThicknessMm"] * fact["memberReachMm"]):
            result[member] = dict(orientation="纵向", supportedRib=root, faces=fact["faces"],
                                  overlapAreaMm2=fact["overlapAreaMm2"])
    return result


def sustained(hits):
    """Two consecutive measured frames of the same scan and a common reference."""
    for first, second in zip(hits, hits[1:]):
        if (first["scan"] == second["scan"] and first["frame"]+1 == second["frame"]
                and first["hosts"] == second["hosts"]):
            return [first, second]
    return []
