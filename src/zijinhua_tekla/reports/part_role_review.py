"""Join staged roles to the final solid of the same Tekla instance for offline review."""
import json
from pathlib import Path

from ..frozen_io import read


def _ids(values):
    return "、".join(map(str, values))


def _explain(row):
    e = row["evidence"]
    hosts = e.get("hosts", [])
    clues = []
    if e.get("diaphragm") and e.get("seamWall"):
        clues.append(f"沿隔板 {e['diaphragm']} 与壁板 {e['seamWall']} 的接缝贴背")
        clues.extend(f"模型焊缝 {_ids(w['ids'])} 连接 {_ids(w['parts'])}" for w in e["weldRelations"])
    elif e.get("jointSource") and "rootGapMm" in e and len(hosts)>=2:
        clues.append(f"{e['jointSource']}。本侧母材 {hosts[0]}，对侧母材 {hosts[1]}，"
                     f"背衬覆盖缝根 {e['rootLengthMm']:.1f} mm，根部开口 {e['rootGapMm']:.1f} mm。")
    elif e.get("hostOuterEdgeRuns"):
        clues.extend(f"母材 {w['host']} 面 {w['hostFace']}，本板面 {w['rootFace']} 沿边覆盖 {w['rootLengthMm']:.1f} mm"
                     for w in e["hostOuterEdgeRuns"])
    elif e.get("rootEndpoints") and hosts:
        clues.append(f"{e['jointSource']}。母材 {hosts[0]} 的 {e['hostFace']} 面，"
                     f"小板 {e['rootFace']} 面沿边覆盖 {e['rootLengthMm']:.1f} mm。")
    elif e.get("jointSource"):
        clues.append(e["jointSource"])
    elif e.get("supports"):
        for host,support in e["supports"].items():
            regions = support.get("regionIds", [[],[]])[1]
            line = f"{support['role']} {host} {support['kind']}"
            if regions:
                line += "，母材段 " + _ids(regions)
            if "supportedLengthMm" in support:
                line += f"，覆盖 {support['supportedLengthMm']:.1f} mm"
            clues.append(line)
        if "angleToAxisDeg" in e:
            clues.append(f"板面与梁轴夹角 {e['angleToAxisDeg']:.1f}°")
    elif hosts:
        clues.append("涉及主体实例 " + _ids(hosts))
    if e.get("plateGroup"):
        group = e["plateGroup"]
        clues.append(f"腹板 {group['web']}，上翼板 {group['upper']['other']}，下翼板 {group['lower']['other']}")
        if row["id"] == group["web"]:
            clues.append("腹板兼对外螺栓连接，对侧 " + _ids(group["boltGroupsByCounterpart"]))
    if e.get("memberRole"):
        clues.append(e["memberRole"])
    if e.get("candidate"):
        clues.append("候选用途为" + e["candidate"])
    if e.get("competing"):
        clues.append("存在多种用途依据：" + _ids(e["competing"]))
    if e.get("source"):
        clues.append(e["source"])
    if e.get("rootConnection"):
        joint=e["rootConnection"]
        lo,hi=joint["signedOffsetsMm"]
        clues.append(f"{joint['method']}，端面对着 {joint['host']}，间隙 {lo:.2f}～{hi:.2f} mm")
    if e.get("unitRoles"):
        clues.extend(f"牛腿 {unit.split('/')[-1]} · {role}" for unit, role in e["unitRoles"].items())
    # Splice ears/covers carry bolt-group joints; lap joints reuse the key for per-host contact lists.
    for joint in e.get("joints", []):
        if isinstance(joint, dict) and "boltGroups" in joint:
            clues.append("两处螺栓组 " + _ids(joint["boltGroups"]) + " 共用夹板 " + _ids(joint["covers"]))
    if e.get("frames"):
        frames = e["frames"]
        clues.append(f"{len(frames)} 个截面站位有支撑记录；关联 " +
                     _ids(sorted({h for frame in frames for h in frame.get("hosts", [])})))
    if e.get("supportedRib"):
        clues.append(f"与劲肋 {e['supportedRib']} 贴合，面积 {e['overlapAreaMm2']:,.0f} mm²")
    if e.get("stem") and e.get("cap"):
        clues.append(f"箱壁 {e['wall']} 承接竖板 {e['stem']}，竖板另一边承接盖板 {e['cap']}。"
                     f"沿柱轴有截面支持的区间累计 {e['coverageMm']:.0f} mm。")
    if e.get("counterparts"):
        clues.append("对侧连接实例 " + _ids(e["counterparts"]))
    if "cavityCoverage" in e:
        clues.append(f"外轮廓覆盖该站内腔 {e['cavityCoverage']:.1%}")
        if e.get("weldedWallIds"):
            clues.append("隔板直接焊接柱壁 " + _ids(e["weldedWallIds"]))
    elif "boundarySides" in e:
        clues.append(f"站位 {e['stationMm']:.1f} mm，支承边界 {e['boundarySides']} 侧")
    if "feet" in e:
        seat = f"板脚 {_ids(e['feet'])} 立在 {e['host']} 的 {e['hostFace']} 面"
        if "template" in e:
            clues.append(f"{e['template']}；双脚 {_ids(e['feet'])} 固定在 {e['host']} 的 {e['hostFace']} 面，挂接净空通过")
        elif "eyeRadiusMm" in e:
            clues.append(f"头部圆弧 R{e['headRadiusMm']:.0f} 与吊孔 r{e['eyeRadiusMm']:.0f} 同心，"
                         f"孔心高出贴合边 {e['eyeHeightMm']:.0f} mm；{seat}")
        elif "overhangMm" in e:
            clues.append(f"{seat}，越过主体端头 {e['overhangMm']:.0f} mm")
        else:
            clues.append(seat)
    if row["role"] == "对接夹板":
        clues.append("独立发现场")
    if row["role"] == "待核" and not clues:
        clues.append("现有角色记录未列出可确定用途的接口")
    reason = e.get("reason", "")
    check = {
        "已有位置或局部关系不足以区分用途": "核对该件固定到哪块母材、另一侧接到哪里，据此判断实际用途。",
        "该几何形式尚无已确认的用途判据": "对照装配位置和深化图确认用途，再决定是否需要补充角色定义。",
        "缺少可追溯的对侧接口": "追查孔组或连接对侧的实际零件，核实是否承担连接作用。",
        "板面贴于宿主，接缝背衬或其他搭接作用缺少定位证据": "核实母材接缝位置，以及该件是否位于接缝背面。",
    }.get(reason, "结合接头和装配图核定主要用途。" if row["role"] == "待核" else "")
    return "；".join(clues), reason, check


