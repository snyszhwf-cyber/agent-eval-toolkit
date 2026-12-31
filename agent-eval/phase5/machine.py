"""Pure-machine intake: no inherited marks, no fabricated calibration, one row per planned ID."""
from urllib.parse import quote
from calibration import observations
from core.files import digest, require
from core.checks import isolated, can_advance, judge_pair
from core.tasks import checked, unique_json
from task_io import rebuild, verify
from phase5.analyze import BOOK, clean, grouped, ratio, stats


def contrast_stats(pairs, grades):
    """A missing or invalid side is undecided, never an automatic failure."""
    valid = passed = 0
    for pair in pairs:
        left, right = grades.get(pair['left']), grades.get(pair['right'])
        if left in (0,1,2) and right in (0,1,2):
            valid += 1
            passed += int(left==right==2)
    return dict(passed=passed,valid=valid,pending=len(pairs)-valid)


def collect_task(folder, doc):
    plan = doc['plan']
    require(plan['protocol']=='phase4' and plan['human']=='none', '只能分析明确无人评的专项；不跳过盲评')
    evidence = {}
    verify(doc,folder,evidence=evidence)
    require(evidence, '尚无可核验的完成批次，不出成绩')
    parts, _ = rebuild(folder,plan)
    runs, rows = {}, []
    for name,s in plan['sections'].items():
        ids, starts, models, judges = [], [], set(), set()
        for tag,keys in s['batches'].items():
            entry = doc['progress'].get(tag,{})
            rid = next(iter(entry.get('runs',[])),None)
            if rid in evidence:
                batch = evidence[rid]
                ids.append(rid)
                starts.append(entry['started'])
                models.update(entry['actual']['models'])
                judges.add(entry['actual']['judge'])
            else:
                # A stopped smoke run must not turn the remaining 95 items into zero scores.
                missing = '本轮不执行' if doc['stage']=='closed' and not entry else '未执行或未核回'
                batch = observations(parts[tag],{},dict.fromkeys(keys,missing),{},[])
            for r in batch:
                rows.append(dict(r,group=name,run=rid,tag=tag,human_issue='',machine_only=True))
        title = parts[next(iter(s['batches']))]['title']
        runs[name] = dict(run=' / '.join(ids) or '未核回',title=title,version=s['display'],
                          review='无人评',started=next(iter(starts),None),models=sorted(models),
                          judge=next(iter(judges),plan['scope']['judge'] if plan['scope'] else '未记录'))
        if (plan.get('scope') or {}).get('adapter'):
            runs[name]['adapter'] = plan['scope']['adapter']
        if doc['stage']=='partial' and judge_pair(doc):
            runs[name].update(retention='部分候选',judge_gaps=sorted(
                k for e in doc['progress'].values() for k in e['issues']))
        elif (doc['stage'] in ('blocked','partial','confirmed','awaiting_remaining') and plan['kind']!='review'
                and doc['counts']['issues']==1 and all(e['state']=='verified' for e in doc['progress'].values())):
            entries = [doc['progress'][tag] for tag in s['batches'] if tag in doc['progress']]
            local = [r['id'] for r in rows if r['group']==name and r.get('fault') and r['judge'] is None]
            if (len(local)==1 and all(e['state']=='verified' and (
                    isolated(e,local) if e['issues'] else can_advance(plan,e)) for e in entries)):
                runs[name]['retention'] = '部分候选' if len(ids)==len(s['batches']) else '试评观察'
        pairs = unique_json(checked(folder,s['source'],internal=True)).get('pairs')
        if pairs:
            grades = {r['id']:r['judge'] for r in rows if r['group']==name}
            runs[name]['contrast'] = contrast_stats(pairs,grades)
    total = stats(rows)
    require(total['planned']==plan['items'] and total['judge']==doc['counts']['valid'] and not total['human'],
            '机评明细与任务统计不符')
    return dict(mode='machine',runs=runs,rows=rows,task=plan['id'],plan_hash=doc['plan_hash'],
                samples=plan['samples'],pending=doc['counts']['pending'],stage=doc['stage'],
                sample=any(s['pilot'] for s in plan['sections'].values()),protocol=plan['mode'])


