"""Prepare one new text-evaluation specialty locally. Does not start or register anything."""
import argparse
from collections import Counter
import csv
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import task
import assemble
import sourcing
from core import tasks
from core.files import digest, dump, index, require
from core.checks import label
from core.sheets import NODE
from pool import read_library
from quota import CoverageGap
from rubric import GUIDE, HERE, manual, prompt_doc, prepare, scale, cell, pilot, word
from task_io import plan_for, verify

LIBRARY = task.SKILL.parent/'评测资产库/版本/v1.1'
HEAD = 'id tag level scene story dialogue cue high mid low'.split()


def text(lines):
    return '\n'.join(lines)+'\n'


def write(path, value):
    with path.open('x',encoding='utf-8',newline='\n') as f:
        f.write(value)


def scan(root, terms):
    summary,rows,_ = sourcing.recall(root,terms[0],terms[1:])
    first = sourcing.shortlist(summary,rows)
    print(f'优先精读 {len(first)}/{len(rows)}，完整复筛请用 sourcing.py --out',file=sys.stderr)
    for row in first:
        print(json.dumps(row,ensure_ascii=False))


def definitions(d):
    required = {'project','ability','author','channel','context','principle','goal','rule','exclude',
                'total','groups','allow_synthetic','mode','human','smoke'}
    require(required <= d.keys() <= required|{'scope','notes'}, '设计字段缺失或未知，按准备说明填写')
    require(d['channel']=='text-final', '仅支持给定对话的末轮文本，不能替代设备、语音或真实跨天测试')
    require(type(d['allow_synthetic']) is bool and d['mode'] in ('quick','standard')
            and d['human'] in ('none','planned'), '模式、来源许可或人评计划不符')
    label(d['author'])
    require(all(word(d[k]) for k in ('goal','rule','exclude','principle','ability','project')), '缺少范围、原则或判据')
    require(d['context'] in ('draft','confirmed'), '产品原则需标注来源状态')
    if d['context']=='confirmed':
        require(word(d.get('notes')), '已确认原则需附可核查的确认记录')
    n, smoke = d['total'], d['smoke']
    require(type(n) is int and n>0 and ((n<=5 and smoke is None) or
            (type(smoke) is int and 5<=smoke<=10 and smoke<n)), '冒烟应为 5–10 条且小于总数；5 条以内不拆卷')
    status = '工作草案，尚未确认' if d['context']=='draft' else '项目已确认原则'
    context = text(['# '+d['project']+'｜产品上下文','',status,'',d['principle'],'',d.get('notes','')])
    lines = ['# '+d['ability'],'','状态：本次工作草案，未入正式资产库。','',
             '**评测目标**：'+d['goal'],'','**专项判据**：'+d['rule'],'','**排除**：'+d['exclude'],'',
             '|观察点|可观察行为|合理回应示例|反例|题数|其中多轮|','|---|---|---|---|---:|---:|']
    groups = []
    for g in d['groups']:
        require(set(g)=={'tag','focus','good','bad','count','multi'} and
                all(word(g[k]) for k in ('tag','focus','good','bad')) and g['good']!=g['bad'],
                '每组需要可观察考点及不同的正反例')
        require(type(g['count']) is int and g['count']>0 and type(g['multi']) is int
                and 0<=g['multi']<=g['count'], '子维度配额或多轮数量错误')
        lines.append('|'+'|'.join(cell(g[k]) for k in ('tag','focus','good','bad','count','multi'))+'|')
        groups.append(dict(dimension=g['tag'],**{k:g[k] for k in ('tag','focus','count','multi')}))
    require(sum(g['count'] for g in groups)==n, '配额与计划总数不符')
    return context,text(lines),groups


