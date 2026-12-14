"""Build the desktop-app prototype pages straight from a recognition run directory.

    python prototypes/desktop-app/build_prototype.py <run dir> [--out <dir>] [--batch "<batch name>"]

Writes into <out> (default: outputs/desktop-app-prototype, ignored by git):
  计划复核工作台原型.html (planner2.html + data), 深化导出原型.html (export.html + data),
  改判汇总原型.html (corrections.html + data), 批次首页原型.html (static copy), data2.json.
The pages link to each other by file name, so keep them in one folder.
Bolt holes are cut while meshing: Tekla 2017 solids come without bolt holes, so they are taken
from features.holeMarkers.bolts ([[{face, center, radii:[r1,r2]}, {...other face...}], ...]).
Prototype tooling only; the product will draw holes from parameters at runtime.
"""
import argparse, json, math, shutil, sys
from collections import Counter
from pathlib import Path

import numpy as np
import shapely
import xlrd
from shapely.geometry import Polygon
from shapely.ops import unary_union

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SRC = str(ROOT / "src")
TEMPLATE_XLS = "C:/Users/Administrator/Desktop/3.中船1号楼外框4层梁零构件图清单2026.12.08.xls"
SEG = 24  # segments per round hole

ap = argparse.ArgumentParser()
ap.add_argument("run"); ap.add_argument("--out", default=str(ROOT / "outputs" / "desktop-app-prototype")); ap.add_argument("--batch", default="新样本批次 2026-12-10")
args = ap.parse_args()
sys.path.insert(0, SRC)
from zijinhua_tekla.frozen_io import read  # noqa: E402

R, OUT = Path(args.run), Path(args.out)
geom = {p["id"]: p for p in read(R / "geometry/实例几何证据.json")["parts"]}
roles = read(R / "roles/零件角色.json")
feats = read(R / "features.json")["features"]
summary = read(R / "构件试跑汇总.json")
brackets = read(R / "roles/承托架.json")


def face_frame(face):
    o = np.asarray(face["loops"][0]["vertices"], float); n = np.zeros(3)
    for i in range(len(o)):
        a, b = o[i], o[(i + 1) % len(o)]
        n += [(a[1]-b[1])*(a[2]+b[2]), (a[2]-b[2])*(a[0]+b[0]), (a[0]-b[0])*(a[1]+b[1])]
    if np.linalg.norm(n) < 1e-9: return None
    n /= np.linalg.norm(n); a = np.array([1.0, 0, 0]) if abs(n[0]) < 0.9 else np.array([0, 1.0, 0])
    u = np.cross(n, a); u /= np.linalg.norm(u); return o[0], n, u, np.cross(n, u)


