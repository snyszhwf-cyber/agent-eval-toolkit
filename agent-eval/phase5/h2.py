"""One evidence-based outline for formal joint reports. Keep calibration and product findings separate."""
from html import escape
import re
from urllib.parse import quote

from phase5.analyze import BOOK, clean, grouped, ratio


def enabled(data):
    if data['mode']!='formal' or data.get('review')=='calibration':
        return False
    return (data.get('review')=='joint' or any(v.get('review') not in (None,'无人评') for v in data['runs'].values())
            or any(r['human'] is not None for r in data['rows']))


def mean(s):
    return f"{points(s)/s['judge']:.2f}" if s['judge'] else '—'


def points(s):
    return s['judge_dist'][1]+2*s['judge_dist'][2]


def overview(s):
    summary = (f"有效机评 {ratio(s['judge'],s['planned'],True)}，机评达标 {ratio(s['judge_pass'],s['judge'],True)}，"
               f"平均分 {mean(s)}。人工达标 {ratio(s['human_pass'],s['human'],True)}。")
    if not s['paired']:
        return summary+'无有效配对，无法评估人机一致性。'
    return summary+(f"有效配对 {s['paired']}/{s['planned']}，等级一致 {ratio(s['agree'],s['paired'],True)}，"
                    f"达标一致 {ratio(s['binary'],s['paired'],True)}。")


def section(blocks, title):
    blocks.append(dict(kind='section',text=title))


def paragraph(blocks, text, label='', *, private=False, kind='text'):
    if text:
        blocks.append(dict(kind=kind,text=text,label=label,private=private))


def table(blocks, headers, rows):
    if rows:
        blocks.append(dict(kind='table',headers=headers,rows=rows))


def ability_row(name, s):
    return [name,ratio(s['judge'],s['planned']),' / '.join(map(str,s['judge_dist'])),
            mean(s),ratio(s['judge_pass'],s['judge'],True)]


def evidence(blocks, r):
    """Local readers see the exact turn. The Feishu draft only gets reviewed excerpts."""
    a = r['analysis']
    title = re.sub(r'^Q\d+\s*','',a['title'])
    def status(v):
        return '—' if v is None else str(v)
    paragraph(blocks,f"{r['code']}｜{title}",kind='heading')
    paragraph(blocks,f"{r['name']} · {r['scale']['子维度']}　机评 {status(r['judge'])} / 人工 {status(r['human'])}"
              f"　{a.get('target') or r['kind']}")
    paragraph(blocks,r['conversation'][-1]['text'],'用户末轮',private=True)
    paragraph(blocks,r['reply'],'原始回复',private=True)
    paragraph(blocks,a['quote'][:140]+('…' if len(a['quote'])>140 else ''),'回复摘录',kind='excerpt')
    if r['judge'] in (0,1) or r['human'] in (0,1):
        paragraph(blocks,r['scale'].get('2分'),'达标标准',private=True)
    paragraph(blocks,a['why'],'表现与影响')
    paragraph(blocks,a.get('ideal'),'参考回复（非实测）')
    paragraph(blocks,a['fix'],'建议')
    paragraph(blocks,a.get('retest'),'复测方法')
    if r['kind']!='评分分歧':
        paragraph(blocks,a.get('audit'),'原判复核')


