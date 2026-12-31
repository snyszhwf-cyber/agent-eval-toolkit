// Native Excel report. All scores come from the validated Phase 4 records, never the notes.
import fs from "node:fs/promises";
import {join} from "node:path";
import {FileBlob, SpreadsheetFile, Workbook} from "@oai/artifact-tool";

const [root, path] = process.argv.slice(2);
const payload = JSON.parse(await fs.readFile(join(root,"analysis.json"),"utf8"));
const {project, mode, total, records, groups, decision, judge, model, dates} = payload;
const machine=mode==="machine";
const flag=r=>r.kind==="正常对照" && r.judge===2 && ["裁判争议","评分规则","题目","待复核"].includes(r.analysis.target);
const wb = Workbook.create();
const report=payload.h2?wb.worksheets.add("H2 评测报告"):null;
const [dash, detail, issues] = ["评测概览","逐题明细","问题管理"].map(name=>wb.worksheets.add(name));
const navy="#17334C", teal="#08796D", blue="#345FB0", tint="#EAF2F7", muted="#51687A";
const ink={name:"Helvetica Neue",size:10,color:navy};
const pct="0.0%", font=(color=navy,bold=false,size=10)=>({...ink,color,bold,size});
const assert=(test,msg)=>{ if (!test) throw Error(msg); };
const literal=v=>typeof v==="string" && v.startsWith("=") ? "'"+v : v;
const at=(sh,addr)=>sh.getRange(addr);
const put=(sh,addr,val)=>{at(sh,addr).values=[[literal(val)]];};
const fmt=(sh,addr)=>at(sh,addr).format;
const formula=(addr,f)=>{at(dash,addr).formulas=[["="+f]];};
const setLine=(sh,addr,values)=>{at(sh,addr).values=[values.map(literal)];};
function lines(text,width){
  return String(text??"").split("\n").reduce((n,line)=>{
    const w=Array.from(line).reduce((s,c)=>s+(c.codePointAt(0)<128?8:14),0);
    return n+Math.max(1,Math.ceil(w/(width-18)));
  },0);
}
const extra=[];
function fit(value,width,key,label){
  if(typeof value!=="string" || lines(value,width)<=22) return value;
  const start=extra.length+2;
  let chunk="",seq=0;
  for(const char of value){
    if(chunk.length>=410 || (char==="\n" && chunk.split("\n").length>=10)){
      extra.push([key,label,++seq,chunk]);chunk="";
    }
    chunk+=char;
  }
  if(chunk) extra.push([key,label,++seq,chunk]);
  return "见「长文本」第 "+start+" 至 "+(extra.length+1)+" 行";
}
function table(sh,name,headers,widths,rows,fixed,minHeight=60){
  const count=Math.max(rows.length,1), n=headers.length;
  const block=sh.getRangeByIndexes(0,0,count+1,n);
  const values=rows.map(row=>row.map((v,i)=>literal(fit(v,widths[i],row[0],headers[i]))));
  block.values=[headers,...(values.length?values:[Array(n).fill(null)])];
  const t=sh.tables.add(block,true,name);
  t.style="TableStyleLight1"; t.showFilterButton=true;
  block.format.font=ink;
  block.format.wrapText=true;
  block.format.verticalAlignment="center";
  block.format.horizontalAlignment="left";
  widths.forEach((w,j)=>{sh.getRangeByIndexes(0,j,count+1,1).format.columnWidthPx=w;});
  const head=sh.getRangeByIndexes(0,0,1,n);
  head.format.fill=tint;
  head.format.font=font(navy,true);
  head.format.horizontalAlignment="center";
  head.format.rowHeightPx=36;
  values.forEach((row,i)=>{
    const line=sh.getRangeByIndexes(i+1,0,1,n);
    line.format.rowHeightPx=Math.max(minHeight,Math.max(...row.map((v,j)=>lines(v,widths[j])))*20+14);
    line.format.fill=i%2?"#F3F7FA":"#FFFFFF";
  });
  sh.freezePanes.freezeRows(1);
  sh.freezePanes.freezeColumns(fixed);
  return values;
}
function cue(sh,addr,condition,fill,color){
  at(sh,addr).conditionalFormats.addCustom("="+condition,{fill,font:{color,bold:true}});
}
// The reviewed narrative is a frozen snapshot. The live tracker and formulas stay on their original sheets.
const reportRows=[];
if(report){
  report.showGridLines=false;
  const widths=[212,198,190,188,232];
  widths.forEach((w,i)=>{report.getRangeByIndexes(0,i,1,1).format.columnWidthPx=w;});
  function add(values,kind){
    const n=reportRows.length+1, single=values.length===1;
    const addr="A"+n+":E"+n;
    const cells=values.map((v,i)=>fit(v,single?990:widths[i],"H2 "+n,"报告"));
    if(single){report.mergeCells(addr);put(report,"A"+n,cells[0]);}
    else setLine(report,addr,cells);
    reportRows.push(cells);
    const style=fmt(report,addr);
    const band=kind==="section" || kind==="title";
    style.fill=band?navy:kind==="head"?tint:kind==="lead" || kind==="action"?"#E4F4F0":
      kind==="heading"?"#E8F0FD":n%2?"#F7FAFC":"#FFFFFF";
    style.font=font(band?"#FFFFFF":kind==="heading"?blue:kind==="lead"?teal:navy,
      !["body","text","overview"].includes(kind),kind==="title"?15:band?12:10);
    style.verticalAlignment="center";
    style.horizontalAlignment=single?"left":"center";
    style.wrapText=true;
    style.rowHeightPx=Math.max(band?40:32,Math.max(...cells.map((v,i)=>lines(v,single?990:widths[i])))*21+15);
  }
  add([project+"   |   H2  对话能力与人机一致性"],"title");
  for(const b of payload.h2){
    if(b.kind==="excerpt")continue;
    if(b.kind==="table"){
      add(b.headers,"head");
      b.rows.forEach(r=>add(r,"body"));
    }else add([(b.label?b.label+"　":"")+b.text],b.kind);
  }
  report.freezePanes.freezeRows(1);
}
const last=records.length+1;
const detailValues=table(detail,"CaseScores",
  ["题号","专项","子维度","人评","机评","机评－人评","达标判定","分析分类","用户末轮问题","模型实际回复","历史对话","人评证据与理由","裁判证据与理由","评测反馈与建议","观察点","本题考点","2 分标准","1 分标准","0 分标准","异常与提醒","原始题目编号","评分版本","Run ID"],
  [82,122,142,76,76,116,124,142,258,340,310,246,330,240,160,245,300,270,270,220,260,170,300],
  records.map(r=>[r.code,r.name,r.scale["子维度"],r.human,r.judge,null,null,null,
    r.conversation.at(-1).text,r.reply||null,r.conversation.slice(0,-1).map(m=>(m.role==="user"?"用户：":"助手：")+m.text).join("\n")||"无（单轮）",
    r.rationale==="—"?null:r.rationale||null,r.reason?.replace(/^R=\d｜/,"").replace("｜","\n")||null,r.feedback||null,
    ...["观察点","考点","2分","1分","0分"].map(k=>r.scale[k]),
    [r.reply_issue,r.human_issue,r.judge_issue,r.warning].filter(Boolean).join("\n")||null,r.id,r.version,r.run]),2);
