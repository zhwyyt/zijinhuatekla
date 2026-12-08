"""Qualify a transverse stiffener from witnessed supports and established host roles."""


def transverse_h_rib(measurement, body):
    if measurement.get("status") != "MEASURED":
        return None
    supports = {}
    for host, hit in measurement["hosts"].items():
        role = body.get(host)
        if role not in ("腹板", "上翼缘", "下翼缘"):
            continue
        if hit["kind"] == "成品板边沿深度承接":
            if role == "腹板":
                supports[host] = dict(hit, role=role, kind="成品板边沿腹板承接")
        else:
            supports[host] = dict(hit, role=role)
    roles = {hit["role"] for hit in supports.values()}
    if "腹板" in roles and ("上翼缘" in roles or "下翼缘" in roles):
        return dict(orientation="横向", angleToAxisDeg=measurement["angleToAxisDeg"],
                    hosts=sorted(supports), supports=supports)