def outline(view, notes):
    rows, groups, s = view['records'], view['groups'], view['total']
    overall = [*groups,dict(name='合计',**s)]
    blocks = []
    section(blocks,'01　Agent 能力总览')
    paragraph(blocks,notes['decision'],kind='lead')
    paragraph(blocks,overview(s),kind='overview')
    paragraph(blocks,f"回复模型 {view['model']}　裁判 {view['judge']}　评测日期（UTC）{'、'.join(view['dates']) or '未记录'}")
    paragraph(blocks,notes.get('scope'))
    recovered = sum(bool(r.get('recovery')) for r in rows if r['reply'])
    paragraph(blocks,f"计划 {s['planned']} 项，有效回复 {s['replies']} 项，其中原生 {s['replies']-recovered} 项、"
              f"格式恢复 {recovered} 项。未计机评 {s['planned']-s['judge']} 项，机评有效总分 {ratio(points(s),2*s['judge'])}。"
              "仅 2 分达标。均分按全部有效机评计算。人工不可评不影响机评，缺失不计零分。")
    headers = ['专项','机评有效 / 计划','0 / 1 / 2 分','机评均分','机评达标率']
    table(blocks,headers,[ability_row(g['name'],g) for g in overall])
    section(blocks,'02　分项表现与能力边界')
    dims = grouped(rows,lambda r:(r['group'],r['scale']['子维度']))
    for group, finding in notes['findings'].items():
        paragraph(blocks,group,kind='heading')
        paragraph(blocks,finding)
        table(blocks,['子维度',*headers[1:]],[ability_row(sub,d) for (g,sub),d in dims.items() if g==group])
    paragraph(blocks,'子维度按实际样本量展示。结论只适用于所测场景，不能据此推断线上达标率。')
    for r in rows:
        warning = '，'.join(filter(None,[r.get(k) for k in ('reply_issue','judge_issue','human_issue','warning')]))
        if warning:
            paragraph(blocks,warning,r['code']+' 计分说明',private=True)
    section(blocks,'03　值得保留的表现')
    good, low, other = [], [], []
    for r in rows:
        if not r['analysis']:
            continue
        if r['judge'] in (0,1) or r['human'] in (0,1):
            low.append(r)
        elif r['kind']=='正常对照' and r['analysis'].get('target','正常对照')=='正常对照':
            good.append(r)
        else:
            other.append(r)
    if not good:
        paragraph(blocks,'没有可引用的已复核正常对照。')
    for r in good:
        evidence(blocks,r)
    section(blocks,'04　未达标案例与复测')
    paragraph(blocks,notes.get('review_summary'))
    if not low:
        paragraph(blocks,'没有任一方打出 0 或 1 分的样本。' if s['human']==s['human_pass'] and s['judge']==s['judge_pass']
                  else '尚未写入逐题分析，详见原始判分记录。')
    for r in low:
        evidence(blocks,r)
    if other:
        paragraph(blocks,'满分样本中的规则与技术提醒',kind='heading')
        for r in other:
            evidence(blocks,r)
    section(blocks,'05　产品优化优先级')
    calibration_actions = notes.get('calibration_actions')
    # Older notes have only a mixed action list. Do not relabel it as product-only.
    if calibration_actions:
        for action in notes['actions']:
            paragraph(blocks,action,kind='action')
    else:
        for r in low or good:
            paragraph(blocks,r['analysis']['fix'],r['code'])
        if not (low or good):
            paragraph(blocks,'先核对有效样本和回复，再确定产品改动。')
    calibration(blocks,view,notes,overall)
    return blocks


def calibration(blocks, view, notes, overall):
    s, rows = view['total'], view['records']
    n = s['paired']
    section(blocks,'06　人机一致性与分歧')
    paragraph(blocks,'人工与机评各用本侧有效数，保留双方原分。一致率只看同一回复的有效配对。等级一致要求分数相同，达标一致要求双方都达标或都未达标。')
    table(blocks,['专项（配对 / 计划）','机评达标率','人工达标率','等级一致','达标一致'],
          [[g['name']+'（'+ratio(g['paired'],g['planned'])+'）',ratio(g['judge_pass'],g['judge'],True),
            ratio(g['human_pass'],g['human'],True),
            ratio(g['agree'],g['paired'],True),ratio(g['binary'],g['paired'],True)] for g in overall])
    if n:
        matrix = s['matrix']
        table(blocks,['人工 / 机评','机评 0 分','机评 1 分','机评 2 分','合计'],
              [[f'人工 {i} 分',*row,sum(row)] for i,row in enumerate(matrix)]
              +[['合计',*map(sum,zip(*matrix)),n]])
        paragraph(blocks,f"双方均达标 {s['both_pass']} 条，均未达标 {s['both_fail']} 条。"
                  f"等级分歧 {s['disagreements']} 条，其中 0 ↔ 2 冲突 {s['severe']} 条。"
                  f"机评偏严 {ratio(s['stricter'],n,True)}，偏松 {ratio(s['lenient'],n,True)}。方向只反映分数高低。")
        pos = sum(matrix[2])
        neg = n-pos
        paragraph(blocks,'以人工为参照，'+(f"人工达标而机评未达标 {ratio(s['human_only'],pos,True)}。" if pos else '没有人工达标配对，无法计算误判率。')
                  +(f"未达标识别 {ratio(s['both_fail'],neg,True)}，漏判 {ratio(s['judge_only'],neg,True)}。" if neg
                    else '没有人工未达标配对，未达标识别率和漏判率无法计算。'))
        dist = list(map(sum,matrix))
        if max(dist)>n/2:
            paragraph(blocks,f"若始终给人工最常见的 {dist.index(max(dist))} 分，等级一致率为 {ratio(max(dist),n,True)}。"
                      "这只描述本批分布，不能单凭一致率认定裁判可靠。")
        if view['causes']:
            paragraph(blocks,'、'.join(f'{k} {v} 条' for k,v in view['causes'].items()),'分歧原因假设')
    else:
        paragraph(blocks,'无有效配对，无法评估人机一致性。')
    paragraph(blocks,notes.get('calibration'))
    for r in rows:
        if r['kind']=='评分分歧':
            a = r['analysis']
            paragraph(blocks,a.get('audit') or '待复核',
                      f"{r['code']} · 人工 {r['human']} / 机评 {r['judge']} · {a.get('cause','待复核')}")
        if r.get('feedback'):
            paragraph(blocks,r['feedback'],r['code']+' 人工反馈（独立于评分）',private=True)
    section(blocks,'07　评测体系优化')
    if not notes.get('calibration_actions'):
        if not n:
            paragraph(blocks,'先核对缺失和不可评项，取得有效配对后再分析评分一致性。')
        elif s['both_fail']+s['judge_only']==0:
            paragraph(blocks,'补入人工未达标的样本，分别检查部分完成和明显错误的识别情况。')
        else:
            paragraph(blocks,'保留原回复，按分数档位复核判据和分歧，再用独立样本验证。')
        paragraph(blocks,'校准与综合建议',kind='heading')
    for action in notes.get('calibration_actions') or notes['actions']:
        paragraph(blocks,action,kind='action')