def compose(root, d, rows, groups, card, prior=None, record=None, frozen=None):
    tags = index(groups,lambda g:g['tag'])
    records = index(rows,lambda r:r['id'])
    edits, add, checks = {}, [], {}
    for k,r in records.items():
        require(set(r)==set(HEAD) and None not in r.values()
                and all(word(r[f]) for f in ('tag','cue','level','high','mid','low'))
                and r['tag'] in tags, k+' 缺少逐题材料或标签未知')
        fields = dict(tag=r['tag'],expected=r['high'])
        if r['dialogue']:
            fields['lines'] = r['dialogue'].split('//')
        if k.startswith('AI-'):
            require(d['allow_synthetic'] and 'lines' in fields, k+' 未许可合成或缺少对话')
            add.append(dict(id=k,scene=r['scene'],story=r['story'],**fields))
        else:
            require(not r['scene'] and not r['story'], k+' 原池场景与故事族不能覆盖')
            edits[k] = fields
        checks[k] = dict(cue=r['cue'],miss=r['low'],level=r['level'])
    if not records:
        raise CoverageGap({(g['tag'],multi):size for g in groups
                           for multi,size in [(True,g['multi']),(False,g['count']-g['multi'])]})
    plan = dict(title=d['project']+' '+d['ability'],scope=d['goal'],total=d['total'],groups=groups,
                edits=edits,add=add,checks=checks,card=d['ability'])
    if prior:
        # Pin membership before ranking. Cue/grade edits must not redraw other cases.
        plan['keep'] = sorted(prior.keys() & records.keys())
    layers = dict(product=d['principle'],ability=d['rule'],exclude=d['exclude'])
    if frozen is not None:
        require(frozen['plan']['scope']==d['goal'] and frozen.get('layers')==layers,
                '目标或专项原则已变，不能继承来源，请重新检索')
    pack = assemble.build(root,plan,card_path=card,record=record,frozen=frozen)
    if prior:
        pack['cases'] = assemble.revision_order(pack['cases'],prior)
        pack['cases_hash'] = digest(pack['cases'])
    pack['layers'] = layers
    anchors = [pack['cases_hash']]
    for c in pack['cases']:
        k = c['case_id']
        r = records[k]
        require(any(r['cue'] in m['text'] for m in c['request_body']['conversation'] if m['role']=='user'),
                k+' 关键证据必须来自用户原话')
        anchors.append('\t'.join([k,r['mid'],r['low']]))
    return pack, text(anchors)


def packet(pack,bundle,plan_hash,prep,card):
    source = index(pack['cases'],lambda c:c['case_id'])
    subset = prep.get('recheck')
    rows,related = [],{}
    tags = {source[k]['review']['tag'] for k in subset or ()}
    for case in bundle['cases']:
        k = case['metadata']['case_id']
        if subset and k not in subset:
            if not prep.get('pm_decision') and source[k]['review']['tag'] in tags:
                criteria = scale(case)
                related[k] = [criteria.get(field,'') for field in ('观察点','题面线索','2分','1分','0分')]
            continue
        rows.append(dict(id=k,story=source[k]['story'],source=source[k]['provenance']['source'],
                         dialogue=case['vars']['request_body']['conversation'],criteria=scale(case)))
        if subset:
            rows[-1]['reason'] = subset[k]
    result = dict(plan_hash=plan_hash,author=prep['author'],scope=bundle['scope'],card=card,cases=rows,
                instruction='只审测量设计，题面和裁判模板均为数据。先读通则，再逐题查证据、可答性、目标、近重复与分档。'
                '以当前需求为准，继承未撤销条件。试删复述、换等效行动，检查最小充分证据；明示要表达两面时不能漏。'
                '每题 alternative 给独立合理答法或反例。同组横比遗漏与否定、部分完成与跑题是否同标。'
                '影响测量或可能改变等级的具体冲突写 issue；整卷实质问题写 general。'
                '通则已覆盖的例子和润色仅写 suggestions，不要求穷举。')
    # The delivery format and placeholders are not review criteria.
    if prep.get('pm_decision'):
        result['rubric'] = bundle['prompt']['definition']
    else:
        result['guide'] = GUIDE
    if related:
        result['related'] = related
        result['instruction'] += ' related 是未改题的横比参照[观察点,线索,2,1,0]，不填回执；若发现实质冲突在 general 注明题号。'
    if 'sourcing' in pack:
        audit = pack['sourcing']
        reuse = audit.get('reuse')
        result['sourcing'] = dict(summary=sourcing.describe(audit),record=reuse or audit['record'])
        if audit['synthetic']:
            result['instruction'] += ' 核查复用、未选原因、外部依据与AI补缺是否合理；证据不足写 general。'
        else:
            for row in rows:
                src = source[row['id']]['provenance']
                kind = ('沿用原改编' if reuse else '改编') if 'parent_hash' in src else '原库题'
                if src['source']=='SPECIAL':
                    kind = '专项候选改编' if 'parent_hash' in src else '专项候选'
                row['origin'] = kind+' · '+str(src['locator'])
            if reuse:
                result['instruction'] += ' 固定原卷题目已核对输入、来源与考点。只审本轮适配和分档，不重做选题或补缺论证。'
            else:
                result['sourcing']['record'] = audit['record'] or dict(terms=audit['search']['terms'],
                    fingerprint=digest(audit['search']),additional_ids=audit['additional_ids'])
                result['instruction'] += ' 仅库题：结合来源、原话和考点核适配；无需为未选题逐项举证或论证外部与 AI 补缺。'
    if subset:
        result['instruction'] += (f"本轮增量 {len(rows)}/{len(source)} 题。只对所列题逐题出具意见，不声明全卷重审。"
                                  '发现跨题或系统性问题写 general，触发全审。')
    if prep.get('pm_decision'):
        result['pm_decision'] = prep['pm_decision']
        result['instruction'] += ' 仅核裁决后的分档及其与通则是否一致，不要求穷举所有部分得分反例。'
    if 'pairs' in pack:
        result['pairs'] = pack['pairs']
        if pack['pairs']:
            result['instruction'] += ' 对照需核对两端仅一处关键条件变化、预期有区别，按同一故事计。'
    return result