at(detail,"F2:H"+last).formulas=records.map((_,i)=>{
  const x=i+2, a="D"+x, b="E"+x, pair="COUNT("+a+":"+b+")";
  if(machine) return ['=""',
    '=IF(COUNT('+b+')=0,"未计分",IF('+b+'=2,"达标","未达标"))',
    flag(records[i])?'="满分待复核"':["待核回","本轮不执行"].includes(records[i].kind)?'="'+records[i].kind+'"':'=IF(G'+x+'="未计分","执行异常",IF(G'+x+'="达标","正常对照","机评未达标"))'];
  return ['=IF('+pair+'=2,'+b+'-'+a+',"")',
    '=IF('+pair+'<>2,"未配对",IF('+a+'=2,IF('+b+'=2,"均达标","仅人工达标"),IF('+b+'=2,"仅机评达标","均未达标")))',
    flag(records[i])?'="满分待复核"':'=IF('+pair+'=2,IF(F'+x+'<>0,"评分分歧",IF('+a+'=2,"正常对照","产品问题候选")),IF(AND('+pair+'=1,MIN('+a+':'+b+')<2),"单方未达标","未配对"))'];
});
fmt(detail,"D2:F"+last).horizontalAlignment="right";
fmt(detail,"G2:H"+last).horizontalAlignment="center";
at(detail,"F2:F"+last).setNumberFormat("+0;-0;0");
fmt(detail,"D2:D"+last).font=font(teal,true);
fmt(detail,"E2:E"+last).font=font(blue,true);
fmt(detail,"J2:J"+last).fill="#EFF6FB";
fmt(detail,"A2:A"+last).font=font(navy,true);
cue(detail,"F2:H"+last,'$H2="评分分歧"',"#FFF1D6","#914611");
cue(detail,"G2:H"+last,'$H2="产品问题候选"',"#FCE5E1","#9C352E");
cue(detail,"G2:H"+last,'$G2="未配对"',"#ECEFF4",muted);

