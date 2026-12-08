"""Interpret opposing interfaces using the published face and segment IDs."""


def opposite_edge_connection(pid, panel, row):
    """Follow two measured interfaces on opposite edge faces of one plate region."""
    if not panel or not panel.get("opposedEdgeFaceIds"):
        return None

    def edge_faces(neighbours, key):
        for item in neighbours:
            other = item[key]
            side = int(pid > other)
            for hit in item.get("connectionFaces", []):
                face = hit["faces"][side]
                if panel["regionId"] not in hit["regionIds"][side] or face in panel["broadFaceIds"]:
                    continue
                yield face, dict(part=other, faces=[face,hit["faces"][1-side]],
                                 regionIds=[hit["regionIds"][side],hit["regionIds"][1-side]],
                                 areaMm2=hit["areaMm2"], kind=hit["kind"], contactState=hit["contactState"],
                                 signedOffsetsMm=hit["signedOffsetsMm"])

    external = list(edge_faces(row["externalRelations"], "other"))
    if not external:
        return None
    opposed = {frozenset(ids) for ids in panel["opposedEdgeFaceIds"]}
    pairs = [dict(local=host, external=other) for face,host in edge_faces(row["roots"], "host")
             for opposing,other in external if frozenset((face,opposing)) in opposed]
    if pairs:
        return dict(hosts=sorted({p["local"]["part"] for p in pairs}),
                    counterparts=sorted({p["external"]["part"] for p in pairs}), edgeInterfaces=pairs)
