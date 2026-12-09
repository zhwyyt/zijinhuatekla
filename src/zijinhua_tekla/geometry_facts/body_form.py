"""Measure the extent and centreline of the L7 body on its existing sections."""
import re

import numpy as np
from shapely.geometry import shape

from .. import tolerances as tol


def section_span_varies(values):
    # Same dimensional variation rule as the member complexity report.
    return bool(len(values) >= 2 and max(values)-min(values) > max(tol.SECTION_VARIES_MM, tol.SECTION_VARIES_RATIO*max(values)))


def prismatic_profile(profile):
    """Rolled or welded shapes whose catalogue name fixes one section along the length."""
    return bool(profile) and re.match(r"(BH|HI|H[NWMP]?|I|C|L|\[)\d", profile.upper()) is not None


def envelope_sides(rows):
    """Residuals of the four envelope sides from straight lines, end stations excluded.

    `rows` are (station, low, high) of the main-material envelope. An end-face cut can shift the
    first or last station, so the chord runs between the second and the second-last station.
    """
    if len(rows) < 4:
        return None
    rows = rows[1:-1]
    stations = np.array([r[0] for r in rows])
    sides = np.array([[*r[1], *r[2]] for r in rows])          # uMin, vMin, uMax, vMax
    along = (stations-stations[0])/(stations[-1]-stations[0])
    line = sides[0]+along[:,None]*(sides[-1]-sides[0])
    residual = np.max(np.abs(sides-line), axis=0)
    return dict(uMin=float(residual[0]), uMax=float(residual[2]), vMin=float(residual[1]), vMax=float(residual[3]))


def body_form_facts(section, frames, main_ids, parts):
    scans = [section["primary"], *section["local"]]
    measured = []
    wall_centres = {}
    by_scan = [[] for _ in scans]
    for frame in frames:
        by_scan[frame["scan"]].append(frame)
    for scan_index, scan in enumerate(scans):
        samples = []
        complete = True
        seen = set()
        hit_indices = [i for i,f in enumerate(by_scan[scan_index]) if f["roles"]]
        window = slice(hit_indices[0],hit_indices[-1]+1) if hit_indices else slice(0,0)
        previous = None
        envelope = []
        for raw, traced in zip(scan["frames"][window],by_scan[scan_index][window],strict=True):
            members = set(raw["sections"]) & main_ids
            if members and not raw["issues"].keys() & main_ids:
                # Envelope of the main material actually present, traced at this station or not.
                bounds = np.array([shape(raw["sections"][pid]).bounds for pid in sorted(members)])
                if not envelope or raw["stationMm"] > envelope[-1][0]:
                    envelope.append((raw["stationMm"], bounds[:,:2].min(axis=0), bounds[:,2:].max(axis=0), members))
            if raw["issues"].keys() & main_ids or members != traced["roles"].keys() or not members:
                complete = False
                continue
            bounds = np.array([shape(raw["sections"][pid]).bounds for pid in sorted(members)])
            low, high = bounds[:,:2].min(axis=0), bounds[:,2:].max(axis=0)
            station = raw["stationMm"]
            if previous is not None and station <= previous:
                continue
            previous = station
            seen.update(members)
            centre = (high+low)/2
            samples.append((station, high-low, centre))
            if scan_index==0 and len(members)==4 and set(traced["roles"].values())=={"箱型柱壁"}:
                wall_centres.setdefault(frozenset(members),[]).append((station,*centre))
        if len(samples)<2:
            measured.append(dict(scan=scan_index, count=len(samples), complete=False))
            continue
        stations, sizes, centres = map(np.asarray,zip(*samples))
        along = (stations-stations[0])/(stations[-1]-stations[0])
        line = centres[0]+along[:,None]*(centres[-1]-centres[0])
        error = float(np.max(np.linalg.norm(centres-line,axis=1)))
        measured.append(dict(scan=scan_index,count=len(samples),complete=complete,partIds=sorted(seen),
                             startMm=float(stations[0]),endMm=float(stations[-1]),
                             sizeMinMm=sizes.min(axis=0).tolist(),sizeMaxMm=sizes.max(axis=0).tolist(),
                             sizeVaries=any(section_span_varies(column) for column in sizes.T),
                             centreLineResidualMm=error,centresCollinear=error<=tol.COPLANAR_MM))
        sides = envelope_sides(envelope)
        if sides:
            measured[-1].update(envelopeSideResidualsMm=sides,
                                envelopePartIds=sorted(set().union(*(r[3] for r in envelope))),
                                sidesCollinear=min(sides["uMin"],sides["uMax"])<=tol.COPLANAR_MM
                                and min(sides["vMin"],sides["vMax"])<=tol.COPLANAR_MM)

    pid = scans[0].get("curvedPathId")
    if pid is not None and main_ids == {pid}:
        fact = parts[pid]["sectionShell"]["curvedPath"]
        # End fitting cuts can change the envelope of the curved profile. Its
        # section variation needs independent full-section evidence.
        if measured[0].get("sizeVaries"):
            measured[0].pop("sizeVaries")
        measured[0].pop("centresCollinear", None)
        measured[0].pop("centreLineResidualMm", None)
        return dict(scans=measured, mainIds=[pid], axis=dict(fact["axis"],partId=pid,segments=fact["segments"]),
                    prismaticProfile=prismatic_profile(parts[pid].get("native",{}).get("profile")))
    axis = _body_axis(scans,measured,main_ids,parts)
    if axis["bendCount"] is None and measured[0]["complete"] and len(scans)==2:
        common = _box_wall_turn(scans[0],scans[1],wall_centres,main_ids,parts)
        if common:
            axis = common
    return dict(scans=measured,axis=axis,mainIds=sorted(main_ids))