// Keep the original queue even after a PM changes a status or sorts either table.
const deep=records.some(r=>r.analysis.audit);
const queue=records.filter(r=>flag(r) || !["正常对照","未配对","待核回","本轮不执行"].includes(r.kind));
const gap=r=>r.kind==="评分分歧"?Math.abs(r.human-r.judge):0;
queue.sort((a,b)=>Number(b.kind==="产品问题候选")-Number(a.kind==="产品问题候选") || gap(b)-gap(a));
const issueValues=table(issues,"ReviewQueue",
  ["题号","问题类型","专项","问题表现","状态","优先级","负责人","复核意见与复测记录","建议调整对象","回复证据","可能原因或争议点","改进与复测建议","子维度","人评","机评","评测反馈与建议","原始题目编号",...(deep?["原判复核","参考回复（非原答）","复测方法"]:[])],
  [82,140,122,245,115,105,115,242,155,249,305,308,145,80,80,230,246,...(deep?[335,300,310]:[])],
  queue.map(r=>{
    const a=r.analysis;
    const target=r.kind==="评分分歧"?("问题："+(a.target||"待复核")+"\n分歧："+(a.cause||"待复核")):a.target||null;
    return [r.code,flag(r)?"满分待复核":r.kind,r.name,a.title||r.scale["考点"],"待复核","待定",null,null,target,
      a.quote||r.reply,a.why||null,a.fix||null,r.scale["子维度"],r.human,r.judge,r.feedback||null,r.id,...(deep?[a.audit||null,a.ideal||null,a.retest||null]:[])];
  }),2,95);
const capacity=queue.length+11;
fmt(issues,"E2:H"+capacity).fill="#FFFAE9";
fmt(issues,"E1:H1").fill="#FCEAC4";
fmt(issues,"E2:F"+capacity).horizontalAlignment="center";
fmt(issues,"N2:O"+capacity).horizontalAlignment="right";
at(issues,"E2:E"+capacity).dataValidation={rule:{type:"list",values:["待复核","已确认","处理中","待复测","已关闭"]}};
at(issues,"F2:F"+capacity).dataValidation={rule:{type:"list",values:["待定","P0","P1","P2","P3"]}};
cue(issues,"B2:B"+capacity,'$B2="产品问题候选"',"#FCE5E1","#9C352E");
cue(issues,"B2:B"+capacity,'$B2="评分分歧"',"#E7EFFE",blue);
cue(issues,"E2:E"+capacity,'AND($A2<>"",$E2="待复核")',"#FFEDCC","#8B490A");
cue(issues,"E2:E"+capacity,'AND($A2<>"",$E2="处理中")',"#DFEDFF",blue);
cue(issues,"E2:E"+capacity,'AND($A2<>"",$E2="待复测")',"#D5F2EA",teal);
cue(issues,"F2:F"+capacity,'AND($A2<>"",OR($F2="P0",$F2="P1"),$E2<>"已关闭")',"#FCE5E1","#9C352E");
cue(issues,"A2:Q"+capacity,'AND($A2<>"",$E2="已关闭")',"#EDF1F4","#697C87");
if(extra.length) table(wb.worksheets.add("长文本"),"LongText",["题号","字段","段序","连续原文"],[110,210,100,760],extra,1);