def _mesh(p):
    vertices, indices, faces = [], {}, []
    for face in p["finalFaces"]:
        loops = []
        for loop in face["loops"]:
            polygon = []
            for pt in loop["vertices"]:
                key = tuple(pt)
                if key not in indices:
                    indices[key] = len(vertices)
                    vertices.append(pt)
                polygon.append(indices[key])
            if len(set(polygon)) < 3:
                raise ValueError(f"{p['id']} 最终面轮廓缺少顶点")
            loops.append(polygon)
        if not loops:
            raise ValueError(f"{p['id']} 最终面缺少轮廓")
        faces.append([face["normal"], loops])
    return vertices, faces


def review_data(roles, geometry):
    if (not roles.get("batchId") or roles["batchId"] != geometry.get("batchId")
            or (geometry.get("units"), geometry.get("coordinateSpace")) != ("mm", "GLOBAL")):
        raise ValueError("角色与几何的批次或全局毫米坐标不一致")
    parts = {p["id"]: p for p in geometry["parts"]}
    ids = [r["id"] for r in roles["parts"]]
    if not ids or len(parts) != len(geometry["parts"]) or len(ids) != len(parts) or set(ids) != set(parts):
        raise ValueError("角色与几何的实例集合不一致或重复")
    result = []
    for r in sorted(roles["parts"], key=lambda r: (r["assembly"], r["position"], r["id"])):
        p = parts[r["id"]]
        if (r["assembly"], r["position"]) != (p["assembly"], p["part"]) or not p["finalFaces"]:
            raise ValueError(f"{r['id']} 构件、原编号或最终实体不符")
        vertices, faces = _mesh(p)
        clues, reason, check = _explain(r)
        e = r["evidence"]
        result.append(dict(id=r["id"], assembly=r["assembly"], mark=r["position"], role=r["role"],
                           main=r["main"], orientation=e.get("orientation", ""),
                           secondary="、".join(k for k in ("对外连接", "局部加劲") if k in e),
                           clues=clues, reason=reason, check=check, family=p["family"],
                           profile=p["native"].get("profile", ""), material=p["material"],
                           evidence=e, vertices=vertices, faces=faces))
    return dict(batch=roles["batchId"], parts=result, positionAudit=roles.get("positionAudit", []),
                corbelUnits=roles.get("corbelUnits", []), corbelReview=roles.get("corbelReview", []))


def export_role_review(roles_file, geometry_file, out):
    payload = review_data(read(roles_file), read(geometry_file))
    return write_review_page(payload, out)


def write_review_page(payload, out):
    template = Path(__file__).with_name("part_role_review.html").read_text(encoding="utf8")
    data = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(template.replace("__REVIEW_DATA__", data.replace("<", "\\u003c")), encoding="utf8")
    return len(payload["parts"])