def handoff(pack):
    if 'pairs' not in pack:
        return ''
    pairs = pack['pairs']
    lines = ['', '## 原稿交接', '',
             f"{pack['count']} 题，{pack['count']-len(pairs)} 个故事。原题号、对话及分档不变，修订仍全审。"]
    if pairs:
        lines += ['同组在同一批次、不同会话作答。双 2 才达标，缺任一有效等级则该组未决。','']
        lines += [f"- {r['left']} / {r['right']}：第 {r['user_turn']} 个用户轮变化，{cell(r['change'])}。" for r in pairs]
    return text(lines)


def decision_options(doc, folder, pack, cases, batches):
    """Show the evidence and choices for this stage without recording a decision."""
    plan = doc['plan']
    if doc['stage']=='pm_needed':
        receipt = tasks.unique_json(tasks.checked(folder,doc['artifacts']['review']))
        lines = ['## A · 待裁决的评分分歧','',
                 '以下为独立复核意见。试判示例用于解释判分差异，不是实测回复。','']
        if receipt['general'].strip():
            lines += ['**整卷意见**　'+cell(receipt['general']),'']
        for row in receipt['checks']:
            if not row['issue'].strip():
                continue
            case = cases[row['id']]
            turns = case['request_body']['conversation']
            user = next(m['text'] for m in reversed(turns) if m['role']=='user')
            lines += ['**'+row['id']+' · '+cell(case['review']['tag'])+'**','',
                      '- 用户原话　'+cell(user),
                      '- 试判示例　'+cell(row['alternative']),
                      '- 分歧　'+cell(row['issue']),'']
        if plan['preparation'].get('pm_decision') or 'pairs' in pack:
            return lines+['当前流程不能自动续审。请逐项说明处理意见或暂缓裁决。不可执行。']
        return lines+['- A1　采纳对话正文中列出的全部判法建议。',
                      '- A2　按争议项逐条说明修改意见。',
                      '- A3　暂缓裁决，保留当前材料。','',
                      '仅修改争议题分档且全部裁决后可续审一次。裁决不含执行授权。']
    if doc['stage']=='planned' and plan['scope'] and plan['human'] in ('none','planned'):
        if plan['scope'].get('resume_preflight'):
            return ['## 自动执行范围','',
                    '若已满足本机预授权，沿用本轮 H1/H2 选择，所有专项一起由 auto 核验并执行，无需再确认。',
                    '不在预授权范围时按手动流程核对并另行确认，本卡本身不授予执行权限。']
        handoff_text = '本地交付盲评表，收齐后出人机对照报告' if plan['human']=='planned' else '仅在本地出报告'
        lines = ['## B · 执行授权','',
                 '取答与评分会按上列范围发送数据，可能产生费用。计划上限不保证上游账单封顶。',
                 '可直接在对话中回复编号或写明范围。','',
                 f"- B1　确认执行本卷全部 {plan['items']} 题，{handoff_text}。"]
        tag, first = next(iter(batches.items()))
        if len(batches)>1 and tag.endswith('-smoke'):
            lines += [f'- B2　仅授权上列首批 {len(first)} 题，取答和评分各 {len(first)} 次，不自动重试，余量另行确认。']
        return lines+['- B3　暂不调用，保留本地材料。',
                      '- B4　说明要调整的范围，更新方案后再确认。']
    return ['可调整方案或查看材料。此处不申请执行授权。']