def _box_wall_turn(primary, local, centres, main_ids, parts):
    """Confirm a terminal common wall turn against the two measured centre lines."""
    walls = frozenset(local.get("partIds",[]))
    if walls not in centres or set().union(*centres)!=main_ids:
        return None
    # The local scan can have zero independent MAIN hits. Its wall IDs must
    # already form a traced box on the primary scan, on BOTH sides of the turn.
    rows = np.asarray(centres[walls])
    others = [np.asarray(samples) for ids,samples in centres.items() if ids!=walls]
    if any(a[0,0]<=rows[-1,0] and a[-1,0]>=rows[0,0] for a in others):
        return None
    ref = np.asarray(primary["direction"])
    local_axis = np.asarray(local["direction"])
    origin, basis = np.asarray(primary["origin"]), np.asarray(primary["basis"])
    pivots = []
    headings = []
    for pid in sorted(walls):
        native = parts[pid].get("native",{})
        points = np.asarray(native.get("contourPoints",[]))
        if points.shape!=(3,3) or len(native.get("contourFeatures",[]))!=3 or any(f.get("chamferType")!="CHAMFER_NONE"
                                      for f in native.get("contourFeatures",[])):
            return None
        if (points[-1]-points[0]) @ ref < 0:
            points = points[::-1]
        vectors = np.diff(points,axis=0)
        if any(vectors @ ref <= 0):
            return None
        headings.append(vectors/np.linalg.norm(vectors,axis=1)[:,None])
        pivots.append((points[1]-origin) @ ref)
    mean = np.mean(headings,axis=0)
    mean /= np.linalg.norm(mean,axis=1)[:,None]
    if np.min(np.sum(headings*mean,axis=2))<tol.PARALLEL_COS:
        return None
    primary_leg = int(np.argmax(mean @ ref))
    if (mean[primary_leg] @ ref < tol.PARALLEL_COS or
            abs(mean[1-primary_leg] @ local_axis) < tol.PARALLEL_COS):
        return None
    # Other box sections may taper. Check the centre direction between wall
    # path events for an additional bend instead of counting individual folds.
    for ids,samples in centres.items():
        if ids==walls:
            continue
        a = np.asarray(samples)
        on_primary_side = a[-1,0]<rows[0,0] if primary_leg==0 else a[0,0]>rows[-1,0]
        if not on_primary_side:
            return None
        events = sorted({(np.asarray(point)-origin) @ ref for pid in ids
                         for point in parts[pid].get("native",{}).get("contourPoints",[])[1:-1]})
        for run in np.split(a,np.searchsorted(a[:,0],events)):
            if len(run)<2:
                continue
            delta = run[-1]-run[0]
            if np.degrees(np.arctan2(np.linalg.norm(delta[1:]),delta[0]))>tol.AXIS_BEND_DEG:
                return None
    lines = []
    for leg,run in enumerate((rows[rows[:,0]<min(pivots)],rows[rows[:,0]>max(pivots)])):
        if len(run)<2:
            return None
        slope, intercept = np.polyfit(run[:,0],run[:,1:],1)
        direction = ref+basis @ slope
        direction /= np.linalg.norm(direction)
        residual = run[:,1:]-(run[:,0,None]*slope+intercept)
        if direction @ mean[leg]<tol.PARALLEL_COS or np.max(np.linalg.norm(residual,axis=1))>tol.CONTACT_GAP_MM:
            return None
        lines.append((slope,intercept))
    angle = float(np.degrees(np.arccos(np.clip(mean[0] @ mean[1],-1,1))))
    if angle<=tol.AXIS_BEND_DEG:
        return None
    (a,b),(c,d) = lines
    diff = a-c
    station = float((d-b) @ diff / (diff @ diff))
    first,second = a*station+b,c*station+d
    if not min(pivots)-tol.COPLANAR_MM<=station<=max(pivots)+tol.COPLANAR_MM or np.linalg.norm(first-second)>tol.COPLANAR_MM:
        return None
    point = origin+ref*station+basis @ ((first+second)/2)
    return dict(shape="折线",bendCount=1,source="同组箱壁共同转向，折前和折后实测截面中心线相交",
                turnPointsGlobalMm=[point.tolist()],turnAnglesDeg=[angle],partIds=sorted(walls))


