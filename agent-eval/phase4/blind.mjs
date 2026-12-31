// Version 2 is the only layout written. Match old forms by their complete original headings.
import fs from "node:fs/promises";
import { join } from "node:path";
import { FileBlob, SpreadsheetFile, Workbook } from "@oai/artifact-tool";
const [root, filled] = process.argv.slice(2);
const {rows, title, scope, version, strict} = JSON.parse(await fs.readFile(join(root,"blind.json"),"utf8"));
const name = "逐条盲评", longName = "长文本";
const file = join(root,"人工盲评表.xlsx");
const literal = v => typeof v === "string" && v.startsWith("=") ? "'"+v : v;
const norm = v => typeof v === "string" ? v.replace(/\r\n?/g,"\n") : v ?? null;
const same = (actual,wanted) => norm(actual) === norm(wanted) || norm(actual) === norm(literal(wanted));
const template = rows.every(row=>row[3]==null);
const first = 4, last = first+rows.length-1, address = "A3:J"+last;
const scores = "E"+first+":E"+last;
const progress = {E1:"=COUNTA("+scores+")", F1:"=COUNTBLANK("+scores+")"};
const modeLabel = required => (template ? "空白模板" : "人工盲评") + "（"+(required?"严格":"轻量")+"，"+rows.length+" 题）";
const widths = [62,220,196,266,104,380,205,207,248,210];
const legacyWidths = [150,348,195,275,100,188,216,192,222,223,222];
const legacyHeaders = ["题目编号","历史对话","末轮问题","待评回复","人评分","回复原文证据","评分理由","考点","2 分：达标","1 分：部分完成","0 分：核心不符"];
const binary = row => row[9].startsWith("不设中间分");

function lineCount(value, width) {
  return String(value ?? "").split("\n").reduce((n, line) => {
    const px = Array.from(line).reduce((a,c)=>a+(c.codePointAt(0)<128?8:15),0);
    return n+Math.max(1,Math.ceil(px/(width-16)));
  },0);
}

function layout(legacy, required) {
  const suffix = required ? "（必填）" : "（选填）";
  const headers = legacy ? legacyHeaders : ["序号","历史对话","用户末轮问题","待评回复","人评分","考点与评分标准",
    "回复原文证据"+suffix,"评分理由"+suffix,"评测反馈与建议（选填）","题目编号"];
  const id = legacy ? 0 : 9;
  const extra = [["题目编号","字段","段序","原文（按段序连读）"]];
  const visible = rows.map((r,i)=>{
    const criteria = [r[7], "【2分】"+r[8], binary(r) ? r[9] : "【1分】"+r[9], "【0分】"+r[10]].join("\n");
    const row = legacy ? r : [i+1,r[1],r[2],r[3],null,criteria,null,null,null,r[0]];
    return row.map((value,j)=>{
      if (j===id || typeof value!=="string" || lineCount(value,(legacy ? legacyWidths : widths)[j])<=24) return value;
      const start = extra.length+1;
      let part = "", n = 0, breaks = 0, seq = 0;
      for (const ch of norm(value)) {
        if (n===400 || breaks===10) {
          extra.push([r[0],headers[j],++seq,part]);
          part = ""; n = 0; breaks = 0;
        }
        part += ch;
        n++;
        if (ch==="\n") breaks++;
      }
      if (part) extra.push([r[0],headers[j],++seq,part]);
      return "见「长文本」第 "+start+(seq===1 ? "" : "–"+extra.length)+" 行，共 "+seq+" 段";
    });
  });
  return {visible,extra,headers,id};
}