def summary(data):
    s = stats(data['rows'])
    passed, valid = s['judge_pass'],s['judge']
    status = ('冒烟已结项' if data['stage']=='closed' else '执行异常' if not valid else '部分完成' if valid<s['planned'] else
              '受限' if data['sample'] or data['stage']!='verified' else '完整')
    text = (f"{status}｜有效覆盖 {ratio(valid,s['planned'],True)}，"
            f"机评达标 {ratio(passed,valid,True)}，有效未达标 {valid-passed} 项。")
    supplements = [r for r in data['rows'] if r.get('supplement')]
    if supplements:
        text += f" 已单列补测 {len(supplements)} 题，原 Run 未改分，结论受限。"
    recovered = [r for r in data['rows'] if r.get('recovery') and not r.get('supplement')]
    if recovered or any(v.get('adapter') for v in data['runs'].values()):
        done = [r for r in data['rows'] if r['reply_issue'] not in ('未执行或未核回','本轮不执行')]
        native = [r for r in done if r['reply'] and not r.get('recovery') and not r.get('supplement')]
        text += f" 已核回中原生成功 {ratio(len(native),len(done),True)}，格式恢复 {len(recovered)}，无有效回复 {len(done)-len(native)-len(recovered)-len(supplements)}。"
        for label,subset in [('原生',native),('恢复',recovered)]:
            grades = stats(subset)
            text += f" {label}题达标 {ratio(grades['judge_pass'],grades['judge'],True)}。"
    for name,run in data['runs'].items():
        if 'contrast' in run:
            c = run['contrast']
            text += (f" {clean(name)}对照组双 2 达标 {ratio(c['passed'],c['valid'],True)}，"
                     f"未决 {c['pending']} 组（两端均有效才计入分母）。")
    return text


def automatic_notes(data):
    """Select traceable examples, not semantic attributions. Codex may supply reviewed notes later."""
    findings, cases = {}, []
    for name in data['runs']:
        rows = [r for r in data['rows'] if r['group']==name]
        s = stats(rows)
        findings[name] = f"机评 0 / 1 / 2 分分别为 {' / '.join(map(str,s['judge_dist']))} 项。"
        for grade in (0,1):
            for r in (r for r in rows if r['judge']==grade):
                _, evidence, reason = r['reason'].strip().split('｜')
                cases.append(dict(group=name,id=r['id'],title=r['scale']['观察点'],target='待复核',
                              quote=r['reply'][:160] if evidence.strip()=='缺失' else r.get('citation',{}).get('quote',evidence.strip()),
                              why='裁判理由：'+reason,fix='对照末轮和上下文核对 2 分标准：'+r['scale']['2分']))
    actions = []
    if data['stage']=='closed':
        actions.append('本轮不续跑。下次有实际评测需求时另建任务，重新核对版本和授权。')
    elif data['stage']!='verified':
        actions.append('先按题号核查未执行、回复或评分异常；保留原回复，不自动重答。')
    if cases:
        actions.append('复查未达标样本的上下文和逐题判据，区分产品、题目、评分规则和裁判争议，再决定复测范围。')
    return dict(snapshot=digest(data),decision=summary(data),findings=findings,cases=cases,
                actions=actions or ['保留本次题号与评分版本，后续同条件复测。'])


