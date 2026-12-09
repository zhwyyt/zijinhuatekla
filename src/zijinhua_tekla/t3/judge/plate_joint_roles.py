"""Local joint evidence for the staged part-role ledger (millimetres)."""
from itertools import combinations

import numpy as np
from shapely.geometry import Polygon

from ...interpretation.edge_connection import opposite_edge_connection
from ...geometry_facts.material_boundary import measured_vertices as solid_points, plate_data, plate_panel
from ...interpretation.panel_support import transverse_h_rib
from ... import tolerances as tol


def local_contacts(pid, row):
    result = []
    for root in row["roots"]:
        side = int(pid > root["host"])
        for h in root["contacts"]:
            result.append((root["host"], h["faces"][side], h["faces"][1-side], h))
    return result


def lifting_match(plate, row, contacts, template, neighbours):
    if not template or abs(plate["thickness"]-template["thicknessMm"]) > .1:
        return None
    reference = Polygon(template["outerRingMm"])
    n = plate["normal"]
    for left,right in combinations(contacts,2):
        host, fid, hid, hit = left
        if (right[0],right[2]) != (host,hid) or fid == right[1]:
            continue
        up = -np.asarray(plate["faces"][fid]["normal"])
        if abs(up@n) > tol.PERP_COS_0_06 or np.dot(plate["faces"][right[1]]["normal"],up) > -tol.OPPOSED_COS_0_8:
            continue
        x = np.cross(up,n)
        x /= np.linalg.norm(x)
        uv = np.column_stack([x,up])
        origin = np.array(hit["point"])
        xy = (plate["outline"]-origin) @ uv
        start = xy[:,0].min()
        shape = Polygon(xy-[start,0])
        if shape.boundary.hausdorff_distance(reference.boundary) > tol.LIFTING_TEMPLATE_MM:
            continue
        center = origin + uv @ (np.array(template["eyeCenterMm"])+[start,0])
        center += n * (np.mean([min(plate["points"]@n),max(plate["points"]@n)])-center@n)
        # Compare the measured circular clearance on both sides with local solids.
        # Use a conservative box inside the eye; an obstructing part triggers review.
        radius = template["eyeRadiusMm"]-tol.LIFTING_TEMPLATE_MM
        depth = plate["thickness"]/2 + template["eyeRadiusMm"]
        half = abs(x)*radius + abs(up)*radius + abs(n)*depth
        if any(np.all(lo <= center+half) and np.all(hi >= center-half) for lo,hi in neighbours):
            return None
        return dict(host=host, feet=[fid,right[1]], hostFace=hid, eyeCenter=center.tolist(),
                    template=template["reference"])
    return None