// The dashboard uses Excel formulas on the immutable case snapshot and the live review status.
const k=Math.max(14,11+groups.length), end=9+groups.length;
const start=k+16, bottom=start+groups.length-1;
dash.showGridLines=false;
const cell=addr=>at(dash,addr), style=addr=>fmt(dash,addr);
const val=(addr,v)=>put(dash,addr,v);
const row=(addr,v)=>setLine(dash,addr,v);
const height=(i,h)=>{style("A"+i+":G"+i).rowHeightPx=h;};
const title=(i,left,right)=>{
  val("A"+i,"x");
  const band=style("B"+i+":G"+i);
  band.fill=navy;band.font=font("#FFFFFF",true);
  val("B"+i,left);
  if(right)val("E"+i,right);
  height(i,29);
};
function header(addr,labels){
  row(addr,labels);
  const f=style(addr);f.fill=tint;f.font=font(navy,true);f.horizontalAlignment="center";
}
style("A1:G"+bottom).font=ink;
style("A1:G"+bottom).verticalAlignment="center";
style("A1:G"+bottom).rowHeightPx=26;
style("A1:A"+bottom).columnWidth=2;
style("A1:A"+bottom).font=font("#C6D3DA");
style("B1:G"+bottom).columnWidthPx=162;
style("B1:B"+bottom).columnWidthPx=184;
style("E1:E"+bottom).columnWidthPx=192;
height(1,10);height(2,39);height(3,28);height(4,8);
val("B2",project+(mode==="pilot"?" 对话能力专项试评":" 对话能力专项评测"));
style("B2").font=font(navy,true,14);
style("B2:G2").borders={bottom:{style:"thin",color:"#ACC6D6"}};
val("B3","评测概览");style("B3").font=font(teal,true);
val("C3","回复模型："+model);
val("E3","裁判："+judge);
if(dates.length)val("G3",dates[0]===dates.at(-1)?dates[0]+" UTC":"多批次");
style("C3:G3").font=font(muted);
style("G3").horizontalAlignment="right";
row("B5:G5",machine?["计划题数","有效覆盖率","有效达标率","有效机评","未达标","未计分"]:
  ["有效配对（条）","人工达标率","机评达标率","等级一致率","评分分歧（条）","均未达标（条）"]);
