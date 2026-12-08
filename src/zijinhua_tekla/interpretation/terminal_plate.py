"""Interpret an end position previously measured against every main-body member."""


def terminal_hosts(position, contacts, system):
    if (position.get("status") != "MEASURED" or not position["transverseToAxis"]
            or not position["bodyOnOneSide"]):
        return []
    faces = set(position["faceIds"])
    ends = {host for host, fid, _, _ in contacts if fid in faces and host in position["bodyIds"]}
    required = min(len(position["bodyIds"]), 4 if system == "BOX" else 3)
    return sorted(ends) if len(ends) >= required else []