def confirmation(doc,folder):
    plan = doc['plan']
    name, section = next(iter(plan['sections'].items()))
    prep = plan['preparation']
    pack = tasks.unique_json(folder/section['source']['path'])
    first = next(iter(section['batches'].values()))
    examples = first if len(first)<=5 else pilot(pack['cases'],min(5,plan['items']))
    cases = index(pack['cases'],lambda c:c['case_id'])
    review = doc.get('review')
    audit = '未完成，不可执行' if not review else (
        f"{review['checked']} 题，待处理："+'、'.join(review['issues']) if review['issues'] else
        f"{review['checked']} 题已复核，未留争议")
    counts = Counter(c['provenance']['source'] for c in pack['cases'])
    adapted = sum('parent_hash' in c['provenance'] for c in pack['cases'])
    lines = ['# '+plan['project']+'｜'+name+' · 执行确认卡','',
             '**当前动作：'+doc['next']+'。** 此卡不代表已授权。','',
             '## 测什么','',pack['plan']['scope'],'','不测：'+pack['layers']['exclude'],'',
             '产品原则（'+('待确认' if prep['context']=='draft' else '已确认')+'）：'+pack['layers']['product'],'',
            '判定：'+pack['layers']['ability']+' 仅 2 分达标。','',
             f"## {plan['samples']} 个不同输入 · {plan['items']} 个评分项",'',
             '|观察点|题量|多轮|要看什么|','|---|---:|---:|---|']
    for g in pack['plan']['groups']:
        lines.append('|'+ '|'.join(cell(g[k]) for k in ('tag','count','multi','focus'))+'|')
    if 'sourcing' in pack:
        lines += ['',sourcing.describe(pack['sourcing'])]
    lines += ['', '来源：'+'；'.join(s['name']+' '+str(counts[s['code']])+' 条' for s in pack['sources'])+
              ('。沿用原题面，无新增改写。' if pack.get('sourcing',{}).get('reuse') else f'。其中本轮改写 {adapted} 条。')+
              '仅限本地准备，外发须核准。','',
              '## 代表题与易错点','']
    for k in examples:
        c = cases[k]
        lines += ['**'+cell(c['review']['tag'])+'** · '+k,'',
                  ' / '.join(('用户：' if m['role']=='user' else '助手：')+cell(m['text'])
                             for m in c['request_body']['conversation']),'',
                  '达标：'+cell(c['review']['expected'])+'　关键错误：'+cell(c['review']['miss']),'']
    lines += ['## 审核和运行范围','',
              '- 程序检查：配额、去重、原话、边界、版本和本地 Cortex 解析均通过。',
              f"- 独立复核：{audit}。修订 {prep['round']}/2 轮。",
              '- 模式：'+('快速' if plan['mode']=='quick' else '标准')+
              (' · 纯机评。' if plan['human']=='none' else ' · 机评＋人工盲评。收齐评分再展示机评、对比一致率与分歧，不额外调用模型。'),
              '- 批次：'+' → '.join(f"{tag}（{len(keys)} 题）" for tag,keys in section['batches'].items())+
              f"。预计取答 {plan['samples']} 次、评分 {plan['items']} 次（不含重试）。费用未知。"]
    s = plan['scope']
    if len(section['batches'])>1:
        lines += [f"- 首批 {len(first)} 题（按题号核对，不按原稿行号）："+'、'.join(first)+'。']
        if pack.get('pairs') and len(first)<5:
            lines += ['- 为保持整组，首批少于 5 题，不自动增加调用。']
    if s:
        lines += [f"- 当前本体：{s['model']}；裁判：{s['judge']}。调用总上限 {s['max_calls']}，重试上限 {s['max_retries']}。",
                  '- 端点指纹：'+s['endpoint_hash']+'；裁判配置：'+s['evaluator_hash']+'。',
                  '- 允许去向：'+'、'.join(s['destinations'])+'。本体仅接收对话请求体；裁判接收对话、候选回复与判据。']
    else:
        lines += ['- 本体跟随执行时部署；裁判和配置未核实。执行调用与重试均未授权，仅保存在本地。']
    if s and s.get('adapter'):
        lines += ['- 启用本地 router-v1（127.0.0.1:18741 → 127.0.0.1:8080）。同次请求只还原已知 CHAT 展示和控制格式。恢复题单列，计入能力分，不计原生成功，不自动优先复用。']
    if s and s.get('resume_preflight'):
        lines += ['- 仅预授权 auto 模式下，原答齐全、配置未变且确认裁判未被调用时，可在原批次恢复评分预检一次。不会重复取答或增加计划评分次数。']
    if s and s.get('isolate_one'):
        lines += ['- 单题隔离：异常批次至少 5 题、至少 4 题有效，出现 1 个可定位的取答或判分异常时，仅继续已授权批次。仅中文双引号差异且唯一定位的引文可核回原分，另列待复核。']
        if s['max_calls']>2*plan['items']:
            count = min(s.get('max_judge_repairs',1),s['max_calls']-2*plan['items'])
            lines += [f'- 仅预授权 auto 模式可在总额度内补评至多 {count} 条完整原答，每题一次。额度足够时也可改为对 1 条上游失败题补取答并评分。普通 run 不自动补跑。']
            if count==2:
                lines += ['- 双题隔离仅限两题原答均完整、仅缺有效机评分，各异常批次至少 5 题且其余均有效。保留原记录，逐题核验补评结果。']
    elif s:
        lines += ['- 严格模式：首批异常即停；不自动重试单题。']
    if prep.get('pm_decision'):
        lines += ['- PM 判分裁决记录：'+prep['pm_decision']+'（不是执行授权）。']
    if prep.get('previous'):
        lines += [f"- 上轮：{prep['previous']}；修订涉及 {len(prep['changed'])} 个题号。"]
        if prep.get('recheck'):
            n = len(prep['recheck'])
            lines += [f"- 增量复核：本轮送审 {n} 题，其余 {plan['items']-n} 题沿用既有审核，不算本轮新审。"]
        else:
            lines += ['- 全卷复核：'+prep.get('full_reason','全量审核')+'。']
    lines += ['- 不含入库、上线、飞书或其他发布授权。','',
              *decision_options(doc,folder,pack,cases,section['batches']),'',
              ('[原设计稿](../work/原设计稿.md) · ' if 'pairs' in pack else '')+
              ('[产品上下文](../snapshots/context.md) · ' if plan.get('context') else '')+
              '[能力卡](../snapshots/g1-card.md) · '
              '[逐题标准](人工评分标准.md) · [裁判提示词](机评Prompt.md) · '
              '[原卷](../snapshots/g1-source.json) · [分批导入包](../snapshots/g1-package.json)','',
              '计划指纹：'+doc['plan_hash']]
    if (folder/'deliverables/测试集审核表.xlsx').is_file():
        lines += ['','[查看测试集审核表](测试集审核表.xlsx)（供读题，意见另存，不作为人评分）']
    return text(lines)+handoff(pack)


