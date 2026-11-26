// Render the same instances and canvases shown in the offline review page.
import fs from "node:fs/promises";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { chromium } from "playwright";
import { Workbook, SpreadsheetFile } from "@oai/artifact-tool";
import JSZip from "jszip";

const [html, output] = process.argv.slice(2);
if (!html || !output) throw Error("Usage: node export_role_review_workbook.mjs review.html review.xlsx");
const browser = await chromium.launch({executablePath:process.env.REVIEW_BROWSER || undefined});
let rows, positionAudit;
try {
  const page = await browser.newPage({viewport:{width:1380,height:820}});
  await page.goto(pathToFileURL(path.resolve(html)).href);
  await page.waitForSelector("#detail[data-instance]");
  positionAudit=await page.evaluate(()=>JSON.parse(document.getElementById("source").textContent).positionAudit || []);
  await page.addStyleTag({content:"#local{width:380px;height:210px}.locator #whole{width:218px;height:180px}"});
  rows = await page.evaluate(() => {
    const parts = JSON.parse(document.getElementById("source").textContent).parts;
    const buttons = new Map([...document.querySelectorAll("#parts [data-id]")].map(b=>[b.dataset.id,b]));
    return parts.map(({vertices, faces, evidence, ...p}) => {
      buttons.get(p.id).click();
      if (document.querySelector("#detail").dataset.instance !== p.id) throw Error("实例与画面不符 "+p.id);
      const canvas = document.createElement("canvas");
      canvas.width=610;canvas.height=244;
      const ctx=canvas.getContext("2d");
      ctx.fillStyle="#ffffff";ctx.fillRect(0,0,610,244);
      ctx.drawImage(document.getElementById("local"),0,32,380,210);
      ctx.drawImage(document.getElementById("whole"),388,47,218,180);
      ctx.font='16px "Microsoft YaHei", sans-serif';ctx.fillStyle="#314e58";
      ctx.fillText("局部  ·  "+p.id,10,22);ctx.fillText("构件位置",395,22);
      const pixels=ctx.getImageData(0,32,380,210).data;
      let teal=0;
      for(let i=0;i<pixels.length;i+=4) if(pixels[i]<65 && pixels[i+1]>75 && pixels[i+1]>pixels[i]*2) teal++;
      if (teal<2) throw Error("图中未见当前零件 "+p.id);
      return {...p,image:canvas.toDataURL("image/png")};
    });
  });
} finally {
  await browser.close();
}
const wb=Workbook.create(), sheet=wb.worksheets.add("逐件角色复核"), last=rows.length+4;
sheet.showGridLines=false;
const pending=rows.filter(p=>p.role==="待核").length;
function banner(row,text,fill,color,size) {
  const range=sheet.getRange("A"+row+":L"+row); range.merge();sheet.getCell(row-1,0).values=[[text]];
  range.format.fill=fill;range.format.font={name:"Microsoft YaHei",size,color,bold:row===1};
  range.format.rowHeightPx=row===1?39:27;
}
banner(1,"零件角色复核　｜　"+new Set(rows.map(p=>p.assembly)).size+" 个构件","#153b46","#ffffff",16);
banner(2,"共 "+rows.length+" 件　　已有角色 "+(rows.length-pending)+" 件　　待复核 "+pending+" 件","#e4f1ee","#193d43",11);
banner(3,"蓝绿色为本行实例，灰色为同构件其他件。左图放大当前件，右图标出整件位置。人工结论可填在末列。","#f1f5f5","#415e66",10);
const headers=["构件编号","零件编号","实例 ID","三维图 · 局部与位置","判定状态","主要角色","布置 / 附加作用","构件主材","几何 / 规格","判定依据或线索","待复核原因及核对事项","人工结论 / 备注"];
sheet.getRange("A4:L4").values=[headers];
const safe=v=>typeof v==="string"&&v.startsWith("=")?"'"+v:v;
sheet.getRange("A5:L"+last).values=rows.map(p=>[p.assembly,p.mark,p.id,null,p.role==="待核"?"待复核":"已有角色",
  p.role==="待核"?"待定":p.role,[p.orientation,p.secondary].filter(Boolean).join(" · "),p.main?"是":"否",
  [p.family,p.profile,p.material].filter(Boolean).join(" · "),p.clues,[p.reason,p.check].filter(Boolean).join("\n"),null].map(safe));