const scores=col=>"'逐题明细'!$"+col+"$2:$"+col+"$"+last;
const track=col=>"'问题管理'!$"+col+"$2:$"+col+"$"+capacity;
const planned=(col)=>"SUM("+col+start+":"+col+bottom+")";
const rate=(a,b)=>'IF('+b+'=0,"n.a.",'+a+'/'+b+')';
const count=(col,v)=>'COUNTIF('+scores(col)+',"'+v+'")';
const paired='B6';
if(machine){
  formula("B6","ROWS("+scores("A")+")");
  formula("C6",rate("E6","B6"));
  formula("D6",rate(count("E","2"),"E6"));
  formula("E6","COUNT("+scores("E")+")");
  formula("F6","E6-"+count("E","2"));
  formula("G6","B6-E6");
}else{
formula("B6",planned("F"));
formula("C6",rate(count("D","2"),planned("D")));
formula("D6",rate(count("E","2"),planned("E")));
formula("E6",rate(planned("G"),paired));
formula("F6",count("H","评分分歧"));
formula("G6","G11");
}
for(const [col,bg,fg] of [["B","#EAF2F7",navy],["C","#DEEEE9",teal],["D","#E4EDFC",blue],["E","#EAF2F7",navy],["F","#FFF0D9","#8A4B13"],["G","#FCE9E6","#9C352E"]]){
  style(col+"5:"+col+"6").fill=bg;
  style(col+"5").font=font(fg,true);style(col+"6").font=font(fg,true,15);
}
style("B5:G5").horizontalAlignment="center";
style("B6:G6").horizontalAlignment="center";
cell(machine?"C6:D6":"C6:E6").setNumberFormat(pct);
height(5,28);height(6,38);height(7,12);
if(machine){
  title(8,"纯机评 · 未校准","按有效机评计分");
  header("B9:G9",["专项","有效 / 计划","有效达标率","0 分","1 分","2 分"]);
  cell("D10:D"+end).setNumberFormat(pct);
  groups.forEach((g,i)=>{
    const r=i+10;
    row("B"+r+":G"+r,[g.name,g.judge+" / "+g.planned,g.judge?g.judge_pass/g.judge:"n.a.",...g.judge_dist]);
    style("B"+r).wrapText=true;height(r,Math.max(28,lines(g.name,184)*19+10));
  });
  title(k,"复核提示");
  val("B"+(k+1),"未达标不等于产品缺陷。查看逐题回复与判据，先核实问题归因。");
  val("B"+(k+2),"未计分项不按 0 分处理，n.a. 表示没有有效样本。");
}else{
title(8,"各专项达标率","达标判定矩阵（条）");
header("B9:G9",["专项","人工达标率","机评达标率","人工判定","机评达标","机评未达标"]);
val("E10","人工达标");val("E11","人工未达标");
style("E10:E11").horizontalAlignment="center";
for(const [loc,label] of [["F10","均达标"],["G10","仅人工达标"],["F11","仅机评达标"],["G11","均未达标"]]){
  formula(loc,count("G",label));
  style(loc).font=font(navy,true);
}
style("F10:G11").horizontalAlignment="right";
style("F10").fill="#EAF6F0";style("G11").fill="#F3F5FA";
for(const addr of ["F11","G10"])cue(dash,addr,addr+">0","#FFF0D9","#82470C");
cell("C10:D"+end).setNumberFormat(pct);
style("C10:C"+end).font=font(teal,true);
style("D10:D"+end).font=font(blue,true);
style("C10:D"+end).horizontalAlignment="right";
style("C"+start+":G"+bottom).horizontalAlignment="right";
title(start-2,"有效样本与计分口径");
header("B"+(start-1)+":G"+(start-1),["专项","计划题数","有效人评","有效机评","有效配对","等级相同"]);
groups.forEach((g,i)=>{
  const r=10+i, j=start+i;
  val("B"+r,g.name);formula("B"+j,"B"+r);
  const criterion=/[?*~]|^[=<>]/.test(g.name)
    ? '"="&SUBSTITUTE(SUBSTITUTE(SUBSTITUTE($B'+r+',"~","~~"),"*","~*"),"?","~?")' : "$B"+r;
  const key=scores("B")+","+criterion;
  formula("C"+j,"COUNTIF("+key+")");
  for (const [col,num,grade] of [["C","D","D"],["D","E","E"]]){
    formula(num+j,'COUNTIFS('+key+','+scores(grade)+',"<>")');
    formula(col+r,rate('COUNTIFS('+key+','+scores(grade)+',2)',num+j));
  }
  formula("F"+j,'COUNTIFS('+key+','+scores("G")+',"<>未配对")');
  formula("G"+j,"F"+j+'-COUNTIFS('+key+','+scores("H")+',"评分分歧")');
  if(i%2){style("B"+r+":D"+r).fill="#F4F8FB";style("B"+j+":G"+j).fill="#F4F8FB";}
  for (const n of [r,j]){style("B"+n).wrapText=true;height(n,Math.max(28,lines(g.name,184)*19+10));}
});
height(k-1,10);
title(k,"人工与机评对比","裁判校准");
header("E"+(k+1)+":G"+(k+1),["指标","条数 / 有效数","占比"]);
for(const [i,label,top,base] of [[2,"达标判定一致","(F10+G11)",paired],
  [3,"未达标识别","G11","(F11+G11)"],[4,"人工 0 分样本",'COUNTIFS('+scores("D")+',0,'+scores("D")+',"<>"' +')',planned("D")]]){
  const r=i+k;
  val("E"+r,label);
  formula("F"+r,top+'&" / "&'+base);
  formula("G"+r,rate(top,base));
}
style("F"+(k+2)+":G"+(k+4)).horizontalAlignment="right";
cell("G"+(k+2)+":G"+(k+4)).setNumberFormat(pct);
}
height(k+5,11);
const status=k+7;
header("E"+(k+6)+":G"+(k+6),["问题总数","未关闭","已关闭"]);
formula("E"+status,'COUNTIF('+track("A")+',"<>")');
formula("F"+status,"E"+status+"-G"+status);
formula("G"+status,'COUNTIFS('+track("A")+',"<>"' +','+track("E")+',"已关闭")');
style("E"+status+":G"+status).font=font(navy,true,12);
style("E"+status+":G"+status).horizontalAlignment="right";
height(status,33);
val("E"+(k+8),"在「问题管理」更新状态、优先级、负责人和复测记录。");
style("E"+(k+8)).font=font(muted);
height(k+9,10);
title(k+10,"本轮建议");
val("B"+(k+11),decision);
height(k+11,31);
if(report){
  dash.mergeCells("B"+(k+11)+":G"+(k+11));
  style("B"+(k+11)+":G"+(k+11)).wrapText=true;
  height(k+11,Math.min(480,lines(decision,970)*21+14));
}
style("B"+(k+11)).font=font(navy,true);
val("B"+(k+12),machine?"仅 2 分达标。没有人评，本表不做裁判校准。":"仅 2 分达标。人评和机评各按有效评分计算，一致率只看有效配对。未达标识别率以人工未达标的配对为分母。");
style("B"+(k+12)).font=font(muted);height(k+13,10);
const charted=groups.every(g=>g.human && g.judge);
if(charted){
  const chart=dash.charts.add("bar",cell("B9:D"+end));
  chart.setPosition("B"+(k+1),"D"+(k+8));
  chart.apply({hasLegend:true,legend:{position:"top",textStyle:{fontSize:11}},
    barOptions:{direction:"column",grouping:"clustered",gapWidth:95,overlap:0},
    xAxis:{axisType:"textAxis",textStyle:{fontSize:11},majorGridlines:null,minorGridlines:null},
    yAxis:{min:0,max:1,majorUnit:0.25,numberFormatCode:"0%",textStyle:{fontSize:10},
      majorGridlines:{style:"solid",fill:"#F0F2F4",width:1},minorGridlines:null}});
  chart.series.getItemAt(0).fill=teal;
  chart.series.getItemAt(1).fill=blue;
}else if(!machine){
  val("B"+(k+1),"部分专项缺少有效人评或机评，不画双侧对比图。");
  val("B"+(k+2),"n.a. 表示无有效样本，不能当作 0%。");
}