def markdown(view, runs, detail_link, workbook):
    title = clean(view['project'])+'｜H2 专项评测报告'
    lines = ['# '+title,'']
    if workbook:
        lines += ['[打开 Excel 查看逐题明细与问题管理]('+quote(BOOK)+')','']
    if detail_link:
        lines += ['[查看逐题原文与判分依据]('+detail_link+')','']
    for b in view['h2']:
        kind = b['kind']
        if kind=='excerpt':
            continue
        if kind=='table':
            lines.append('| '+' | '.join(map(clean,b['headers']))+' |')
            lines.append('|---|'+'---:|'*(len(b['headers'])-1))
            lines.extend('| '+' | '.join(map(clean,row))+' |' for row in b['rows'])
        else:
            text = clean(b['text'])
            label = '**'+clean(b['label'])+'**　' if b.get('label') else ''
            prefix = {'section':'## ','heading':'### ','action':'- '}.get(kind,'')
            lines.append(prefix+label+('**'+text+'**' if kind=='lead' else text))
        lines.append('')
    lines += ['## 复核索引','']
    for g,v in runs.items():
        lines += ['- '+' · '.join(map(clean,[g,v.get('review','联合评测'),v['version'],v['run']]))]
    return '\n'.join(lines)+'\n'


def html(view):
    s = view['total']
    cards = [('机评达标',s['judge_pass'],s['judge']),('人工达标',s['human_pass'],s['human']),
             ('等级一致',s['agree'],s['paired']),('达标一致',s['binary'],s['paired'])]
    nav, lines = [], []
    for b in view['h2']:
        kind = b['kind']
        if kind=='section':
            if lines:
                lines.append('</section>')
            key = 'part'+str(len(nav)+1)
            nav.append(f'<a href="#{key}">'+escape(b['text'].split('　',1)[-1])+'</a>')
            lines.append(f'<section id="{key}"><h2>'+escape(b['text'])+'</h2>')
        elif kind=='overview':
            lines.append('<div class="kpis">')
            for label,num,den in cards:
                value = f'{num/den:.1%}' if den else '—'
                lines.append(f'<div>{label}<strong>{value}</strong>{ratio(num,den)}</div>')
            lines.append('</div>')
            lines.append(f"<p>有效机评 {ratio(s['judge'],s['planned'],True)}　平均分 {mean(s)}　"
                         f"有效配对 {s['paired']}/{s['planned']}</p>")
        elif kind=='table':
            lines.append('<div class="scroll"><table><thead><tr>'+''.join(
                '<th>'+escape(c)+'</th>' for c in b['headers'])+'</tr></thead><tbody>')
            for row in b['rows']:
                lines.append('<tr>'+''.join('<td>'+escape(str(v))+'</td>' for v in row)+'</tr>')
            lines.append('</tbody></table></div>')
        elif kind!='excerpt':
            label = '<b>'+escape(b['label'])+'</b>　' if b.get('label') else ''
            tag = 'h3' if kind=='heading' else 'p'
            lines.append(f'<{tag} class="{kind}">'+label+escape(b['text'])+f'</{tag}>')
    nav.append('<a href="#items">逐题复核</a>')
    return '<nav>'+''.join(nav)+'</nav>'+''.join(lines)+'</section>'


def feishu(doc, blocks):
    from phase5.feishu_layout import block, line, table
    for b in blocks:
        if b.get('private'):
            continue
        kind = b['kind']
        if kind=='table':
            for i in range(0,len(b['rows']),20):
                table(doc,b['headers'],[164,150,135,145,190],b['rows'][i:i+20],center=(1,2,3,4))
        elif kind=='action':
            block(doc,'checkbox',b['text'],done='false')
        elif kind=='lead':
            block(block(doc,'callout',emoji='💡',**{'background-color':'light-blue'}),'p',b['text'])
        elif b.get('label'):
            line(doc,b['label']+'　',b['text'])
        else:
            block(doc,{'section':'h1','heading':'h2'}.get(kind,'p'),b['text'])
