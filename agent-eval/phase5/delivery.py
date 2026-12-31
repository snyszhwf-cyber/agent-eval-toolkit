"""Local views of a single reviewed batch, with optional paired human marks."""
from html import escape
import json
import re
from pathlib import Path
import shutil
import subprocess
from xml.etree import ElementTree as ET

from core.files import dump, require
from phase5.analyze import ratio, workbook_inputs, grouped, stats
from phase5 import h2
from phase5.feishu_chart import _fonts
from phase5.feishu_layout import block, line, table
from phase5.machine import summary


def overview_text(data):
    if data['mode']=='machine':
        return summary(data)
    s = stats(data['rows'])
    if h2.enabled(data):
        return h2.overview(s)
    n = s['paired']
    context = '试评校准' if data['mode']=='pilot' else '人机对照'
    if not n:
        return (f"{context}｜有效配对 0/{s['planned']}，人工达标 {ratio(s['human_pass'],s['human'],True)}，"
                f"机评达标 {ratio(s['judge_pass'],s['judge'],True)}。无有效配对，无法计算一致率。")
    return (f"{context}｜有效配对 {n}/{s['planned']}，人工达标 {ratio(s['human_pass'],s['human'],True)}，"
            f"机评达标 {ratio(s['judge_pass'],s['judge'],True)}，等级一致 {ratio(s['agree'],n,True)}，"
            f"达标一致 {ratio(s['binary'],n,True)}。评分分歧 {s['disagreements']} 条；"
            f"机评偏严 {ratio(s['stricter'],n,True)}，偏松 {ratio(s['lenient'],n,True)}。")


def calibration(view):
    s = view['total']
    matrix = [[f'人工 {i} 分',*map(str,row)] for i,row in enumerate(s['matrix'])]
    reasons = '、'.join(f'{k} {n} 条' for k,n in view['causes'].items()) or '无'
    bad = s['both_fail']+s['judge_only']
    text = (f"未达标识别 {ratio(s['both_fail'],bad,True)}，漏判 {ratio(s['judge_only'],bad,True)}，"
            f"达标误判 {ratio(s['human_only'],s['human_only']+s['both_pass'],True)}。"
            f"配对中人工未达标 {bad} 条，人工 0 分 {sum(s['matrix'][0])} 条。"
            f"分歧原因假设：{reasons}。样本偏斜时不能仅凭一致率判断裁判可靠性。")
    return ['仅有效配对','机评 0 分','机评 1 分','机评 2 分'],matrix,text


def score(n):
    return '—' if n is None else str(n)


def chart(groups, path):
    fonts = _fonts()
    if not fonts or len(groups)>12:
        return False
    from PIL import Image, ImageDraw, ImageFont
    face = ImageFont.truetype(fonts[0],32)
    if any(face.getlength(g['name'])>400 for g in groups):
        return False
    img = Image.new('RGB',(1560,110+len(groups)*106),'white')
    draw = ImageDraw.Draw(img)
    for x,label in [(20,'专项'),(446,'机评达标率'),(1160,'达标 / 有效')]:
        draw.text((x,40),label,font=face,fill='#38526B',anchor='lm')
    for i,g in enumerate(groups):
        y=140+i*106
        a,b=g['judge_pass'],g['judge']
        draw.text((20,y),g['name'],font=face,fill='#17344B',anchor='lm')
        draw.rounded_rectangle((446,y-20,1096,y+20),12,fill='#E6EDF3')
        if a:
            draw.rounded_rectangle((446,y-20,446+round(650*a/b),y+20),12,fill='#087D71')
        draw.text((1160,y),ratio(a,b,True),font=face,fill='#17344B',anchor='lm')
    img.save(path)
    return img.height//2


