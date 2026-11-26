"""Draw the instance explanations and their measured final faces in a searchable PDF."""
import argparse
from collections import defaultdict
import json
from pathlib import Path

import numpy as np
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas


def text_block(page, text, x, y, width, size=9):
    page.setFont("Chinese", size)
    line = ""
    for char in text:
        if pdfmetrics.stringWidth(line + char, "Chinese", size) > width:
            page.drawString(x, y, line)
            y -= size + 4
            line = ""
        line += char
    if line:
        page.drawString(x, y, line)
        y -= size + 4
    return y


def draw_geometry(page, row, x, y, w, h, oblique):
    faces = row["finalFaces"]
    points = np.unique([p for f in faces for loop in f["loops"] for p in loop["vertices"]], axis=0)
    center = points.mean(axis=0)
    _, _, axes = np.linalg.svd(points-center, full_matrices=False)
    right, up = axes[:2]
    normal = np.cross(right, up)
    if oblique:
        right = (right + normal*.28)
        right /= np.linalg.norm(right)
        up = up + np.cross(right,up)*.52
        up /= np.linalg.norm(up)
    basis = np.stack([right,up],axis=1)
    direction = np.cross(right,up)
    xy = (points-center)@basis
    scale = min(w/max(np.ptp(xy[:,0]),.1),h/max(np.ptp(xy[:,1]),.1))
    offset = np.array([x+w/2,y+h/2])-(xy.max(0)+xy.min(0))*scale/2
    order = sorted(faces,key=lambda f: (np.mean(f["loops"][0]["vertices"],axis=0)-center)@direction)
    for face in order:
        role = row["faceRoles"][face["id"]]["kind"]
        color = np.array([.71,.79,.82])
        if role=="孔壁":
            color=np.array([.31,.64,.64])
        elif role in ("切割圆角面片","切割局部面","平面修整","实际修整面，来源平面近邻"):
            color=np.array([.9,.61,.32])
        light=.75+.25*abs(np.array(face["normal"])@direction)
        page.setFillColorRGB(*(color*light))
        page.setStrokeColorRGB(.28,.36,.38)
        page.setLineWidth(.24)
        path = page.beginPath()
        for loop in face["loops"]:
            polygon=(np.array(loop["vertices"])-center)@basis*scale+offset
            path.moveTo(*polygon[0])
            for vertex in polygon[1:]:
                path.lineTo(*vertex)
            path.close()
        page.drawPath(path,stroke=1,fill=1,fillMode=0)
    return center, basis, scale, offset


def render(source, target, font):
    data=json.loads(source.read_bytes())
    groups=defaultdict(list)
    for row in data["parts"]:
        groups[row["assembly"]].append(row)
    pdfmetrics.registerFont(TTFont("Chinese",str(font)))
    page=canvas.Canvas(str(target),pagesize=A4,pageCompression=1)
    page.setTitle("T3 三个构件逐件几何图册")
    width,height=A4
    for assembly,parts in sorted(groups.items()):
        parts.sort(key=lambda r:(r["part"],r["id"]))
        for first in range(0,len(parts),3):
            if not first:
                page.bookmarkPage(assembly)
                page.addOutlineEntry(assembly,assembly)
            page.setFillColorRGB(.08,.19,.22)
            text_block(page,assembly+"   /   逐件几何图册",30,height-38,width-60,16)
            text_block(page,f"共 {len(parts)} 件    ·    第 {first+1} 至 {min(first+3,len(parts))} 件    ·    尺寸单位 mm",30,height-59,width-60)
            for index,r in enumerate(parts[first:first+3]):
                top=height-84-index*239
                page.setStrokeColorRGB(.8,.84,.84)
                page.line(30,top,width-30,top)
                page.setFillColorRGB(.08,.19,.22)
                text_block(page,r["part"]+"     "+r["family"],30,top-20,width-60,13)
                text_block(page,"实例 "+r["id"]+"    "+r["material"],30,top-36,width-60,9)
                draw_geometry(page,r,33,top-128,250,77,False)
                draw_geometry(page,r,305,top-128,250,77,True)
                page.setFillColorRGB(.08,.19,.22)
                base=r["base"]+"。局部 X / Y / Z 实体范围 "+" × ".join(f"{z:.1f}" for z in r["spanMm"])+" mm。"
                end=text_block(page,base,30,top-148,width-60)
                end=text_block(page,"。".join(r["features"]+r["notes"]) or "成品边界见上图。",30,end,width-60)
                if end < top-237:
                    raise ValueError(f"Text overflow on {r['id']}")
            page.setFillColorRGB(.26,.32,.33)
            text_block(page,"两图为最终实体的正投影与斜视图，各自适配图幅。青色为孔壁，橙色为切割或平面修整区域。",30,31,width-60,8)
            page.drawRightString(width-30,15,str(page.getPageNumber()))
            page.showPage()
    page.save()


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source",type=Path)
    parser.add_argument("target",type=Path)
    parser.add_argument("--font",type=Path,default=Path("C:/Windows/Fonts/Deng.ttf"))
    args=parser.parse_args()
    render(args.source,args.target,args.font)

