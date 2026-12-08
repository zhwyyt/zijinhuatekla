"""Locate declared bolt axes on finite ply footprints in global coordinates."""
from itertools import combinations

import numpy as np
from shapely.geometry import Polygon, Point


def bolt_face_hits(part, point, axis, reach):
    hits=[]
    for face in part["finalFaces"]:
        normal=np.array(face["normal"])
        cosine=normal@axis
        if abs(cosine)<1e-8:
            continue
        rings=[np.array(loop["vertices"]) for loop in face["loops"]]
        t=((rings[0][0]-point)@normal)/cosine
        if abs(t)>reach:
            continue
        keep=np.arange(3)!=np.argmax(abs(normal))
        at=point+t*axis
        flat=[ring[:,keep] for ring in rings]
        shell=max(flat,key=lambda p:Polygon(p).area)
        # A drilled hole can interrupt the face at the bolt centre. The face's
        # outer footprint locates the declared bolt on that ply.
        if Polygon(shell).covers(Point(at[keep])):
            hits.append((abs(t),face["id"],at.tolist()))
    return sorted(hits)


def bolt_relations(groups, geometry):
    rows=[]
    for group in groups:
        if group["properties"]["Bolt"]["value"] is not True:
            continue
        parts=[group[key]["value"] for key in ("partToBoltTo","partToBeBolted")]
        parts.extend(group["otherParts"]["value"])
        cs=group["coordinateSystem"]["value"]
        axis=np.cross(cs["axisX"],cs["axisY"])
        axis=axis/np.linalg.norm(axis)
        points=np.array(group["positions"]["value"])
        reach=group["properties"]["CutLength"]["value"]
        hits={str(p["id"]):[bolt_face_hits(geometry[str(p["id"])],v,axis,reach) for v in points]
              for p in parts if str(p["id"]) in geometry}
        for pair in combinations(sorted({str(p["id"]) for p in parts}),2):
            if any(pid not in hits for pid in pair):
                continue
            witnesses=[]
            for a,b in zip(hits[pair[0]],hits[pair[1]]):
                if a and b and np.linalg.norm(np.subtract(a[0][2],b[0][2]))<=reach:
                    witnesses.append(dict(points=[a[0][2],b[0][2]],faces=[a[0][1],b[0][1]]))
            if witnesses:
                rows.append(dict(id=group["identity"]["id"], parts=list(pair),kind="bolt",
                                 witnesses=witnesses))
    return rows