def feishu(folder,view,notes,overview,metrics=None):
    """Only +script init-draft and parse of our own local XML. No create/upload."""
    cli = shutil.which('lark-cli')
    require(cli,'未安装 lark-cli')
    def local(*args,stdin=None):
        response = subprocess.run([cli,'docs','+script','--command',*args,'--format','json'],
                                  cwd=folder,input=stdin,capture_output=True,encoding='utf-8',timeout=30)
        require(response.returncode==0,'飞书本地工具失败：'+args[0])
        return json.loads(response.stdout)['data']
    plan = dict(audience='产品与研发',reader_task='判断优先修复项和需要复核的判分',
                presentation_mode='rich',visual_plan=dict(reason='按专项对比原机评，列出跟进清单',blocks=[]))
    info = local('init-draft','--presentation-decision','-',stdin=json.dumps(plan,ensure_ascii=False))
    rel = Path(info['draft_path'])
    require(Path(info['cwd']).resolve()==folder.resolve() and not rel.is_absolute()
            and (folder/rel).resolve().is_relative_to(folder.resolve()),'飞书草稿目录不符')
    doc = ET.Element('doc')
    if view.get('h2'):
        block(doc,'title',view['project']+' 对话能力评测｜H2 产品表现与人机一致性')
        height = chart(view['groups'],folder/rel.parent/'rates.png')
        h2.feishu(doc,view['h2'])
        if height:
            # Place the chart before the first breakdown without exporting any local metadata.
            img = ET.Element('img',path='@./'+(rel.parent/'rates.png').as_posix(),width='780',
                             height=str(height),name='各专项机评达标率')
            doc.insert(list(doc).index(doc.find('table')),img)
    else:
        height = standard_content(doc,view,notes,overview,folder,rel)
    if metrics:
        from phase5.efficiency import summary as efficiency_text
        block(doc,'h1','执行与复用')
        block(doc,'p',efficiency_text(metrics))
    xml = '\n'.join(ET.tostring(c,encoding='unicode') for c in doc)
    ET.fromstring('<doc>'+xml+'</doc>')
    with (folder/rel).open('x',encoding='utf8') as f:
        f.write(xml)
    check = local('parse','--content','@./'+rel.as_posix())
    return dict(status=check['assessment']['status'],draft=rel.as_posix(),chart=bool(height),
                diagnostics=check.get('diagnostics',[]),published=False)


def standard_content(doc,view,notes,overview,folder,rel):
    joint = view['mode']!='machine'
    block(doc,'title',view['project']+' 对话能力评测｜'+('人机对照' if joint else '纯机评'))
    block(block(doc,'callout',emoji='💡',**{'background-color':'light-blue'}),'p',notes['decision'])
    block(doc,'p',overview)
    block(doc,'p',f"取答：{view['model']}　裁判：{view['judge']}　评测日期（UTC）：{'、'.join(view['dates']) or '未记录'}")
    block(doc,'p',notes['review_summary'])
    block(doc,'h1','各专项表现')
    height = chart(view['groups'],folder/rel.parent/'rates.png')
    if height:
        block(doc,'img',path='@./'+(rel.parent/'rates.png').as_posix(),width='780',height=str(height),name='各专项机评达标率')
    if joint:
        table(doc,['专项','人工达标','机评达标','等级一致'],[195,196,196,197],
              [[g['name'],ratio(g['human_pass'],g['human']),ratio(g['judge_pass'],g['judge']),
                ratio(g['agree'],g['paired'],True)] for g in view['groups']],center=(1,2,3))
        headers,body,comment = calibration(view)
        block(doc,'h1','人机一致性分析')
        table(doc,headers,[196]*4,body,center=(1,2,3))
        block(doc,'p',comment)
    else:
        table(doc,['专项','有效 / 计划','0 / 1 / 2 分','达标 / 有效'],[195,167,180,242],
              [[g['name'],ratio(g['judge'],g['planned']),' / '.join(map(str,g['judge_dist'])),
                ratio(g['judge_pass'],g['judge'],True)] for g in view['groups']],center=(1,2,3))
    for g,text in notes['findings'].items():
        line(doc,g+'：',text)
    breakdown = grouped(view['records'],lambda r:(r['name'],r['scale']['子维度']))
    details = [[name,sub,ratio(s['judge'],s['planned']),ratio(s['judge_pass'],s['judge'],True)]
               for (name,sub),s in breakdown.items()]
    if len(details)>len(view['groups']):
        block(doc,'h2','子维度机评表现')
        for i in range(0,len(details),20):
            table(doc,['专项','子维度','有效 / 计划','达标 / 有效'],[180,240,160,204],details[i:i+20],center=(2,3))
    block(doc,'h1','问题与争议复核')
    # No user conversation, internal IDs, paths or raw configuration. Only reviewed reply excerpts.
    rows = [[r['code'],(score(r['human'])+' / ' if joint else '')+score(r['judge']),
             a['target']+(' · 分歧：'+a['cause'] if a.get('cause') else ''),re.sub(r'^Q\d+\s*','',a['title']),a['fix']]
            for r in view['records'] for a in [r['analysis']] if a and a['target']!='正常对照']
    for i in range(0,len(rows),20):
        table(doc,['题号','人/机' if joint else '原分','归因','问题','建议'],[85,65,118,206,310],rows[i:i+20],center=(0,1))
    if not rows:
        block(doc,'p','没有需要跟进的已评分案例。')
    if rows:
        block(doc,'h1','逐题分析与复测方法')
    for r in view['records']:
        a = r['analysis']
        if not a or a['target']=='正常对照':
            continue
        title = re.sub(r'^Q\d+\s*','',a['title'])
        block(doc,'h2',r['code']+'｜'+title)
        kind = '满分待复核' if r['kind']=='正常对照' else r['kind']
        line(doc,'专项与归因：',r['name']+' · '+a['target']+' · '+kind)
        for field,label in [('quote','回复摘录'),('why','问题与影响'),('audit','原判复核'),
                            ('cause','人机分歧原因'),('ideal','参考改写（非实测）'),('retest','复测方法')]:
            if a.get(field):
                text = a[field]
                if field=='quote' and len(text)>140:
                    text = text[:140]+'…'
                line(doc,label+'：',text)
        if not a.get('retest'):
            line(doc,'复核建议：',a['fix'])
    exceptions = [r['code']+' '+(r.get('supplement') or ('未计分' if r['judge'] is None else '格式恢复'))
                  for r in view['records'] if r.get('supplement') or r.get('recovery') or r['judge'] is None]
    if exceptions:
        line(doc,'技术例外（单列核查）：','；'.join(exceptions))
    block(doc,'h1','复测安排')
    for action in notes['actions']:
        block(doc,'checkbox',action,done='false')
    block(doc,'p','仅 2 分达标；技术缺失不计零分。参考回复不属于真实取答。')
    return height