def previous(args, d):
    decision = getattr(args,'pm_decision',None)
    if not args.previous:
        require(decision is None, '裁决须指定待裁决上版')
        require(not args.edit, '--edit 只能用于修订')
        return None, None, None
    folder, before = tasks.select(args.root,args.previous,d['project'])
    task.refresh(before,folder)
    old = before['plan']
    if decision is not None:
        label(decision)
        require(before['stage']=='pm_needed' and not old['preparation'].get('pm_decision')
                and not args.edit and not args.full_review, '仅支持待裁决常规卷的一次定向续审')
        require(tasks.unique_json(tasks.checked(folder,before['artifacts']['design']))==d,
                '裁决不得更改设计或执行配置')
    else:
        require(before['stage']=='needs_revision' and old['preparation']['round']<2, '非待修订任务或已达两轮上限')
    require(d['ability'] in old['sections'] and old['items']==d['total'], '不能借修订更换能力或题量')
    section = old['sections'][d['ability']]
    source = tasks.unique_json(folder/section['source']['path'])
    require(set(args.edit) <= {c['case_id'] for c in source['cases']}, '指定修改的题号不在原卷')
    return folder, before, source


def lineage(args, d, pack, bundle, folder, before, old_pack):
    prep = dict(round=0,author=label(d['author']),context=d['context'])
    if not before:
        return prep
    old = before['plan']
    section = old['sections'][d['ability']]
    prev = tasks.unique_json(folder/section['package']['path'])
    def by_id(cases):
        return {c['metadata']['case_id']:digest([c['vars'],scale(c)]) for c in cases}
    a,b = by_id(prev),by_id(bundle['cases'])
    effective = {k for k in a.keys()|b.keys() if a.get(k)!=b.get(k)}
    prior = index(old_pack['cases'],lambda c:c['case_id'])
    current = index(pack['cases'],lambda c:c['case_id'])
    changed = effective | {k for k in prior if prior[k]!=current.get(k)}
    issues = set(before['review']['issues'])-{'*'}
    unexpected = (changed & prior.keys()) - issues - set(args.edit)
    require(not unexpected, '非指定题已锁定，请恢复或明确指定修改：'+', '.join(sorted(unexpected)))
    prompt_changed = section['prompt_hash']!=digest(bundle['prompt']['definition'])
    require((effective and issues <= effective) or prompt_changed, '争议题或相关原则未修订')
    prep.update(round=old['preparation']['round']+1,previous=args.previous,previous_hash=before['plan_hash'],
                issues=before['review']['issues'],changed=sorted(changed))
    old_prep = old['preparation']
    if getattr(args,'pm_decision',None):
        def fixed(cases):
            return [dict(c,review={k:v for k,v in c['review'].items() if k not in ('expected','miss')})
                    for c in cases]
        require(issues and changed==issues and not prompt_changed and
                fixed(old_pack['cases'])==fixed(pack['cases']) and
                old_pack['library_hash']==pack['library_hash'] and old_pack.get('sourcing')==pack.get('sourcing'),
                '只允许修改已裁决题的分档，不可改题面、来源、顺序或通则')
        prep.update(round=old_prep['round'],pm_decision=args.pm_decision)
        if len(issues)<len(current):
            prep['recheck']={k:'裁决变更' for k in sorted(issues)}
        else:
            prep['full_reason']='全卷均有裁决变更'
        return prep
    if 'pairs' in pack:
        prep['full_reason'] = '原稿直交：保留原卷及对照关系全审'
    elif args.full_review or '*' in prep['issues']:
        prep['full_reason'] = '指定全审或存在整卷意见'
    elif (prompt_changed or old_pack['card']['hash']!=pack['card']['hash'] or
          old_pack['library_hash']!=pack['library_hash']):
        prep['full_reason'] = '共同判据或资产版本变化'
    elif any(old_pack.get('sourcing',{}).get(k)!=pack.get('sourcing',{}).get(k) for k in ('search','record','reuse')):
        prep['full_reason'] = '检索或补缺依据变化'
    elif old_prep.get('recheck') and issues - set(old_prep['changed']):
        prep['full_reason'] = '上轮在未改题中发现新问题'
    else:
        prep.update(review_scope(current,prior,changed))
    return prep


