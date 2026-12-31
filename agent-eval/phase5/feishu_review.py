"""Detailed product review for Feishu. Only reviewed excerpts and derived counts leave the source data."""
from collections import Counter
from xml.etree import ElementTree as ET

from analyze import (grouped, load, names_for, ratio, require, validate_notes, word,
                     workbook_inputs)
from rubric import NO_PARTIAL, validate
from feishu_chart import comparison, pair_map
from feishu_layout import block, line, table


def heading(parent, title, level=1):
    block(parent, f'h{level}', title, seq='auto')


def source_summary(data, manifest, aliases):
    """Count sampled IDs, not all the sources mentioned by the original 20/100-item papers."""
    require(manifest and set(manifest)==set(data['runs']), '详版需要对应批次的原卷清单')
    counts, sizes = Counter(), []
    for name, run in data['runs'].items():
        spec = manifest[name]
        pack = load(spec['source'])
        validate(pack)
        lookup = {c['case_id']:c for c in pack['cases']}
        rows = [r for r in data['rows'] if r['group']==name]
        require(run['run']==spec['run'] and pack['plan']['title']==run['title']
                and len(rows)==(spec.get('pilot') or pack['count']), '原卷、Run 或抽样数不一致')
        sizes.append(pack['count'])
        for r in rows:
            c = lookup[r['id']]
            require(c['request_body']['conversation']==r['conversation'], '原卷与题目上下文不一致')
            counts[c['provenance']['source']] += 1
    require(set(counts)==set(aliases) and all(map(word,aliases.values())), '请核对本批实际入选来源及展示名称')
    return sum(sizes), '、'.join(f'{aliases[k]} {n} 条' for k,n in counts.items())


def overview(doc, v, notes):
    t = v['total']
    pilot = v['mode']=='pilot'
    subject = '试评' if pilot else '评测'
    focus = '人机校准' if pilot and t['paired'] else '结果分析'
    block(doc, 'title', f"{v['project']} 对话{subject}｜{focus}详报")
    heading(doc, '核心结论')
    box = block(doc,'callout',emoji='💡',**{'background-color':'light-blue','border-color':'blue'})
    block(block(box,'p'),'b',notes['decision'])
    block(box,'p',notes['review']['lead'])
    n = t['paired']
    if n:
        line(doc,'达标判定一致　',ratio(t['binary'],n,True)+'　·　等级一致 '+ratio(t['agree'],n))
    else:
        block(doc,'p','没有有效配对，无法判断人机一致性。单侧评分不是双方共识。')
    table(doc,['人工达标','机评达标'],[194,194],
          [[ratio(t['human_pass'],t['human'],True),ratio(t['judge_pass'],t['judge'],True)]],center=(0,1))
    for item in notes['review'].get('highlights',[]):
        line(doc,item['label']+'｜',item['text'])
    if notes['cases']:
        line(doc,'案例索引　',' · '.join(r['code'] for r in selected(v['records'],notes)))
    block(doc,'p', '本轮为小样校准，不能据此判断产品整体是否达标。' if pilot else
          '结论限于本批覆盖的场景；未设验收目标时不作放行判断。')


def design(doc, data, v, notes, manifest):
    info, t = notes['review'], v['total']
    heading(doc,'评测目标与样本')
    line(doc,'要验证的问题　',info['objective'])
    if notes.get('scope'):
        block(doc,'p',notes['scope'])
    size, source = source_summary(data,manifest,info['sources'])
    picked = '按观察点轮流抽取' if any(s.get('pilot') for s in manifest.values()) else '全卷评测'
    multi = sum(len(r['conversation'])>1 for r in v['records'])
    line(doc,'抽样方式　',f"{len(data['runs'])} 份原卷共 {size} 题，{picked} {t['planned']} 题。"
         f"其中 {multi} 题带前文。上下文固定，只生成并评判末轮回复。")
    line(doc,'入选来源　',source+'。')
    line(doc,'执行配置　',f"回复模型 {v['model']}，裁判模型 {v['judge']}。每题独立机评一轮。")
    binary = sum(r['scale']['1分']==NO_PARTIAL for r in v['records'])
    line(doc,'评分方式　', '每题只判一个主考点。2 分表示完整达标，1 分表示部分完成，0 分表示关键错误。'
         + (f'{binary} 题只设 0、2 分。' if binary else '') + '只有 2 分算达标。')
    block(doc,'p',f"有效回复 {t['replies']} 条，人评 {t['human']} 条，机评 {t['judge']} 条，"
          f"同一回复有效配对 {t['paired']} 条。达标率各用本侧有效数，一致率只算配对。缺失或不可评不按 0 分处理。")