def views(folder,data,notes,project,metrics=None):
    view = workbook_inputs(data,notes,project)
    overview = overview_text(data)
    try:
        state = feishu(folder,view,notes,overview,metrics)
    except (ValueError,KeyError,OSError,ET.ParseError,subprocess.SubprocessError) as exc:
        state = dict(status='未通过本地预检',error=str(exc),published=False)
    dump(folder/'飞书草稿状态.json',state)
    dump(folder/'复核记录.json',notes)
    (folder/'评测看板.html').write_text(dashboard(view,notes,overview),encoding='utf8')


def standard_intro(view,notes,overview):
    e=escape
    joint=view['mode']!='machine'
    panel=''
    if joint:
        headers,body,comment=calibration(view)
        matrix=''.join('<tr>'+''.join(f'<td>{e(v)}</td>' for v in values)+'</tr>' for values in [headers,*body])
        panel=f'<section><h2>人机一致性分析</h2><table>{matrix}</table><p>{e(comment)}</p></section>'
    cards=[]
    for g in view['groups']:
        a,b=g['judge_pass'],g['judge']
        extra=(f'<br>人工达标 {ratio(g["human_pass"],g["human"],True)}<br>等级一致 {ratio(g["agree"],g["paired"],True)}<br>机评达标' if joint else '')
        cards.append(f'<article>{e(g["name"])}{extra}<strong>{ratio(a,b,True)}</strong>'
                     f'<progress max="{b or 1}" value="{a}"></progress>0 / 1 / 2 分：{" / ".join(map(str,g["judge_dist"]))}</article>')
    findings=''.join(f'<p><b>{e(k)}</b>　{e(v)}</p>' for k,v in notes['findings'].items())
    actions=''.join('<li>'+e(x)+'</li>' for x in notes['actions'])
    dims=grouped(view['records'],lambda r:(r['name'],r['scale']['子维度']))
    detail=''.join(f'<tr><td>{e(g)}</td><td>{e(d)}</td><td>{s["judge"]}/{s["planned"]}</td>'
                   f'<td>{ratio(s["judge_pass"],s["judge"],True)}</td></tr>' for (g,d),s in dims.items())
    return f"""<p>{e(overview)}</p><main>{''.join(cards)}</main>
<section><h2>{e(notes['decision'])}</h2>{findings}<p>{e(notes['review_summary'])}</p><ul>{actions}</ul></section>
{panel}<section><table><tr><th>专项</th><th>考点</th><th>机评有效 / 计划</th><th>机评达标 / 有效</th></tr>{detail}</table></section>"""