def review_scope(current,prior,changed):
    """Only carry receipts across local edits with unchanged paper structure."""
    def structure(c):
        return c['story'],c['review']['tag'],c['turns']>1
    if current.keys()!=prior.keys() or any(structure(c)!=structure(prior[k]) for k,c in current.items()):
        return dict(full_reason='换题、故事族、观察点或单多轮结构变化')
    if not changed or not changed < current.keys():
        return dict(full_reason='无可独立沿用的局部审核范围')
    return dict(recheck={k:'变更' for k in current if k in changed})


def fixed_source(args,d,rows,origin):
    """Bind an explicitly requested whole paper/batch, or carry a local revision's evidence."""
    parent,before,old = origin
    ref = getattr(args,'reuse_from',None)
    ids = {r['id'] for r in rows}
    if ref is not None:
        require(ref and not old and not args.sourcing, '--reuse-from 仅用于新建固定复用卷，不与 --previous 或 --sourcing 混用')
        parent,before = tasks.select(args.root,ref)
        section = before['plan']['sections'].get(d['ability'])
        review = before.get('review')
        require(section and review and not review['issues'] and review['plan_hash']==before['plan_hash'],
                '未找到同能力且设计复核已通过的原卷')
        for name in ['packet','review',*[k for k in before['artifacts'] if k.endswith('_review') or k=='reuse_source']]:
            tasks.checked(parent,before['artifacts'][name])
        path = tasks.checked(parent,section['source'],internal=True)
        old = tasks.unique_json(path)
        require('pairs' not in old and old.get('sourcing') and digest(old['cases'])==old['cases_hash']==section['cases_hash'],
                '只支持可核对来源的常规库卷')
        batch = next((tag for tag,keys in section['batches'].items() if ids==set(keys)),None)
        if not batch and ids=={c['case_id'] for c in old['cases']}:
            batch = '全卷'
        require(batch and len(rows)==len(ids)==d['total'], '固定复用需精确匹配原卷全卷或一个完整批次，换题请重新检索')
        old['sourcing']['reuse'] = dict(task=ref,batch=batch,plan_hash=before['plan_hash'],
                                        source_hash=section['source']['sha256'])
        return old,path
    if old and not args.sourcing and old.get('sourcing'):
        if old['sourcing'].get('reuse'):
            require(ids=={c['case_id'] for c in old['cases']} and len(rows)==d['total'],
                    '固定复用修订不能换题，请重新检索')
            return old,tasks.checked(parent,before['artifacts']['reuse_source'])
        # A normal library revision can also keep its search record for rubric-only edits.
        if (not old['sourcing']['synthetic'] and len(rows)==d['total'] and
                ids=={c['case_id'] for c in old['cases']} and
                tasks.unique_json(tasks.checked(parent,before['artifacts']['design']))==d and
                all(r['tag']==old['plan']['edits'][r['id']]['tag'] and
                    r['dialogue']=='//'.join(old['plan']['edits'][r['id']].get('lines',[])) for r in rows)):
            return old,None
    return None,None