def _profile_axis(paths, measured, main_ids, parts):
    """Each ordered native path leg must be witnessed by that same L7 profile."""
    if len(main_ids)!=1 or not all(paths):
        return None
    pid = next(iter(main_ids))
    native = parts.get(pid,{}).get("native",{})
    points = native.get("contourPoints") or []
    if len(points)!=len(paths)+1 or any(f.get("chamferType") not in (None,"CHAMFER_NONE")
                                       for f in native.get("contourFeatures",[])):
        return None
    ordered = sorted(zip(paths,measured),key=lambda item:item[0]["index"])
    for i,(path,row) in enumerate(ordered):
        if (path["partId"]!=pid or path["index"]!=i+1 or pid not in row.get("partIds",[]) or
                not np.allclose([path["start"],path["end"]],points[i:i+2],rtol=0,atol=1e-6)):
            return None
    vectors = np.diff(points,axis=0)
    lengths = np.linalg.norm(vectors,axis=1)
    if not all(lengths>0):
        return None
    unit = vectors/lengths[:,None]
    angles = np.degrees(np.arccos(np.clip((unit[:-1]*unit[1:]).sum(axis=1),-1,1)))
    bends = [i for i,angle in enumerate(angles,1) if angle>tol.AXIS_BEND_DEG+1e-9]
    return dict(shape="折线" if bends else "直线",bendCount=len(bends),
                source="已确认型材的有序实测路径段",partId=pid,turnIndices=bends,
                turnAnglesDeg=angles.tolist())


def _body_axis(scans, measured, main_ids, parts):
    unknown = dict(shape="未知",bendCount=None,source="缺少可连续核对的主体轴段")
    paths = [scan.get("profileSegment") for scan in scans]
    if any(paths):
        return _profile_axis(paths,measured,main_ids,parts) or unknown
    if len(main_ids)==1:
        pid = next(iter(main_ids))
        native = parts.get(pid,{}).get("native",{})
        if (not native.get("contourPoints") and native.get("pathStart") is not None
                and native.get("pathEnd") is not None and native["pathStart"]!=native["pathEnd"]
                and any(pid in row.get("partIds",[]) for row in measured)):
            return dict(shape="直线",bendCount=0,source="已确认主体实例的原生直线路径",partId=pid)
    first = measured[0]
    if (len(scans)==1 and first.get("complete")
            and first.get("count",0)>=3 and first.get("centresCollinear") and set(first["partIds"])==main_ids):
        return dict(shape="直线",bendCount=0,source="主材实测截面外包中心共线",
                    centreLineResidualMm=first["centreLineResidualMm"])
    # Varying depth moves the centre; a straight member still keeps one side straight in each direction.
    if len(scans)==1 and first.get("sidesCollinear") and set(first["envelopePartIds"])==main_ids:
        return dict(shape="直线",bendCount=0,source="主材外包边线在横向和竖向各有一侧共线（不计首末站位）",
                    envelopeSideResidualsMm=first["envelopeSideResidualsMm"])
    return unknown
