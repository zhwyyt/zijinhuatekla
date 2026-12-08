"""Geometric measurements for plates attached to established longitudinal ribs."""
import numpy as np


def compound_rib_measurements(plates, attachment, axis):
    """Publish pair orientation, axial span, and finite face-contact measurements."""
    axis = np.asarray(axis)
    measurements = []
    for pair in attachment["betweenAttachments"]:
        for index, root in enumerate(pair["parts"]):
            member = pair["parts"][1 - index]
            if root not in plates or member not in plates:
                continue
            root_plate, member_plate = plates[root], plates[member]
            for hit in pair["contacts"]:
                face = member_plate["faces"].get(hit["faces"][1 - index])
                if face is None:
                    continue
                measurements.append(dict(
                    root=root,
                    member=member,
                    rootNormalAlignment=float(root_plate["normal"] @ member_plate["normal"]),
                    memberAxisAlignment=float(member_plate["normal"] @ axis),
                    memberSpatialState=attachment["parts"][member]["spatialState"],
                    memberReachMm=float(np.ptp(member_plate["points"] @ axis)),
                    memberThicknessMm=float(member_plate["thickness"]),
                    faceNormalAlignment=float(face["normal"] @ member_plate["normal"]),
                    overlapAreaMm2=float(hit["areaMm2"]),
                    rootThicknessMm=float(root_plate["thickness"]),
                    faces=hit["faces"],
                ))
    return measurements