async function read(path) {
  const book = await SpreadsheetFile.importXlsx(await FileBlob.load(path));
  const page = book.worksheets.getItem(name);
  const legacy = page.getRange("A1").values[0][0]===legacyHeaders[0];
  if (legacy && version.includes(" / B-")) throw Error("联合盲评须回收本批次原表，历史表请走冻结校准。");
  const height = legacy ? rows.length+1 : last;
  const area = page.getRange(legacy ? "A1:K"+height : "A1:J"+height);
  const matrix = area.values;
  const required = !legacy && matrix[0][3]===modeLabel(true);
  if (!legacy && (!same(matrix[0][0],title) || matrix[0][3]!==modeLabel(required) ||
                  !same(matrix[0][9]??"",version) || !same(matrix[1][0]??"",scope)))
    throw Error("表头、评测维度或评分版本不符，请核对原表。");
  const used = page.getUsedRange(true).values;
  if (used.length!==height || used[0].length!==matrix[0].length) throw Error("盲评表行列数不符。");
  // Only the two known, local progress counters may contain formulas. Never use them to score.
  area.formulas.forEach((row,i)=>row.forEach((formula,j)=>{
    if (!formula) return;
    if (legacy || i!==0 || formula!==progress[String.fromCharCode(65+j)+"1"])
      throw Error("盲评表含非预期公式，不能计分。");
  }));
  const {visible,extra,headers,id} = layout(legacy,required);
  if (extra.length>1) {
    const detail = book.worksheets.getItem(longName).getUsedRange(true);
    const parts = detail.values;
    if (parts.length!==extra.length || detail.formulas.flat().some(Boolean))
      throw Error("长文本缺段、增行或含公式，不能计分。");
    extra.forEach((row,i)=>{
      if (row.some((v,j)=>!same(parts[i][j],v)))
        throw Error("长文本与原始内容不一致，第 "+(i+1)+" 行："+row[0]);
    });
  }
  const byId = new Map(visible.map(row=>[row[id],row]));
  const editable = new Set(legacy ? [4,5,6] : [4,6,7,8]);
  const marks = [];
  const head = legacy ? 0 : first-2;
  if (headers.some((v,j)=>!same(matrix[head][j],v))) throw Error("盲评表列名不符。");
  for (let i=head+1;i<matrix.length;i++) {
    const row = matrix[i], key = row[id], wanted = byId.get(key);
    if (!wanted) throw Error("未知或重复题号："+key);
    wanted.forEach((v,j)=>{
      if (filled && editable.has(j)) return;
      if (!same(row[j],v)) throw Error("题面或回复不符，第 "+(i+1)+" 行："+headers[j]);
    });
    byId.delete(key);
    marks.push({id:key,grade:row[4],evidence:row[legacy?5:6],comment:row[legacy?6:7],feedback:legacy?null:row[8]});
  }
  if (byId.size) throw Error("题号不全");
  return {book,marks,strict:required};
}