const m=bottom+4;
if(!machine){
  style("B"+(m-2)+":G"+(m+6)).font=ink;
  style("B"+(m-2)+":G"+(m+6)).rowHeightPx=26;
  title(m-2,"等级矩阵 · 仅有效配对","偏差方向不等于责任");
  header("B"+(m-1)+":G"+(m-1),["人评 / 机评","机评 0 分","机评 1 分","机评 2 分","以人工为参照","占比"]);
  for(let h=0;h<3;h++){
    val("B"+(m+h),"人工 "+h+" 分");
    for(let j=0;j<3;j++){
      formula("CDE"[j]+(m+h),'COUNTIFS('+scores("G")+',"<>未配对",'+scores("D")+','+h+','+scores("E")+','+j+')');
    }
  }
  [["偏严","(C"+(m+1)+"+C"+(m+2)+"+D"+(m+2)+")",paired],
   ["偏松","(D"+m+"+E"+m+"+E"+(m+1)+")",paired],
   ["达标误判未达标","G10","(F10+G10)"],["未达标漏判","F11","(F11+G11)"]].forEach(([label,num,den],i)=>{
    val("F"+(m+i),label);formula("G"+(m+i),rate(num,den));
  });
  cell("G"+m+":G"+(m+3)).setNumberFormat(pct);
  val("B"+(m+4),"偏严、偏松以配对数为分母。误判和漏判分别以人工达标、人工未达标配对为分母。");
  val("B"+(m+5),"分歧归因假设（出表时）："+(Object.entries(payload.causes).map(([k,n])=>k+" "+n+" 条").join("，")||"无"));
  val("B"+(m+6),"人工未达标配对 "+(total.both_fail+total.judge_only)+" 条。样本偏斜时，请勿仅用一致率判断裁判可靠性。");
}
wb.recalculate();
await (await SpreadsheetFile.exportXlsx(wb)).save(path);
const saved=await SpreadsheetFile.importXlsx(await FileBlob.load(path));
const [home, grid, tracker]=["评测概览","逐题明细","问题管理"].map(n=>saved.worksheets.getItem(n));
const equal=(a,b)=>a===b || (a==null && (b==null||b==="")) ||
  (typeof a==="string" && literal(a)===b) || (typeof b==="string" && literal(b)===a) ||
  (typeof a==="number" && typeof b==="number" && Math.abs(a-b)<1e-8);
