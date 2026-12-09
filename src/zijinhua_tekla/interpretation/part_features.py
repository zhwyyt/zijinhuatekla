"""Interpret and label published part facts for the T3 feature report."""
from collections import Counter

from ..contracts.hole_labels import rim_label


def _dimension(group):
    fact = group.get("declaredHole")
    if fact is None:
        return "缺少单件层孔组尺寸"
    diameter = fact.get("baseDiameterMm")
    if diameter is None:
        return "标称孔径待核"
    if "lengthMm" in fact:
        return f"标称长圆孔 {fact['lengthMm']:g}×{fact['widthMm']:g} mm（孔组参数）"
    if fact["holeType"] == "HOLE_TYPE_OVERSIZED" or any(
            fact.get(k) for k in ("slottedHoleXmm", "slottedHoleYmm")):
        return f"基准 Ø{diameter:g} mm（组设特殊孔，本层尺寸待核）"
    return f"Ø{diameter:g} mm（孔组参数）"


def opening_description(opening):
    rims = opening["rims"]
    status = opening.get("dimensionStatus")
    if status is None or any("measurement" not in r for r in rims):
        description = "缺少单件层孔口尺寸"
    elif status == "MATCHED_RIMS":
        description = rim_label(rims[0]["measurement"])
    else:
        ends = " / ".join(f"{r['face']} {rim_label(r['measurement'])}" for r in rims)
        reason = "贯通待核" if not opening["through"] else "两端尺寸或轮廓待核"
        description = f"开口（{ends}，{reason}）"
    return description


def _holes(part):
    measured = part.get("holeSiteFacts")
    if measured is None:
        return "缺少孔位与孔口关联事实，需重建单件几何", dict(rims=[],bolts=[],unlocated=0)
    counts = Counter()
    openings = part["openings"]
    descriptions = [opening_description(opening) for opening in openings]
    groups = {g["id"]:g for g in part["boltGroups"]}
    for record in measured["openings"]:
        matches = record["matches"]
        label = descriptions[record["opening"]]
        if len(matches)>1:
            counts[label+"（孔组归属待核）"] += 1
        elif not matches:
            if record["unorientedSites"]:
                label += "（孔口与螺栓组归属待核）"
            counts[label] += 1
    for site in measured["sites"]:
        assigned = site["openings"]
        specs = {_dimension(groups[gid]) for gid in site["groups"]}
        if len(assigned)==1:
            desc = descriptions[assigned[0]]
        elif assigned or len(specs)!=1:
            desc = "同轴孔记录，尺寸待核"
        else:
            desc = next(iter(specs))
        counts[f"螺栓孔 {desc}"] += 1
    text = "；".join(f"{label} × {n} 个" for label, n in sorted(counts.items())) or "无孔"
    issues = []
    if part.get("openingIssues"):
        issues.append("有孔口邻面归属待核")
    if part.get("rejectedBoltGroups"):
        issues.append("有孔组目标实例不符")
    if issues:
        text = "；".join(([text] if counts else []) + issues)
    return text, measured["markers"]


def _bevel_features(cuts):
    """Name the machining features using only the local section facts from L2."""
    if not isinstance(cuts, dict) or not all(isinstance(cuts.get(k), list) for k in ("faces", "unresolved")):
        return "待复核", "缺少单件切割事实（板面、厚度方向和局部斜切），需重跑几何解释", []
    pending = list(cuts["unresolved"])
    labels = []
    descriptions = []
    for cut in cuts["faces"]:
        if cut.get("scope") == "WHOLE_PANEL_END":
            continue
        sides = cut.get("reachedSides")
        if (cut.get("scope") != "LOCAL_EDGE" or not cut.get("faceId")
                or any(cut.get(k) is None for k in ("thicknessMm", "depthMm", "setbackMm", "landMm"))
                or sides not in (["LOW"], ["HIGH"], ["LOW", "HIGH"])):
            pending.append(f"{cut.get('faceId', '未知面')} 的局部切割事实缺项")
            continue
        kind = "全厚度剖口" if len(sides) == 2 else "部分厚度剖口"
        labels.append(dict(faceId=cut["faceId"], kind=kind))
        varies = "，沿边深度变化，按最大深度计" if cut.get("depthVariesAlongEdge") else ""
        descriptions.append(f"{cut['faceId']} {kind}（切深 {cut['depthMm']:.3f}、"
                            f"退让 {cut['setbackMm']:.3f}、剩余 {cut['landMm']:.3f} mm{varies}）")
    if pending:
        descriptions.append("待核 " + "、".join(pending))
    whole = cuts.get("fullEndFaceIds", []) + cuts.get("wholeSectionEndFaceIds", [])
    if whole:
        descriptions.append("整端边界 " + "、".join(whole))
    state = "有剖口" if labels else ("待复核" if pending else "无剖口")
    return state, "；".join(descriptions) or "已核对的局部厚度截面无斜切。", labels


def part_features(part):
    facts = part.get("geometryFeatures") or dict(shape="外形待核", form=part["family"])
    state, reason, labels = _bevel_features(facts.get("thicknessCuts"))
    holes, markers = _holes(part)
    bevel_ids = {item["faceId"] for item in labels}
    return dict(shape=facts["shape"], holes=holes, holeMarkers=markers, form=facts["form"],
                bevel=state, bevelReason=reason, bevelCuts=labels,
                bevelFaceIndices=[i for i,fid in enumerate(facts.get("faceIds", [])) if fid in bevel_ids])