if (filled) {
  const {marks,strict:required} = await read(filled);
  await fs.writeFile(join(root,"marks.json"),JSON.stringify({marks,strict:required}));
} else {
  const {visible,extra,headers} = layout(false,strict);
  const wb = Workbook.create();
  const sheet = wb.worksheets.add(name);
  const all = sheet.getRange(address);
  all.values = [headers,...visible].map(row=>row.map(literal));
  const table = sheet.tables.add(address,true,"BlindReview");
  table.style = "TableStyleLight1";
  table.showFilterButton = true;
  sheet.freezePanes.freezeRows(first-1);
  sheet.freezePanes.freezeColumns(1);
  sheet.showGridLines = false;
  sheet.tabColor = "#187764";
  const font = {name:"Helvetica Neue",size:10,color:"#243449"};
  const grid=sheet.getRange("A1:J"+last);
  grid.format.font=font;
  grid.format.verticalAlignment="center";
  grid.format.horizontalAlignment="left";
  grid.format.wrapText=true;
  widths.forEach((w,i)=>{sheet.getRangeByIndexes(0,i,last,1).format.columnWidthPx=w;});
  all.format.fill="#FFFFFF";
  all.format.borders={preset:"all",style:"thin",color:"#DCE5EB"};

  // Keep all instructions above the filterable table, in the frozen part of the sheet.
  const banner=sheet.getRange("A1:J1");
  banner.format.fill="#153D54";
  banner.format.font={...font,bold:true,color:"#FFFFFF",size:11};
  banner.format.rowHeightPx=Math.max(42, lineCount(title,465)*26+10);
  for (const span of ["A1:C1","G1:I1","A2:C2","D2:F2","G2:J2"]) sheet.mergeCells(span);
  const write=(key,v)=>{sheet.getRange(key).values=[[literal(v)]];};
  write("A1",title);
  sheet.getRange("A1").format.font={...font,bold:true,color:"#FFFFFF",size:14};
  write("D1",modeLabel(strict));
  write("G1",strict ? "评分时须附证据和理由，反馈选填" : "补充说明和反馈均可不填");
  write("J1",version);
  for (const [key,formula] of Object.entries(progress)) sheet.getRange(key).formulas=[[formula]];
  sheet.getRange("E1").setNumberFormat('"已填 "0');
  sheet.getRange("F1").setNumberFormat('"待评分 "0" 题"');
  sheet.getRange("E1:F1").format.fill="#126356";
  sheet.getRange("E1:F1").format.horizontalAlignment="center";
  const instructions=sheet.getRange("A2:J2");
  instructions.format.fill="#EDF4F8";
  instructions.format.rowHeightPx=Math.max(54,lineCount(scope,470)*19+12);
  write("A2",scope);
  write("D2", template ? "仅供预览。取得真实回复后，请使用新生成的人工盲评表评分。" :
        (strict?"在 E 列评分。打分后请填 G、H 列。":"只需在 E 列评分。0、1 分建议注明理由。")+
        "\n先查 0 分错误，再看是否达到 2 分。无法判断选“不可评”，空白表示未评。");
  write("G2","证据请摘录 D 列原话。0、1 分确实无证据时可写“缺失”。对判分标准有疑问、题面有歧义或发现其他问题，请写在 I 列。");
  const head=sheet.getRange("A3:J3");
  head.format.fill="#DCEBF5";
  head.format.font={...font,bold:true,color:"#153D54"};
  head.format.horizontalAlignment="center";
  head.format.rowHeightPx=35;
  sheet.getRange("A4:A"+last).format.horizontalAlignment="center";
  sheet.getRange("C4:C"+last).format.font={...font,bold:true};
  sheet.getRange("D4:D"+last).format.fill="#F2F7FC";
  sheet.getRange("F3").format.fill="#F1E7CB";
  sheet.getRange("F4:F"+last).format.fill="#FFFCF4";
  sheet.getRange("E3").format.fill="#B8E5D6";
  sheet.getRange("G3:I3").format.fill="#D9F0E9";
  sheet.getRange("G4:I"+last).format.fill="#F5FBF9";
  const input=sheet.getRange(scores);
  input.format.horizontalAlignment="center";
  input.format.font={...font,bold:true,size:12,color:"#075349"};
  input.format.fill="#DBF4EC";
  if (!template) {
    const alert={fill:"#FFEBCA",font:{color:"#864313"}};
    input.conditionalFormats.addCustom('=E4=""',alert);
    if (strict) sheet.getRange("G4:H"+last).conditionalFormats.addCustom(
      '=AND($E4<>"",$E4<>"不可评",G4="")',alert);
  }
  let longest = first, peak = 0, from = first;
  for (let i=first; i<=last; i++) {
    const two = binary(rows[i-first]);
    if (i===last || two !== binary(rows[i-first+1])) {
      sheet.getRange("E"+from+":E"+i).dataValidation = {rule:{type:"list",
        values:two ? ["0","2","不可评"] : ["0","1","2","不可评"]}};
      from=i+1;
    }
    const h=Math.max(88,Math.max(...visible[i-first].map((v,j)=>lineCount(v,widths[j])))*20+15);
    sheet.getRangeByIndexes(i-1,0,1,widths.length).format.rowHeightPx=h;
    if (h>peak) {peak=h;longest=i;}
  }
  if (extra.length>1) {
    const detail=wb.worksheets.add(longName);
    const block=detail.getRange("A1:D"+extra.length);
    block.values=extra.map(row=>row.map(literal));
    block.format.font=font;
    block.format.wrapText=true;
    block.format.verticalAlignment="center";
    const detailWidths=[190,180,80,740];
    detailWidths.forEach((w,i)=>{detail.getRangeByIndexes(0,i,extra.length,1).format.columnWidthPx=w;});
    const top=detail.getRange("A1:D1");
    top.format.fill="#DCEBF5";
    top.format.font={...font,bold:true,color:"#153D54"};
    top.format.rowHeightPx=35;
    detail.freezePanes.freezeRows(1);
    detail.freezePanes.freezeColumns(1);
    for (let i=1;i<extra.length;i++) {
      const h=Math.max(...extra[i].map((v,j)=>lineCount(v,detailWidths[j])));
      detail.getRangeByIndexes(i,0,1,4).format.rowHeightPx=Math.max(60,h*20+20);
    }
  }
  wb.recalculate();
  await (await SpreadsheetFile.exportXlsx(wb)).save(file);
  const {book}=await read(file);
  await book.inspect({kind:"region",sheetId:name,range:"A1:J"+Math.min(5,last),maxChars:850});
  const errors = await book.inspect({kind:"match",searchTerm:"#REF!|#DIV/0!|#VALUE!|#N/A|#NAME\\?|#NUM!|#NULL!",
    options:{useRegex:true,maxResults:6},maxChars:480});
  if (errors.ndjson.includes('"address"')) console.warn(errors.ndjson);
  const dir=process.env.PHASE4_PREVIEW;
  if (dir) {
    await fs.mkdir(dir,{recursive:true});
    if (extra.length>1) {
      const png=await book.render({sheetName:longName,range:"A1:D"+Math.min(4,extra.length),format:"png",scale:1});
      await fs.writeFile(join(dir,"detail.png"),new Uint8Array(await png.arrayBuffer()));
    }
    for (const [key,range] of [["form","A1:F"+Math.min(last,6)],["scale","G1:J"+Math.min(last,5)],["long","A"+longest+":J"+longest]]) {
      const png=await book.render({sheetName:name,range,format:"png",scale:1});
      await fs.writeFile(join(dir,key+".png"),new Uint8Array(await png.arrayBuffer()));
    }
  }
  console.log("盲评表回读通过："+rows.length+" 题。");
}