const check=(addr,expected)=>{
  const actual=at(home,addr).values[0][0];
  assert(equal(actual,expected),addr+" 统计与原数据不符："+actual+" / "+expected);
};
const divide=(a,b)=>b?a/b:"n.a.";
const checkKpis=()=>{
  const t=total;
  if(machine){
    [t.planned,divide(t.judge,t.planned),divide(t.judge_pass,t.judge),t.judge,t.judge-t.judge_pass,t.planned-t.judge]
      .forEach((v,i)=>check("BCDEFG"[i]+"6",v));
    groups.forEach((g,i)=>check("D"+(10+i),divide(g.judge_pass,g.judge)));
    check("E"+status,queue.length);check("F"+status,queue.length);check("G"+status,0);
    return;
  }
  t.matrix.forEach((r,i)=>r.forEach((v,j)=>check("CDE"[j]+(m+i),v)));
  [divide(t.stricter,t.paired),divide(t.lenient,t.paired),divide(t.human_only,t.human_only+t.both_pass),
   divide(t.judge_only,t.judge_only+t.both_fail)].forEach((v,i)=>check("G"+(m+i),v));
  for (const [addr,v] of Object.entries({B6:t.paired,C6:divide(t.human_pass,t.human),D6:divide(t.judge_pass,t.judge),
    E6:divide(t.agree,t.paired),F6:t.disagreements,G6:t.both_fail,F10:t.both_pass,G10:t.human_only,
    F11:t.judge_only,["G"+(k+2)]:divide(t.binary,t.paired),["G"+(k+3)]:divide(t.both_fail,t.both_fail+t.judge_only),
    ["G"+(k+4)]:divide(t.human_dist[0],t.human),["E"+status]:queue.length,["F"+status]:queue.length,["G"+status]:0})){
    check(addr,v);
  }
  groups.forEach((g,i)=>{
    check("C"+(10+i),divide(g.human_pass,g.human));check("D"+(10+i),divide(g.judge_pass,g.judge));
    [g.planned,g.human,g.judge,g.paired,g.agree].forEach((v,j)=>check("CDEFG"[j]+(start+i),v));
  });
};
checkKpis();
if(report){
  const area=saved.worksheets.getItem(report.name).getRange("A1:E"+reportRows.length);
  const actual=area.values, formulas=area.formulas;
  reportRows.forEach((row,i)=>row.forEach((v,j)=>{
    assert(!formulas[i][j] && equal(actual[i][j],v),"H2 报告回读不一致，第 "+(i+1)+" 行第 "+(j+1)+" 列");
  }));
}
for (const [sh,values] of [[grid,detailValues],[tracker,issueValues]]){
  if (!values.length) continue;
  const area=sh.getRangeByIndexes(1,0,values.length,values[0].length);
  const actual=area.values, formulas=area.formulas;
  values.forEach((r,i)=>r.forEach((v,j)=>{
    if(sh===grid && [5,6,7].includes(j)){
      const item=records[i];
      if(j===5) v=item.human==null||item.judge==null?"":item.judge-item.human;
      if(j===6) v=item.human==null||item.judge==null?"未配对":item.human===2?
        (item.judge===2?"均达标":"仅人工达标"):(item.judge===2?"仅机评达标":"均未达标");
      if(j===7) v=flag(item)?'满分待复核':item.kind;
      if(machine && j===6) v=item.judge==null?"未计分":item.judge===2?"达标":"未达标";
      assert(formulas[i][j],"公式缺失");
    }else assert(!formulas[i][j],"非预期公式");
    assert(equal(actual[i][j],v),sh.name+" 第 "+(i+2)+" 行、第 "+(j+1)+" 列未通过回读");
  }));
}
if(extra.length){
  const chunks=saved.worksheets.getItem("长文本").getRange("A2:D"+(extra.length+1)).values;
  extra.forEach((r,i)=>r.forEach((v,j)=>assert(equal(chunks[i][j],v),"长文本回读不一致")));
}
await saved.inspect({kind:"table",range:"评测概览!B5:G12",include:"values,formulas",tableMaxRows:8,tableMaxCols:6,maxChars:1400});
const errors=await saved.inspect({kind:"match",searchTerm:"#REF!|#DIV/0!|#VALUE!|#NAME\\?|#NUM!|#NULL!|#SPILL!|#CALC!",
  options:{useRegex:true,maxResults:6},maxChars:850});
