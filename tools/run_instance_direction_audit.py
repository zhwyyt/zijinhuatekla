"""Measure and illustrate candidate directions using the reviewed instance geometry."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from render_instance_geometry_book import draw_geometry, text_block
from zijinhua_tekla.interpretation.instance_directions import instance_directions


def draw_candidates(page, geometry, row, y):
    center, basis, scale, offset = draw_geometry(page, geometry, 32,y,290,143,False)
    colors = [(.05,.24,.7),(.78,.17,.13),(.1,.45,.21),(.48,.18,.55),(.44,.27,.05)]
    lines = []
    for i,reg in enumerate(row["regions"],1):
        origin = (np.array(reg["center"])-center)@basis*scale+offset
        for j,c in enumerate(reg["candidates"]):
            segment = np.array(c["axis"])@basis
            color=colors[j%len(colors)]
            page.setStrokeColorRGB(*color)
            page.setLineWidth(1.25)
            half=min(31,c["spanMm"]*scale*.4)
            a,b=origin-half*segment,origin+half*segment
            page.line(*a,*b)
            page.setFillColorRGB(*color)
            page.circle(*b,1.6,stroke=0,fill=1)
            lines.append((color,f"段 {i} · {c['source']}    {c['spanMm']:.1f} mm"))
        if not reg["candidates"]:
            lines.append(((.13,.2,.25),"圆形轮廓，保留板面，面内方向等价"))
    if row["curves"]:
        lines.append(((.13,.2,.25),f"另存 {len(row['curves'])} 个曲段或路径圆角"))
    for i,(color,line) in enumerate(lines):
        page.setFillColorRGB(*color)
        text_block(page,line,340,y+130-15*i,225,9)


def write_reports(source, output):
    raw=source.read_bytes()
    evidence=json.loads(raw)
    items=sorted(evidence["parts"],key=lambda r:(r["assembly"],r["part"],r["id"]))
    rows=[instance_directions(r) for r in items]
    if len(set(r["partId"] for r in rows)) != len(rows):
        raise ValueError("Duplicate instance")
    output.mkdir(parents=True,exist_ok=True)
    result=dict(batchId=evidence["batchId"],sourceSha256=sha256(raw).hexdigest(),
                coordinateSpace="GLOBAL",unit="mm",intervalReference="instance origin",parts=rows)
    (output/"方向候选与实际跨度.json").write_text(json.dumps(result,ensure_ascii=False,allow_nan=False),encoding="utf8")
    pdfmetrics.registerFont(TTFont("Chinese","C:/Windows/Fonts/Deng.ttf"))
    page=Canvas(str(output/"T3逐件方向与跨度.pdf"),pagesize=A4,pageCompression=1)
    page.setTitle("T3 逐件方向候选与实际跨度")
    for assembly in sorted({r["assembly"] for r in rows}):
        group=[(g,r) for g,r in zip(items,rows) if r["assembly"]==assembly]
        for start in range(0,len(group),3):
            if not start:
                page.bookmarkPage(assembly)
                page.addOutlineEntry(assembly,assembly)
            page.setFillColorRGB(.08,.19,.22)
            text_block(page,assembly+"    /    局部方向与跨度",30,804,530,17)
            for index,(g,r) in enumerate(group[start:start+3]):
                top=765-index*238
                page.setFillColorRGB(.08,.19,.22)
                text_block(page,f"{r['partPosition']}     {r['family']}     实例 {r['partId']}",30,top,535,12)
                draw_candidates(page,g,r,top-175)
                page.setStrokeColorRGB(.8,.84,.86)
                page.line(30,top-205,565,top-205)
            page.setFillColorRGB(.16,.22,.25)
            text_block(page,"方向线示意方位，跨度按最终材料投影计。每个局部段的候选独立列出，顺序与长度均不赋予主轴优先级。",30,28,540,8)
            page.showPage()
    page.save()
    return rows


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source",type=Path)
    parser.add_argument("output",type=Path)
    args=parser.parse_args()
    print(len(write_reports(args.source,args.output)), "instances")