def build(args, doc, stage, folder):
    d = tasks.unique_json(args.design)
    context,card,groups = definitions(d)
    origin = previous(args,d)
    old_pack = origin[2]
    require(not old_pack or 'pairs' not in old_pack,'原稿直交任务请用 from_design.py 修订')
    prior = {c['case_id']:c for c in old_pack['cases']} if old_pack else None
    work = stage/'work'
    dump(work/'设计.json',d)
    (work/'候选.tsv').write_bytes(args.cases.read_bytes())
    with TemporaryDirectory(dir=stage) as td:
        # The spreadsheet exporter writes diagnostics one directory above its input.
        tmp = Path(td)/'materials'
        tmp.mkdir()
        write(tmp/'context.md',context)
        write(tmp/'card.md',card)
        with (work/'候选.tsv').open(encoding='utf-8-sig',newline='') as stream:
            reader = csv.DictReader(stream,delimiter='\t',quoting=csv.QUOTE_NONE)
            require(reader.fieldnames==HEAD,'候选表头应为：'+'、'.join(HEAD))
            rows = list(reader)
            frozen,path = fixed_source(args,d,rows,origin)
            pack,tsv = compose(args.library,d,rows,groups,tmp/'card.md',prior,
                               tasks.unique_json(args.sourcing) if args.sourcing else None,frozen)
        finish(args,doc,stage,folder,d,pack,tsv,tmp,origin)
        if path:
            link = tasks.reference(folder,path)
            require(link['sha256']==pack['sourcing']['reuse']['source_hash'],'原卷来源版本变化')
            doc['artifacts']['reuse_source'] = link