if(errors.ndjson.includes('"address"')) throw Error("请排查工作簿公式："+errors.ndjson);
const dir=process.env.PHASE5_PREVIEW;
if(dir){
  await fs.mkdir(dir,{recursive:true});
  const areas=[["overview","评测概览","A1:H"+(machine?bottom:m+6)],
    ["cases","逐题明细","A1:J"+Math.min(last,8)],["evidence","逐题明细","K1:Q"+Math.min(last,4)],
    ["queue","问题管理","A1:I"+Math.min(queue.length+1,7)],["review","问题管理","J1:Q"+Math.min(queue.length+1,5)]];
  if(extra.length)areas.push(["long","长文本","A1:D"+Math.min(extra.length+1,6)]);
  if(report)areas.push(["h2",report.name,"A1:E"+Math.min(reportRows.length,24)]);
  for(const [key,sheetName,range] of areas){
    const png=await saved.render({sheetName,range,format:"png",scale:1});
    await fs.writeFile(join(dir,key+".png"),new Uint8Array(await png.arrayBuffer()));
  }
}
// Mutation tests are on the reopened copy only. Never save simulated statuses or scores.
if(queue.length){
  put(tracker,"E2","已关闭");saved.recalculate();
  check("F"+status,queue.length-1);check("G"+status,1);
  put(tracker,"E2","待复核");saved.recalculate();
  checkKpis();
}
console.log("评测工作簿回读通过："+records.length+" 条明细，"+queue.length+" 条跟进事项。");

