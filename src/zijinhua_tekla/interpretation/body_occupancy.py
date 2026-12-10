"""Interpret station and face witnesses for the L7 body ledger."""


def local_side_attachment(facts):
    stations = facts.get("stations", [])
    if not stations or any(s["issues"] or s["intersectedHostIds"] for s in stations):
        return None
    return dict(hostIds=facts["hostIds"], connectionIds=facts["connectionIds"],
                rangeMm=facts["rangeMm"], witnessRangeMm=facts["witnessRangeMm"])


def local_occupancy(facts):
    if facts.get("continuousHostIds"):
        return dict(rangeMm=facts["rangeMm"], hostIds=facts["continuousHostIds"],
                    reason="该件仅在局部占位，进入前、占位期间和离开后均由相同实例连续组成主体截面。")
    if facts.get("endHostIds"):
        if any(s["intersectedHostIds"] for s in facts["stations"]):
            return None
        return dict(rangeMm=facts["rangeMm"], hostIds=facts["endHostIds"], straddledBodyEnd=facts["straddledBodyEnd"],
                    stationsMm=[s["stationMm"] for s in facts["stations"]],
                    reason="跨主体端头的局部板：共存站位主体截面不变且未侵入主体材料带，端头外无主体可接替。")
    if not facts.get("terminalHostIds"):
        return None
    for station in facts["stations"]:
        if not station["withinReach"] or any(
            hit["coversHalfBand"] or (not facts["changingFreeTip"] and hit["coversHalfFootprint"])
            for hit in station["overlaps"]
        ):
            return None
    return dict(rangeMm=facts["rangeMm"], hostIds=facts["terminalHostIds"],
                stationsMm=[s["stationMm"] for s in facts["stations"]],
                reason="端部局部板与主体相连，截面未接替原主体材料带。")