def dashboard(view,notes,overview):
    e=escape
    joint=view['mode']!='machine'
    intro = h2.html(view) if view.get('h2') else standard_intro(view,notes,overview)
    entries=[]
    for r in view['records']:
        a = r['analysis']
        target = a.get('target','')
        mark = target in ('裁判争议','评分规则','题目','待复核')
        grade = r['judge']
        label = '未计分' if grade is None else f'{grade} 分'
        if joint:
            kind = '满分待复核' if mark and r['kind']=='正常对照' else r['kind']
            label = '人 / 机：'+score(r['human'])+' / '+score(grade)+'　'+kind
        attrs = ' '.join(k for k,v in [('low',grade in (0,1) or r['human'] in (0,1)),('check',mark),
                         ('gap',r['kind']=='评分分歧'),
                         ('restore',r.get('recovery') or r.get('warning')),('missing',grade is None)] if v)
        text = ''.join(f'<p><b>{e(t["role"])}</b>　{e(t["text"])}</p>' for t in r['conversation'])
        fields = [('原始回复',r['reply']),('判分依据',r['scale']['2分']),('原判',r['reason']),
                  ('异常',r['reply_issue'] or r['judge_issue'] or r['warning']),
                  ('分析',a.get('why')),('原判复核',a.get('audit')),('参考回复（非原答）',a.get('ideal')),
                  ('建议',a.get('fix')),('复测',a.get('retest'))]
        if joint:
            fields[2:2] = [('人评依据',r.get('rationale')),('人工状态',r.get('human_issue')),('分歧原因假设',a.get('cause'))]
        text += ''.join(f'<p><b>{k}</b>　{e(v)}</p>' for k,v in fields if v)
        entries.append(f'<details id="{r["code"]}" data-tags="{attrs}"><summary>{r["code"]}　{e(r["name"])}　'
                       f'{label}　{e(target)}　{e(a.get("title") or r["scale"]["子维度"])}</summary>{text}</details>')
    return """<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>专项评测复核</title><style>
body{margin:auto;padding:3vw;max-width:1020px;background:#f3f6fa;color:#193852;font:16px/1.65 system-ui}
main{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px}
article,details,section{background:white;padding:16px 20px;border-radius:12px;margin:8px 0}
strong{display:block;font-size:24px;color:#08796d}progress{display:block;width:100%;margin:10px 0;accent-color:#08796d}
h1,h2{line-height:1.35}summary{cursor:pointer;font-weight:600}p,summary{overflow-wrap:anywhere}
input,select{font:inherit;padding:8px;border:1px solid #bcceda;border-radius:7px;max-width:90%;margin:5px}
table{width:100%;text-align:left;border-collapse:collapse}td,th{padding:6px;border-bottom:1px solid #e3edf3}
details[data-tags*=low]{border-left:4px solid #d08a40}details[data-tags*=check]{border-left:4px solid #865bbe}
.scroll{overflow-x:auto}.scroll th,.scroll td{white-space:nowrap;padding:10px}.scroll th{background:#eaf2f7}
.scroll td:not(:first-child),.scroll th:not(:first-child){text-align:right}
nav{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:18px}nav a{font-size:14px;background:#e1ebf3;color:#183d5c;padding:6px 10px;border-radius:6px;text-decoration:none}
nav a:hover,nav a:focus{color:white;background:#13645d}section:target{outline:2px solid #99cabc}
.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:12px}.kpis div{background:#edf4fa;border-radius:8px;padding:12px;color:#47627a}
.kpis div:first-child{background:#e5f4f0}.kpis strong{font-size:28px}.kpis div:nth-child(n+3) strong{color:#2a5789}
@media(max-width:650px){.kpis{grid-template-columns:1fr 1fr}section{padding:12px}.kpis strong{font-size:24px}h1{font-size:24px}h2{font-size:21px}}
.lead,.action{padding:12px 16px;background:#e9f6f2;border-left:4px solid #08796d}.lead{font-weight:600}
h3{color:#086b61;border-top:1px solid #dce9ee;padding-top:14px}p b{color:#32597b}
@media print{body{padding:0;background:white}section{padding:0}summary,table,h2,h3{break-inside:avoid}input,select,nav{display:none}}
</style>""" + f"""<h1>{e(view['project'])} {'H2 ' if view.get('h2') else ''}专项评测</h1>{intro}
<h2 id="items">逐题复核</h2><select id="filter"><option value="">全部题目</option><option value="low">未达标</option>""" + ('<option value="gap">评分分歧</option>' if joint else '') + """
<option value="check">争议与待复核</option><option value="restore">格式恢复</option><option value="missing">未计分</option></select>
<input id="search" placeholder="搜索专项、题号或原文"><span id="count"></span>""" + ''.join(entries) + """
<script>const f=document.querySelector('#filter'),q=document.querySelector('#search');
function show(){let n=0;for(const d of document.querySelectorAll('details')){
d.hidden=!d.dataset.tags.includes(f.value)||!d.textContent.toLowerCase().includes(q.value.trim().toLowerCase());
if(!d.hidden)n++}document.querySelector('#count').textContent=n+' 条'}
q.oninput=f.onchange=show;show();if(/^#Q\\d+$/.test(location.hash))document.querySelector(location.hash)?.setAttribute('open','');
</script></html>"""

