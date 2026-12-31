// Single review sheet for product owners. Never import PM decisions from this file.
import fs from "node:fs/promises";
import path from "node:path";
import { FileBlob, SpreadsheetFile, Workbook } from "@oai/artifact-tool";

const dir = process.argv[2];
const {cases} = JSON.parse(await fs.readFile(path.join(dir, "专项测试集.json"), "utf8"));
const headers = ["题目编号", "子维度", "历史对话", "末轮用户输入", "预期行为", "考点", "审核意见", "修改说明", "场景", "轮次", "来源", "来源定位"];
const widths = [158, 135, 354, 211, 240, 238, 102, 202, 98, 72, 132, 158];
const sourceNames = {CMT:"CMT-Eval", MT101:"MT-Bench-101", EXP:"中文表达标签", MAIN:"Loona 主集",
                     CHAT:"日常口语补充", CTRL:"中性对照", DRAFT:"本次新编"};
const rows = cases.map(c => {
  const cv = c.request_body.conversation;
  const history = cv.slice(0,-1).map(m => (m.role === "user" ? "用户：" : "助手：") + m.text).join("\n");
  const p = c.provenance;
  const focus = c.review.cue
    ? [c.review.tag + " · " + c.review.level, "线索：“" + c.review.cue + "”", "易错：" + c.review.miss].join("\n")
    : c.review.tag + "\n" + c.review.focus;
  return [c.case_id, c.review.dimension, history || "无（单轮）", cv.at(-1).text,
          c.review.expected, focus, null, null, c.scene, c.turns,
          (sourceNames[p.source] || p.source) + "\n" + p.origin, p.locator];
});
const wb = Workbook.create();
const name = "测试集审核";
const sheet = wb.worksheets.add(name);
const last = rows.length + 1;
const address = "A1:L" + last;
const range = sheet.getRange(address);
const data = [headers, ...rows];
const literal = v => typeof v === "string" && v.startsWith("=") ? "'" + v : v;
range.values = data.map(row => row.map(literal));
const table = sheet.tables.add(address, true, "CaseReview");
table.style = "TableStyleLight1";
table.showFilterButton = true;
sheet.freezePanes.freezeRows(1);
sheet.freezePanes.freezeColumns(1);
sheet.showGridLines = true;
sheet.tabColor = "#18776C";
const font = {name:"Helvetica Neue", size:10, color:"#20364B"};
range.format.font = font;
range.format.fill = "#FFFFFF";
range.format.wrapText = true;
range.format.verticalAlignment = "center";
range.format.horizontalAlignment = "left";
range.format.borders = {preset:"all",style:"thin",color:"#D8E2E8"};
widths.forEach((w,i) => {sheet.getRangeByIndexes(0,i,last,1).format.columnWidthPx = w;});
const head = sheet.getRange("A1:L1");
head.format.fill = "#D8E9F2";
head.format.font = {...font,bold:true,color:"#12384C"};
head.format.rowHeightPx = 34;
sheet.getRange("G1:H1").format.fill = "#C7E9DD";
sheet.getRange("G2:H"+last).format.fill = "#F0FAF6";
sheet.getRange("G2:G"+last).dataValidation = {rule:{type:"list",values:["保留","修改","替换"]}};
sheet.getRange("D2:D"+last).format.font = {...font,bold:true};
sheet.getRange("B2:B"+last).format.fill = "#F0F6FA";
sheet.getRange("J2:J"+last).format.horizontalAlignment = "center";
function lines(value, w) {
  return String(value ?? "").split("\n").reduce((sum, line) => {
    const px = Array.from(line).reduce((n, ch) => n + (ch.codePointAt(0) < 128 ? 8 : 15), 0);
    return sum + Math.max(1, Math.ceil(px / (w-14)));
  }, 0);
}
let tallest = 0, height = 0;
rows.forEach((row, i) => {
  const h = Math.max(...row.map((v, j) => lines(v, widths[j]))) * 20 + 15;
  if (h > 540) throw Error(row[0] + " 题面超出单行审核表可读长度，请调整题面或列宽。");
  sheet.getRangeByIndexes(i+1,0,1,headers.length).format.rowHeightPx = h;
  if (height < h) { tallest = i+2; height = h; }
});
wb.recalculate();
// The exporter may create a diagnostic alongside the file. Only publish the workbook.
const file = path.join(dir, "..", "测试集审核表.xlsx");
await (await SpreadsheetFile.exportXlsx(wb)).save(file);
const check = await SpreadsheetFile.importXlsx(await FileBlob.load(file));
const saved = check.worksheets.getItem(name);
const actual = saved.getRange(address).values;
data.forEach((row,i) => row.forEach((v,j) => {
  if ((actual[i][j] ?? null) !== v && actual[i][j] !== literal(v)) throw Error("回读不符：" + (i+1) + "/" + headers[j]);
}));
if (saved.getRange(address).formulas.flat().some(Boolean)) throw Error("审核表不应包含公式");
await check.inspect({kind:"region",sheetId:name,range:"A1:F"+Math.min(4,last),maxChars:800,tableMaxRows:4});
const errors = await check.inspect({kind:"match",searchTerm:"#REF!|#DIV/0!|#VALUE!|#N/A|#NAME\\?|#NUM!|#NULL!",
                                    options:{useRegex:true,maxResults:6},maxChars:480});
if (errors.ndjson.includes('"address"')) console.warn(errors.ndjson);
const previews = process.env.AGENT_EVAL_PREVIEW;
if (previews) {
  await fs.mkdir(previews,{recursive:true});
  for (const [key, area] of [["start","A1:H"+Math.min(4,last)],["long","A"+tallest+":L"+tallest]]) {
    const pic = await check.render({sheetName:name, range:area, scale:1, format:"png"});
    await fs.writeFile(path.join(previews,key+".png"),new Uint8Array(await pic.arrayBuffer()));
  }
}
await fs.rename(file, path.join(dir, "测试集审核表.xlsx"));
console.log("审核表回读通过：" + rows.length + " 条，" + headers.length + " 列。");