def plot(doc,images,folder,name,chart,label):
    if chart is not None:
        images[name] = chart
        block(doc,'img',path='@./'+(folder/name).as_posix(),width=str(chart.width//2),
              height=str(chart.height//2),name=label)


def results(doc,data,v,notes,images,folder):
    heading(doc,'各专项表现与子维度')
    plot(doc,images,folder,'comparison.png',comparison(v['groups'],compact=True),'各专项达标比例')
    block(doc,'p','下表的“同分”指人工与机评给出相同等级。样本少的子维度只作定位，不据此排名。')
    for key,name in names_for(data['runs'],v['project']).items():
        rows = [r for r in v['records'] if r['group']==key]
        dims = grouped(rows,lambda r:r['scale']['子维度'])
        heading(doc,name,2)
        block(doc,'p',notes['findings'][key])
        group = next(g for g in v['groups'] if g['name']==name)
        def row(label,g):
            return [label,ratio(g['human_pass'],g['human']),ratio(g['judge_pass'],g['judge']),
                    ratio(g['agree'],g['paired'])]
        table(doc,['子维度','人工达标','机评达标','同分'],[126,96,96,70],
              [row(d,s) for d,s in dims.items()]+[row('合计',group)],center=(1,2,3))


def calibration(doc,v,notes,images,folder):
    t = v['total']
    heading(doc,'裁判可靠性与分歧方向' if t['paired'] else '评分分布与证据缺口')
    table(doc,['等级分布','0 分','1 分','2 分'],[124,88,88,88],
          [[label,*(t[side+'_dist'] if t[side] else ['—']*3)]
           for label,side in [('人工','human'),('机评','judge')]],center=(1,2,3))
    if t['paired']:
        plot(doc,images,folder,'pairs.png',pair_map(v['records']),'逐题等级对照')
        table(doc,['配对条数','机评达标','机评未达标'],[130,120,138],
              [['人工达标',t['both_pass'],t['human_only']],['人工未达标',t['judge_only'],t['both_fail']]],
              center=(1,2),highlights=[p for p,k in [((1,2),'human_only'),((2,1),'judge_only')] if t[k]])
        base = t['both_fail']+t['judge_only']
        line(doc,'以人评为参照　',f"裁判判得更严 {t['human_only']} 条、更宽 {t['judge_only']} 条（按达标与否）。"
             +('未达标识别率 '+ratio(t['both_fail'],base,True)+'。' if base else '没有人工未达标配对，识别率不可计算。'))
        line(doc,'等级分歧　',f"{t['disagreements']} 条，其中 0 与 2 分直接冲突 {t['severe']} 条。"
             +('双方都没有 0 分样本，尚未验证明显错误能否被识别。' if not t['human_dist'][0] and not t['judge_dist'][0] else ''))
        if notes.get('calibration'):
            block(doc,'p',notes['calibration'])
        if notes['review'].get('reference'):
            line(doc,'本批临时参考线　',notes['review']['reference'])
    else:
        block(doc,'p','没有有效配对，不能计算一致率、判断裁判松紧或据此调整人评。')
    disputed = [r for r in v['records'] if r['kind']=='评分分歧']
    if disputed:
        heading(doc,'分歧从哪里查起',2)
        block(doc,'p','以下按建议先检查的环节归类，每题只计一次。不代表已经确认是谁判错了。')
        buckets = {}
        for r in disputed:
            buckets.setdefault(r['analysis'].get('target') or '待复核',[]).append(r['code'])
        for target,codes in buckets.items():
            line(doc,f'{target} · {len(codes)} 条　','、'.join(codes) if len(codes)<=8 else '详见同批逐题明细。')


def selected(records,notes):
    lookup = {(r['group'],r['id']):r for r in records}
    return [lookup[c['group'],c['id']] for c in notes['cases']]


def insights(doc,v,info):
    heading(doc,'产品体验：值得保留与需要验证的表现')
    codes = {r['code'] for r in v['records']}
    for item in info['insights']:
        refs = item['codes']
        require(refs and set(refs)<=codes and all(word(item[k]) for k in ('title','observation','test')),
                '产品观察须绑定本批题号、证据和验证方法')
        heading(doc,item['title'],2)
        line(doc,'、'.join(refs)+'　',item['observation'])
        line(doc,'如何验证　',item['test'])


def case_cards(doc,v,notes):
    chosen = selected(v['records'],notes)
    if not chosen:
        return
    heading(doc,'重点案例复核')
    block(doc,'p','评分和引文取自原记录。原因是假设，示例是建议写法，均不改变原分。')
    for r in chosen:
        a = r['analysis']
        require(all(word(a[k]) for k in ('impact','hypothesis','test')), '详版案例须写明影响、假设、验收')
        heading(doc,r['code']+'｜'+a['title'],2)
        grades = ' / '.join('—' if x is None else str(x) for x in (r['human'],r['judge']))
        line(doc,r['kind']+'　',f"{r['name']} · {r['scale']['子维度']}　人工 / 机评：{grades}")
        if a.get('context'):
            line(doc,'前情概述　',a['context'])
        if 'question' in a:
            turn = r['conversation'][-1]
            require(turn['role']=='user' and word(a['question']) and a['question'] in turn['text'],
                    '问题摘录不是末轮用户原话')
            line(doc,'用户　',a['question'])
        quote = block(doc,'callout',emoji='💬',**{'background-color':'light-gray','border-color':'gray'})
        line(quote,'实际回复　' if a['quote']==r['reply'] else '回复摘录　',a['quote'])
        if a.get('show_bounds') is True:
            for level in ('2分','1分','0分'):
                if level=='0分' and r['kind']=='评分分歧' and 0 not in (r['human'],r['judge']):
                    continue
                if level=='1分' and r['scale'][level]==NO_PARTIAL:
                    continue
                line(doc,level+'条件　',r['scale'][level])
        for field,source,label in [('human_quote',r['rationale'],'人工原话'),('judge_quote',r['reason'],'裁判原话')]:
            if field in a:
                require(word(a[field]) and source and source!='—' and a[field] in source,
                        r['code']+' 判分引文未匹配对应原始记录')
                line(doc,label+'　',a[field])
            elif field=='human_quote' and r['human'] is not None and r['rationale']=='—':
                block(doc,'p','人工只给了等级，未填写理由。')
        line(doc,'判据分析　',a['why'])
        line(doc,'体验影响　',a['impact'])
        line(doc,'待验证假设　',a['hypothesis'])
        line(doc,'建议调整　',a['fix'])
        if a.get('example'):
            example = block(doc,'callout',emoji='✏️',**{'background-color':'light-blue','border-color':'blue'})
            line(example,'改写示例　',a['example'])
        line(doc,'复测看什么　',a['test'])


def action_plan(doc,v,notes):
    heading(doc,'优化顺序与复测验收')
    for action in notes['actions']:
        block(doc,'checkbox',action,done='false')
    issues = [r for r in v['records'] if r['kind'] not in ('正常对照','未配对')]
    if issues:
        line(doc,f'{len(issues)} 条待复核　','按建议复核顺序列出，优先级与负责人待团队确认。此表不与 Excel 自动同步。')
        order = {r['code']:i for i,r in enumerate(selected(v['records'],notes))}
        issues.sort(key=lambda r: order.get(r['code'],len(order)))
        for i in range(0,len(issues),25):
            table(doc,['题号','调整项','优先级 / 负责人','状态'],[70,110,132,76],
                  [[r['code'],r['analysis'].get('target') or '待确认','待定 / 待定','待复核'] for r in issues[i:i+25]])


def appendix(doc,data,v,notes):
    heading(doc,'附录：评分与复核索引')
    info = notes['review']
    if info.get('rubric'):
        line(doc,'裁判提示词要点　',info['rubric'])
    if info.get('labels'):
        labels = info['labels']
        require(set(labels)=={r['code'] for r in v['records']} and all(map(word,labels.values())),
                '逐题索引需与本批题号一一对应')
        block(doc,'p','分数顺序为人工 / 机评。Q 编号只在本批有效，可回查本批 Excel「逐题明细」。')
        for i in range(0,len(v['records']),20):
            table(doc,['题号','场景简记','人 / 机'],[80,214,94],
                  [[r['code'],labels[r['code']],' / '.join('—' if n is None else str(n)
                    for n in (r['human'],r['judge']))] for r in v['records'][i:i+20]],center=(0,2))
    line(doc,'批次指纹　',notes['snapshot'][:12]+f"　·　独立评测反馈 {v['total']['feedback']} 条")
    for g,name in names_for(data['runs'],v['project']).items():
        run = data['runs'][g]
        line(doc,name+'　',f"{run['version']} · {run['review']}")
    block(doc,'p','评分版本对应本轮逐题标准和裁判提示词。完整运行清单、原始盲评表与未摘录的对话留在本地。')


def detailed(data,notes,project,folder,manifest):
    validate_notes(data,notes)
    info = notes.get('review')
    require(isinstance(info,dict) and word(info.get('lead')) and word(info.get('objective'))
            and isinstance(info.get('insights'),list) and info['insights'],'详版需要 review 中的摘要依据、评测目标和产品观察')
    view = workbook_inputs(data,notes,project)
    images, doc = {}, ET.Element('doc')
    overview(doc,view,notes)
    design(doc,data,view,notes,manifest)
    results(doc,data,view,notes,images,folder)
    if data['mode']=='pilot':
        calibration(doc,view,notes,images,folder)
        insights(doc,view,info)
    else:
        insights(doc,view,info)
        calibration(doc,view,notes,images,folder)
    case_cards(doc,view,notes)
    action_plan(doc,view,notes)
    appendix(doc,data,view,notes)
    xml = '\n'.join(ET.tostring(child,encoding='unicode') for child in doc)+'\n'
    ET.fromstring('<doc>'+xml+'</doc>')
    return xml, images