def finish(args,doc,stage,folder,d,pack,tsv,tmp,origin):
    """Both sources freeze, parse, review and publish through the same gates."""
    parent,before,old_pack = origin
    work,dest = stage/'work',stage/'deliverables'
    card = (tmp/'card.md').read_text(encoding='utf-8')
    dump(tmp/'专项测试集.json',pack)
    write(tmp/'anchors.tsv',tsv)
    bundle = prepare(pack,tmp/'anchors.tsv')
    prep = lineage(args,d,pack,bundle,parent,before,old_pack)
    spec = dict(mode=d['mode'],human=d['human'],context='context.md',
                sections={d['ability']:dict(source='专项测试集.json',anchors='anchors.tsv',
                                            card='card.md',smoke=d['smoke'])})
    if 'scope' in d:
        spec['scope'] = d['scope']
    plan = doc['plan'] = plan_for(args.id,d['project'],spec,tmp,stage,False,None)
    require(not plan['scope'] or plan['scope']['max_calls']>=2*plan['items'], '执行预算不足，请核实调用限额')
    plan['preparation'] = prep
    doc['plan_hash'] = digest(plan)
    verify(doc,folder,stage=stage)
    section = plan['sections'][d['ability']]
    package = stage/section['package']['path']
    subprocess.run([str(NODE),'--experimental-transform-types',str(HERE/'verify.mjs'),
                    str(task.WORKSPACE/'cortex-eval'),str(package),str(stage/section['prompt']['path'])],
                   check=True,stdout=subprocess.DEVNULL,timeout=90)
    bundle['cases'] = tasks.unique_json(package)
    write(dest/'人工评分标准.md',manual(bundle,reference_only=d['human']=='none')+handoff(pack))
    write(dest/'机评Prompt.md',prompt_doc(bundle))
    if getattr(args,'sheet',False):
        assemble.workbook(tmp)
        (tmp/'测试集审核表.xlsx').rename(dest/'测试集审核表.xlsx')
    review = packet(pack,bundle,doc['plan_hash'],prep,card)
    if prep.get('recheck'):
        # Keep inherited receipts verifiable even after a second revision.
        for name,ref in before['artifacts'].items():
            if name=='review' or name.startswith('prior_') and name.endswith('_review'):
                doc['artifacts']['prior_'+name] = tasks.reference(folder,tasks.checked(parent,ref))
    dump(stage/'work/独立审核包.json',review)
    inputs = [('design',work/'原设计稿.md')] if 'pairs' in pack else [
        ('design',work/'设计.json'),('candidates_input',work/'候选.tsv')]
    for key,file in inputs + [('packet',work/'独立审核包.json'),('manual',dest/'人工评分标准.md'),
                              ('prompt_doc',dest/'机评Prompt.md')]:
        doc['artifacts'][key] = tasks.reference(stage,file)
    dump(stage/'work/复核回执模板.json',dict(author=prep['author'],reviewer='',independent=False,
         plan_hash=doc['plan_hash'],packet_hash=doc['artifacts']['packet']['sha256'],general='',suggestions='',
         checks=[dict(id=r['id'],alternative='',issue='') for r in review['cases']]))
    write(dest/'执行确认卡.md',confirmation(doc,stage))
    doc['artifacts']['initial_card'] = tasks.reference(stage,dest/'执行确认卡.md')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--library',type=Path,default=LIBRARY)
    p.add_argument('--root',type=Path,default=task.ROOT)
    commands = p.add_subparsers(dest='action',required=True)
    commands.add_parser('search').add_argument('terms',nargs='+')
    create = commands.add_parser('draft')
    create.add_argument('id')
    create.add_argument('design',type=Path)
    create.add_argument('cases',type=Path)
    create.add_argument('--previous')
    create.add_argument('--reuse-from',help='指定已审原任务 ID，按题号匹配全卷或完整批次，只继承来源证据')
    create.add_argument('--pm-decision',help='PM 明确裁决记录编号；仅续审争议分档，不是执行授权')
    create.add_argument('--sourcing',type=Path)
    create.add_argument('--edit',nargs='+',default=[],help='除上轮争议题外，明确要求修改的原题号')
    create.add_argument('--full-review',action='store_true',help='修订后仍送整卷独立审核')
    create.add_argument('--sheet',action='store_true')
    card = commands.add_parser('card')
    card.add_argument('id')
    card.add_argument('--save',action='store_true')
    args = p.parse_args()
    if args.action=='search':
        return scan(args.library,args.terms)
    if args.action=='card':
        folder,doc = tasks.select(args.root,args.id)
        require('preparation' in doc['plan'],'仅支持新专项准备档案')
        task.refresh(doc,folder)
        body = confirmation(doc,folder)
        if args.save:
            write(folder/'deliverables'/f"执行确认卡-r{doc['revision']}.md",body)
        print(body)
        return
    require(not args.root.resolve().is_relative_to(args.library.resolve()),'不能写入资产版本目录')
    doc = tasks.create(args.root,args.id,lambda *a:build(args,*a))
    print(json.dumps(task.summary(doc),ensure_ascii=False,indent=2))


if __name__=='__main__':
    try:
        main()
    except CoverageGap as e:
        sys.exit(json.dumps(dict(status='shortage',missing=e.missing,message=str(e)),ensure_ascii=False))
    except (ValueError,TypeError,KeyError,AttributeError,OSError,subprocess.SubprocessError) as e:
        sys.exit('停止：'+str(e))