const table=sheet.tables.add("A4:L"+last,true,"PartRoleReview");
table.style="TableStyleLight9";table.showFilterButton=true;
const area=sheet.getRange("A5:L"+last);area.format.font={name:"Microsoft YaHei",size:10,color:"#203a42"};
area.format.verticalAlignment="center";area.format.wrapText=true;area.format.rowHeightPx=128;
const widths=[126,128,98,322,102,114,126,98,180,310,330,210];
widths.forEach((width,col)=>sheet.getCell(3,col).format.columnWidthPx=width);
sheet.getRange("A4:L4").format.rowHeightPx=34;
sheet.getRange("L5:L"+last).format.fill="#fff9ec";
sheet.getRange("E5:E"+last).conditionalFormats.add("containsText",{text:"待复核",format:{fill:"#fff0d9",font:{color:"#874900",bold:true}}});
sheet.freezePanes.freezeRows(4);
for(const [i,p] of rows.entries()){
  const from={row:i+4,col:3,rowOffsetPx:3,colOffsetPx:4};
  sheet.images.add({dataUrl:p.image,anchor:{from,to:{row:i+4,col:3,rowOffsetPx:125,colOffsetPx:309}}});
}
if(positionAudit.length){
  const audit=wb.worksheets.add("同编号核对"), end=positionAudit.length+1;
  audit.getRange("A1:F1").values=[["零件编号","实例数","同号核对","角色 / 布置","待复核数","所属构件及实例 ID"]];
  const values=positionAudit.map(p=>{
    const labels=p.results.map(g=>[g.role,g.orientation,g.main?"主材":""].filter(Boolean).join(" · "));
    const detail=p.results.map((g,i)=>{
      const groups=new Map();
      for(const inst of g.instances){
        if(!groups.has(inst.assembly))groups.set(inst.assembly,[]);
        groups.get(inst.assembly).push(inst.id);
      }
      return [...groups].map(([a,ids])=>(p.mixed?labels[i]+"　":"")+a+"　"+ids.join("、")).join("\n");
    }).join("\n");
    return [p.position,p.count,p.mixed?"有差异":p.count===1?"单件":"一致",labels.join(" / "),
      p.results.filter(g=>g.role==="待核").reduce((n,g)=>n+g.instances.length,0),detail].map(safe);
  });
  audit.getRange("A2:F"+end).values=values;
  audit.tables.add("A1:F"+end,true,"PartMarkAudit").style="TableStyleLight9";
  [138,92,112,226,118,600].forEach((width,i)=>audit.getCell(0,i).format.columnWidthPx=width);
  const cells=audit.getRange("A2:F"+end);
  cells.format.font={name:"Microsoft YaHei",size:10,color:"#203a42"};
  cells.format.verticalAlignment="center";cells.format.wrapText=true;cells.format.autofitRows();
  audit.getRange("A1:F1").format.rowHeightPx=34;
  audit.freezePanes.freezeRows(1);
}
wb.recalculate();
const check=await wb.inspect({kind:"table",range:"逐件角色复核!A4:F6",include:"values",tableMaxRows:3,tableMaxCols:6});
console.log(check.ndjson);
if(process.env.REVIEW_PREVIEW) {
  const png=await wb.render({sheetName:sheet.name,range:"A1:L6",scale:1});
  await fs.writeFile(process.env.REVIEW_PREVIEW,Buffer.from(await png.arrayBuffer()));
}
const file=await SpreadsheetFile.exportXlsx(wb);await file.save(output);
// Excel needs move-and-size anchors to hide each picture with its filtered row.
const zip=await JSZip.loadAsync(await fs.readFile(output));
const drawing="xl/drawings/drawing1.xml";
const xml=await zip.file(drawing).async("string");
let pictureCount=0;
const normalized=xml.replace(/<xdr:twoCellAnchor\b[^>]*>[\s\S]*?<\/xdr:twoCellAnchor>/g, anchor=>{
  const index=Number(anchor.match(/<xdr:row>(\d+)<\/xdr:row>/)[1])-4;
  const id=rows[index].id.replaceAll("&","&amp;").replaceAll('"',"&quot;").replaceAll("<","&lt;");
  pictureCount++;
  return anchor.replace(/<xdr:twoCellAnchor[^>]*>/,'<xdr:twoCellAnchor editAs="twoCell">')
               .replace(/(<xdr:cNvPr\b[^>]*\bname=")[^"]*"/,(_,prefix)=>prefix+"Tekla-"+id+'"');
});
if(pictureCount!==rows.length) throw Error("Excel 图片与实例数不一致");
zip.file(drawing,normalized);await fs.writeFile(output,await zip.generateAsync({type:"nodebuffer",compression:"DEFLATE"}));
console.log("Instances="+rows.length+" Pending="+pending+" Workbook="+output);