def render_machine(data, notes, project, examples, workbook):
    rows, runs = data['rows'], data['runs']
    s = stats(rows)
    model = '、'.join(sorted({m for v in runs.values() for m in v['models']})) or '未记录'
    judge = next(v['judge'] for v in runs.values() if v['run']!='未核回')
    points = s['judge_dist'][1]+2*s['judge_dist'][2]
    closed = data['stage']=='closed'
    smoke = closed or (data['pending'] and all(r['tag'].endswith('-smoke') for r in rows if r['run']))
    remainder = f"本轮不执行 {s['planned']-s['judge']} 项" if closed else f"未核回 {data['pending']} 项"
    title = '冒烟检查摘要' if smoke else '抽样验证摘要' if data['sample'] else '专项报告'
    lines = ['# '+clean(project)+'｜纯机评'+title,
             '','**'+summary(data)+'**','']
    if notes['decision']!=summary(data):
        lines += [clean(notes['decision']),'']
    lines += [f"计划 {data['samples']} 个不同输入、{s['planned']} 个评分项。有效回复 {s['replies']} 项，"
              f"{remainder}。有效总分 {ratio(points,2*s['judge'])}。",
              f"回复模型：{clean(model)}；裁判：{clean(judge)}。仅 2 分达标，按有效机评计算；缺失不计零分。",
              '未做人评，未校准。单次机评不等于产品缺陷或上线结论。','']
    if closed:
        lines += ['**结论受限**：按确认范围仅验证首批取答、判分和题号关联。其余题目不计为失败，不外推整卷表现。','']
    elif smoke:
        lines += ['只检查取答、判分和题号关联。余量尚未核回，不计为失败。','']
    elif data['sample']:
        lines += ['仅为抽样验证，不代表全卷。','']
    if not closed and (data['stage']!='verified' or s['planned']!=s['judge']):
        lines += ['**结论受限**：存在未核回或异常项，尤其不能把有缺口的子维度外推至整卷。','']
    if workbook:
        lines += ['[打开 Excel 查看逐题回复、判据和待复核项]('+quote(BOOK)+')','']
    repaired = [r for r in rows if r.get('supplement')]
    if repaired:
        lines += ['## 单题补测（不覆盖原始记录）','']
        lines += [f"- {clean(r['id'])}：{r['supplement']}，{r['original_run']} → {r['run']}，待复核" for r in repaired]+['']
    restored = [r for r in rows if r.get('recovery') and not r.get('supplement')]
    if restored:
        lines += ['## 格式恢复明细','','仅用于正文能力评分，不代表本体协议成功。此类题在专项候选中待复核。','']
        lines += ['- '+clean(r['group']+' / '+r['id']+'：'+r['warning']) for r in restored]+['']
    cited = [r for r in rows if r.get('citation_verified')]
    if cited:
        lines += ['## 引文格式核回','','仅补定位原文中的中文双引号，保留裁判原等级和判词；不自动复用。','']
        lines += ['- '+clean(r['id']+'：'+r['citation']['quote']) for r in cited]+['']
    lines += ['## 分项结果','','| 专项 / 子维度 | 有效 / 计划 | 0 分 | 1 分 | 2 分 | 有效达标率 |',
              '|---|---:|---:|---:|---:|---:|']
    for (g,d),n in grouped(rows,lambda r:(r['group'],r['scale']['子维度'])).items():
        lines.append('| '+' | '.join([clean(g+' / '+d),ratio(n['judge'],n['planned']),
                     *map(str,n['judge_dist']),ratio(n['judge_pass'],n['judge'],True)])+' |')
    lines += ['']+['- '+clean(g)+'：'+clean(notes['findings'][g]) for g in runs]
    issues = [r for r in rows if r['judge'] is None and r['reply_issue']!='本轮不执行']
    if issues:
        lines += ['','## 未计分项（前 5 项）','']
        lines += ['- '+clean(r['group']+' · '+r['id']+'：'+(r['reply_issue'] or r['judge_issue'])) for r in issues[:5]]
    if notes.get('review_summary'):
        lines += ['','## 逐题复核结论','',clean(notes['review_summary']),'']
    lines += ['','## 原文与复核建议','']+(examples or ['无有效未达标案例。',''])
    lines += ['## 下一步','']+['- '+clean(x) for x in notes['actions']]
    lines += ['','## 复核索引','',clean(data['task'])+' · '+data['plan_hash'],'']
    lines += ['- '+clean(g+' · '+v['version']+' · '+v['run']) for g,v in runs.items()]
    return '\n'.join(lines)+'\n'