def ring(center, r1, r2):
    """Circle when |r1|==|r2|, otherwise a slot (stadium) along the longer radius."""
    c, r1, r2 = np.asarray(center, float), np.asarray(r1, float), np.asarray(r2, float)
    a, b = np.linalg.norm(r1), np.linalg.norm(r2)
    if abs(a - b) < 0.5:
        return [c + math.cos(t)*r1 + math.sin(t)*r2 for t in np.linspace(0, 2*math.pi, SEG, endpoint=False)]
    if a < b: r1, r2, a, b = r2, r1, b, a
    e1, e2, half, pts = r1 / a, r2 / b, a - b, []
    for side, base in ((1, 0.0), (-1, math.pi)):
        cc = c + side*half*e1
        for t in np.linspace(-math.pi/2, math.pi/2, SEG//2 + 1):
            pts.append(cc + b*(math.cos(base + t)*e1 + math.sin(base + t)*e2))
    return pts


def mesh(part_id, c):
    """Triangles, normals and outline edges of one part, with bolt holes cut through."""
    faces = geom[part_id]["finalFaces"]
    bolts = (feats.get(part_id, {}).get("holeMarkers") or {}).get("bolts") or []
    by_face = {}
    for grp in bolts:
        for m in grp: by_face.setdefault(m["face"], []).append(ring(m["center"], *m["radii"]))
    pos, nrm, edges = [], [], []
    def tri(t, n):
        for q in t: pos.extend(round(float(x), 1) for x in q - c); nrm.extend(round(float(x), 3) for x in n)
    def loop(L):
        L = np.asarray(L, float) - c
        for i in range(len(L)): edges.extend(round(float(x), 1) for x in (*L[i], *L[(i+1) % len(L)]))
    for fi, face in enumerate(faces):
        fr = face_frame(face)
        if fr is None: continue
        org, n, u, v = fr; to2 = lambda L: [((p-org)@u, (p-org)@v) for p in np.asarray(L, float)]
        loops = [l["vertices"] for l in face["loops"]]
        poly = Polygon(to2(loops[0]), [to2(L) for L in loops[1:]])
        if not poly.is_valid: poly = shapely.make_valid(poly)
        if fi in by_face: poly = poly.difference(unary_union([Polygon(to2(h)).buffer(0) for h in by_face[fi]]))
        for t in getattr(shapely.constrained_delaunay_triangles(poly), "geoms", []):
            tri([org + x*u + y*v for x, y in list(t.exterior.coords)[:3]], n)
        for L in loops: loop(L)
    for grp in bolts:  # hole wall between the two face rings
        if len(grp) < 2: continue
        A = np.asarray(ring(grp[0]["center"], *grp[0]["radii"])); ca = np.asarray(grp[0]["center"], float)
        off = np.asarray(grp[1]["center"], float) - ca; B = A + off
        loop(A); loop(B)
        for i in range(len(A)):
            j = (i + 1) % len(A); rad = (A[i] + A[j]) / 2 - ca; rad -= (rad @ off) / (off @ off) * off
            nn = -rad / (np.linalg.norm(rad) or 1)
            tri([A[i], A[j], B[j]], nn); tri([A[i], B[j], B[i]], nn)
    return pos, nrm, edges, len([g for g in bolts if len(g) >= 2])


# assemblies
unit_count = Counter((u.get("assembly") or u["unitId"].split("/")[0]) for u in roles.get("corbelUnits", []))
assemblies, centers = [], {}
for label, s in summary.items():
    form = s.get("bodyForm") or {}
    assemblies.append(dict(name=label, kind=s["type"], section=s["section"], form=form.get("form"),
                           axis=(form.get("axis") or {}).get("shape"), bends=(form.get("axis") or {}).get("bendCount"),
                           corbels=unit_count[label], qty=1, real=True))
    pts = np.asarray([v for r in roles["parts"] if r["assembly"] == label
                      for f in geom[r["id"]]["finalFaces"] for l in f["loops"] for v in l["vertices"]])
    centers[label] = (pts.min(0) + pts.max(0)) / 2

def remark_of(part_id):
    """备注 as the company report templates build it: USER_FIELD_4 + USER_FIELD_1, "0"/empty = not filled.
    Current exports don't read these user fields yet, so this is empty until the exporter adds them."""
    reps = ((read_part(part_id) or {}).get("reports") or {})
    val = lambda k: str((reps.get(k) or {}).get("value") or "").strip()
    return "".join(v for v in (val("USERDEFINED.USER_FIELD_4"), val("USERDEFINED.USER_FIELD_1")) if v and v != "0")


def read_part(part_id):
    f = R / "batch/parts" / f"{part_id}.json"
    return read(f)["evidence"]["value"] if f.exists() else None


# parts
parts, holes = [], 0
for r in roles["parts"]:
    p = geom[r["id"]]; f = feats.get(r["id"], {}); ev = r["evidence"] or {}
    pos, nrm, edges, nh = mesh(r["id"], centers[r["assembly"]]); holes += nh
    verts = np.asarray([v for face in p["finalFaces"] for l in face["loops"] for v in l["vertices"]], float)
    parts.append(dict(id=r["id"], asm=r["assembly"], mark=r["position"], role=r["role"], main=bool(r["main"]),
                      reason=ev.get("reason") or ("已验收主体清单" if r["main"] else ""), family=p["family"],
                      profile=p["native"].get("profile", ""), material=p.get("material", ""),
                      length=round(float(sorted(np.ptp(verts, axis=0))[-1])), shape=f.get("shape"),
                      holes=f.get("holes"), bevel=f.get("bevel"), remark=remark_of(r["id"]), pos=pos, nrm=nrm, edges=edges))

# corbel units and brackets per assembly
ids = {p["id"] for p in parts}
units = {}
for u in roles.get("corbelUnits", []):
    asm = u.get("assembly") or u["unitId"].split("/")[0]
    units.setdefault(asm, []).append(dict(id=u["unitId"], section=u.get("section"), members=[m for m in u["members"] if m in ids]))
bgroups = {}
for g in brackets["groups"]: bgroups.setdefault(g.get("assembly"), []).append(g)
for a in assemblies:
    a["units"] = units.get(a["name"], [])
    gs = bgroups.get(a["name"], [])
    a["bracketUnits"] = [{"members": list(g.get("members") or [])} for g in gs]
    a["brackets"] = len(gs) if str(brackets["assemblies"].get(a["name"], "")).startswith("已识别") else None

# sample rows from the company template (names/spec/qty only; no worker names)
sh = xlrd.open_workbook(TEMPLATE_XLS).sheet_by_name("构件清单")
samples = []
for i in range(4, sh.nrows):
    row = sh.row_values(i)
    if not str(row[0]).strip() or not isinstance(row[3], float): continue
    samples.append(dict(name=str(row[0]).strip(), spec=str(row[1]), length=round(row[2]), qty=int(row[3]), weight=round(row[4], 1), real=False))

OUT.mkdir(parents=True, exist_ok=True)
data = json.dumps(dict(batch=args.batch, assemblies=assemblies, parts=parts, samples=samples), ensure_ascii=False, separators=(",", ":"))
(OUT / "data2.json").write_text(data, encoding="utf8")
page = (HERE / "planner2.html").read_text("utf8").replace("__DATA__", data.replace("</", "<\\/"))
(OUT / "计划复核工作台原型.html").write_text(page, encoding="utf8")
print(f"{len(assemblies)} assemblies, {len(parts)} parts, {holes} bolt holes, {len(samples)} sample rows -> {OUT / '计划复核工作台原型.html'} ({len(page)/1e6:.1f} MB)")

# 深化导出 page: what the desktop app would show after "获取选中构件"
exp = []
for a in assemblies:
    ps = [p for p in parts if p["asm"] == a["name"]]; mains = sorted({p["profile"] for p in ps if p["main"]})
    exp.append(dict(name=a["name"], qty=a["qty"], spec=mains[0] + (" 等" if len(mains) > 1 else "") if mains else "—",
                    parts=len(ps), real=True))
merged = {}
for s in samples:  # the template lists some assemblies on several rows
    m = merged.setdefault(s["name"], dict(name=s["name"], qty=0, spec=s["spec"], parts=None, real=False)); m["qty"] += s["qty"]
exp += list(merged.values())
edata = json.dumps(dict(assemblies=exp), ensure_ascii=False, separators=(",", ":"))
epage = (HERE / "export.html").read_text("utf8").replace("__DATA__", edata.replace("</", "<\\/"))
(OUT / "深化导出原型.html").write_text(epage, encoding="utf8")
print(f"{len(exp)} assemblies -> {OUT / '深化导出原型.html'}")

# 改判汇总 page: light part/assembly evidence only (no meshes); corrections come from the planner's local state + demo history
LIGHT = ("id", "asm", "mark", "role", "main", "reason", "family", "profile", "length", "shape", "holes", "bevel")
cdata = json.dumps(dict(batch=args.batch, parts=[{k: p[k] for k in LIGHT} for p in parts],
                        assemblies=[{k: a.get(k) for k in ("name", "kind", "section", "form", "axis")} for a in assemblies]),
                   ensure_ascii=False, separators=(",", ":"))
cpage = (HERE / "corrections.html").read_text("utf8").replace("__DATA__", cdata.replace("</", "<\\/"))
(OUT / "改判汇总原型.html").write_text(cpage, encoding="utf8")
print(f"{len(parts)} parts of evidence -> {OUT / '改判汇总原型.html'} ({len(cpage)/1e3:.0f} KB)")

shutil.copyfile(HERE / "批次首页原型.html", OUT / "批次首页原型.html")
print(f"static page -> {OUT / '批次首页原型.html'}")
