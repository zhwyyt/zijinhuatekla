"""Compare measured plate contours and installed clearance with a supplied eye template."""
from itertools import combinations

import numpy as np
from shapely.geometry import Polygon


def installed_eye_contours(plate, contacts, template, neighbours):
    if not template:
        return dict(state="DISABLED", contours=[])
    if plate is None:
        return dict(state="UNAVAILABLE", missing="板段轮廓或材料范围", contours=[])
    contours = []
    facts = dict(state="MEASURED", contours=contours)
    if abs(plate["thickness"] - template["thicknessMm"]) > .1:
        return facts
    reference = Polygon(template["outerRingMm"])
    normal = plate["normal"]
    for left, right in combinations(contacts, 2):
        host, first, host_face, hit = left
        if (right[0], right[2]) != (host, host_face) or first == right[1]:
            continue
        if first not in plate["faces"] or right[1] not in plate["faces"] or "point" not in hit:
            return dict(state="UNAVAILABLE", missing="耳根接触面或接触位置", contours=[])
        up = -np.asarray(plate["faces"][first]["normal"])
        if abs(up @ normal) > .001 or np.dot(plate["faces"][right[1]]["normal"], up) > -.9999:
            continue
        horizontal = np.cross(up, normal)
        horizontal /= np.linalg.norm(horizontal)
        uv = np.column_stack([horizontal, up])
        origin = np.array(hit["point"])
        xy = (plate["outline"] - origin) @ uv
        start = xy[:, 0].min()
        contour = Polygon(xy - [start, 0])
        deviation = contour.boundary.hausdorff_distance(reference.boundary)
        if deviation > .1:
            continue
        center = origin + uv @ (np.array(template["eyeCenterMm"]) + [start, 0])
        levels = plate["points"] @ normal
        center += normal * ((levels.min() + levels.max()) / 2 - center @ normal)
        radius = template["eyeRadiusMm"] - .1
        depth = plate["thickness"] / 2 + template["eyeRadiusMm"]
        half = abs(horizontal) * radius + abs(up) * radius + abs(normal) * depth
        intersects = any(np.all(lo <= center + half) and np.all(hi >= center - half)
                         for lo, hi in neighbours)
        contours.append(dict(host=host, feet=[first, right[1]], hostFace=host_face,
                             eyeCenter=center.tolist(), template=template["reference"],
                             outlineDeviationMm=float(deviation), clearanceObstructed=intersects))
    return facts
