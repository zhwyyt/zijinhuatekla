import fs from "node:fs/promises";
import { Workbook, SpreadsheetFile } from "@oai/artifact-tool";

const [page, output] = process.argv.slice(2);
if (!output) throw Error("Usage: node export_part_feature_workbook.mjs review.html output.xlsx");
const html = await fs.readFile(page, "utf8");
const { parts } = JSON.parse(html.match(/<script type="application\/json" id="source">(.*?)<\/script>/s)[1]);
const rows = parts.map(p => [
  p.assembly, p.mark, p.id, { MAIN: "是", OUTSIDE_BODY: "否", REVIEW: "待复核" }[p.state],
  p.features.shape, p.features.holes, p.features.form, p.profile, p.features.bevel, p.features.bevelReason,
]);
rows.sort((a,b) => a[0].localeCompare(b[0]) || a[1].localeCompare(b[1]) || a[2].localeCompare(b[2]));
const wb = Workbook.create();
const sheet = wb.worksheets.add("零件特征");
sheet.showGridLines = false;
sheet.getRange("A1:J1").merge();
sheet.getCell(0,0).values = [["T3 构件主材与零件特征"]];
sheet.getRange("A1:J1").format = { fill: "#183B45", font: { bold: true, size: 15, color: "#FFFFFF" } };
sheet.getRange("A1:J1").format.rowHeightPx = 35;
sheet.getRange("A2:J2").values = [["构件编号","零件编号","实例 ID","构件主材","外形","孔特征","基本形态","原生规格","剖口","剖口依据"]];
const last = rows.length+2;
sheet.getRange("A3:J"+last).values = rows;
sheet.getRange("A2:J"+last).format.font = {name:"Microsoft YaHei",size:10,color:"#183B45"};
sheet.getRange("A2:J"+last).format.wrapText = true;
for (const [i,width] of [145,120,105,78,72,380,190,160,82,400].entries()) {
  const col = String.fromCharCode(65+i);
  sheet.getRange(col+":"+col).format.columnWidthPx = width;
}
sheet.tables.add("A2:J"+last,true,"PartFeatureReview");
sheet.getRange("A2:J2").format = {fill:"#285B61",font:{bold:true,color:"#FFFFFF"}};
sheet.getRange("A3:J"+last).format.autofitRows();
sheet.freezePanes.freezeRows(2);
const file = await SpreadsheetFile.exportXlsx(wb);
await file.save(output);
