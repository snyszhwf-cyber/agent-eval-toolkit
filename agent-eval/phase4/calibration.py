"""Single-run pilot calibration. Never read judge results while preparing a blind form."""
from contextlib import closing
import json
import re
import sqlite3

from rubric import index, require, scale, focus_label, NO_PARTIAL, word, cell
from scripts.cortex import get_run, reply
from core.files import dump, load
from core.sheets import run_sheet_builder
from rubric import HERE


def excel(tmp, rows, filled=None, *, title='专项', scope='', version='', strict=False, quiet=False):
    dump(tmp/'blind.json',dict(rows=rows, title=title, scope=scope, version=version, strict=strict))
    run_sheet_builder(tmp, HERE/'blind.mjs', *([str(filled.resolve())] if filled else []),quiet=quiet)
    if filled:
        return load(tmp/'marks.json')


def blind_rows(cases, replies=None):
    rows = []
    for c in cases:
        k = c['metadata']['case_id']
        if replies is not None and k not in replies:
            continue
        cv = c['vars']['request_body']['conversation']
        history = '\n'.join(('用户：' if m['role']=='user' else '助手：') + m['text'] for m in cv[:-1])
        s = scale(c)
        hint = focus_label(s) + '\n' + s['考点']
        if '题面线索' in s:
            hint += '\n原话：'+s['题面线索']+'\n易错：'+s['典型偏差']
        rows.append([k, history or '无（单轮）', cv[-1]['text'], replies[k] if replies is not None else None,
                     None, None, None, hint, s['2分'], s['1分'], s['0分']])
    require(rows, '没有可供盲评的有效回复')
    return rows


def from_run(bundle, dbpath, run, compare=False, *, metadata=None):
    require(bundle['tailored'], '未提供逐题评分边界，不能用通用草稿盲评')
    require(dbpath.is_file() and word(run), '需要显式指定数据库和直跑 Run ID')
    with closing(sqlite3.connect(dbpath.resolve().as_uri()+'?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        return read_run(bundle, db, run, compare, metadata=metadata)


def read_run(bundle, db, run, compare=False, *, metadata=None):
    """Use an existing read transaction when checking multiple batches together."""
    require(bundle['tailored'], '未经逐题设计的规则不能核验 Run')
    cases = index(bundle['cases'], lambda c: c['metadata']['case_id'])
    replies, invalid, grades = {}, {}, {}
    info, items = get_run(db, run)
    models = set()
    require(items.keys() == cases.keys(), '题号集合不同，请确认全卷或试评题量与实际 Run 一致')
    for k, item in items.items():
        actual = json.loads(item['case_definition_json'])
        require(actual['metadata']['case_id']==k and actual['vars']==cases[k]['vars'], k+' 输入或题号不同')
        text, model, issue = reply(item)
        if issue:
            invalid[k] = issue
            if metadata is not None:
                payload = json.loads(item['provider_output_json'] or 'null') or {}
                if payload.get('ok') is False and payload.get('err_msg') in (
                        'Toolkit Router: unrecoverable_chat','Toolkit Router: upstream_failure'):
                    metadata.setdefault('faults',{})[k] = payload['err_msg'].split(': ')[1]
        else:
            replies[k] = text
            models.add(model)
            if metadata is not None:
                parsed = json.loads(item['provider_output_json'])['parsed_output']
                if 'toolkit_recovery' in parsed:
                    from adapters.router import REASONS
                    why = parsed['toolkit_recovery']
                    require(why in REASONS,'未知的恢复标记')
                    metadata.setdefault('recovered',{})[k] = why
        require(actual.get('assert')==cases[k]['assert'] and actual.get('threshold')==cases[k]['threshold'],
                k+' 断言或阈值与本卷不一致，请核对逐题边界和试评版本')
        require(actual['metadata'].get('req_id')==cases[k]['metadata']['req_id'], k+' 评分版本不一致')
    # The prompt is configuration, not an outcome. Never query eval_result for blind.
    snapshots = db.execute('SELECT rubric_prompts_snapshot_json FROM run_log WHERE id=?',(run,)).fetchone()
    expected = bundle['prompt']['definition']
    snapshot = json.loads(snapshots[0] or '{}')
    matches = [x['definition'] for x in snapshot.get('items',[])
               if x.get('definition',{}).get('promptKey')==expected['promptKey']]
    require(len(matches)==1 and all(matches[0].get(k)==v for k,v in expected.items()),
            '实际裁判提示词与本版不符，请检查 Run、Prompt 版本和正文')
    if compare:
        if metadata is not None and not metadata.get('recovery_only'):
            judge = db.execute("SELECT json_extract(evaluator_snapshot_json,'$.definition.model') "
                               "FROM run_log WHERE id=?", (run,)).fetchone()[0]
            metadata.update(models=sorted(models), judge=judge or '未记录', started=info['started_at'])
        seen = set()
        for row in db.execute('SELECT case_key, assertion_results_json FROM eval_result WHERE run_id=?',(run,)):
            key = row['case_key']
            require(key in cases and key not in seen, '重复或未知机评编号')
            seen.add(key)
            entries = json.loads(row['assertion_results_json'] or '[]') or []
            if (isinstance(entries,list) and len(entries)==1 and isinstance(entries[0],dict)
                    and entries[0].get('metric')=='专项达标'):
                grades[key]=entries[0]
    return replies, invalid, grades


def machine(mark, text, binary):
    if not mark or mark.get('status') not in ('PASS','FAIL'):
        return None, '机评无效或缺失'
    if not isinstance(mark.get('reason'),str):
        return None, '机评格式错误'
    m = re.fullmatch(r'R=(NA|[012])｜([^｜\r\n]+)｜([^｜\r\n]+)',(mark.get('reason') or '').strip())
    if not m or not m[3].strip():
        return None, '机评格式错误'
    if m[1]=='NA':
        return None, '机评不可评：'+m[3]
    n = int(m[1])
    if binary and n==1:
        return None, '单事实题不能给 1 分'
    if mark.get('score')!=int(n==2) or (mark['status']=='PASS')!=(n==2):
        return None, '平台总判与等级冲突'
    if not m[2].strip() or (m[2].strip() not in text and (n==2 or m[2].strip()!='缺失')):
        return None, '机评证据不在候选中'
    return n, mark['reason']


def _text(record, field):
    value = record.get(field)
    return '' if value is None else str(value).strip()


def observations(bundle, replies, invalid, grades, marks, *, strict=False, recovered=None, review=False):
    """One record per planned item. Validate each side even if its counterpart is absent."""
    rows = []
    for c in bundle['cases']:
        k = c['metadata']['case_id']
        s = scale(c)
        row = dict(id=k, scale=s, conversation=c['vars']['request_body']['conversation'],
                   reply=replies.get(k, ''), reply_issue=invalid.get(k, ''), human=None, judge=None,
                   human_issue='', judge_issue='', rationale='', reason='', warning='', feedback='')
        rows.append(row)
        if k in invalid:
            continue
        binary = s['1分']==NO_PARTIAL
        n, reason = machine(grades.get(k), replies[k], binary)
        row['judge'] = n
        row['judge_issue' if n is None else 'reason'] = reason
    apply_marks(rows, marks, strict=strict)
    if recovered:
        from adapters.router import REASONS
        for row in rows:
            if row['id'] in recovered:
                row['recovery'] = recovered[row['id']]
                flag = '格式恢复（非原生）：'+REASONS[row['recovery']]
                row['warning'] = '；'.join(filter(None,[row['warning'],flag]))
    if review:
        from recovery import classify
        classify(rows, grades, {}, True)
    return rows


def apply_marks(rows, marks, *, strict=False):
    """Join only by checked ID; never change a judge record or count blanks as zero."""
    humans = index(marks, lambda x:x['id'])
    require(humans.keys()=={r['id'] for r in rows if r['reply']}, '人评与有效回复编号不一致')
    checks = []
    for row in rows:
        if not row['reply']:
            continue
        k = row['id']
        record = humans[k]
        row.update(feedback=_text(record,'feedback'),human_issue='',human=None,rationale='')
        binary = row['scale']['1分']==NO_PARTIAL
        raw = record.get('grade')
        if raw in (None, '', '不可评'):
            row['human_issue'] = '人工不可评' if raw=='不可评' else '人工未评'
            continue
        require(str(raw) in (('0','2') if binary else ('0','1','2')), k+' 人工等级超出允许范围')
        h = int(raw)
        ev, note = _text(record,'evidence'), _text(record,'comment')
        valid = h!=2 if ev=='缺失' else bool(ev) and ev in row['reply']
        if ev and not valid and ev!='缺失':
            from recovery import citation
            matched = citation(row['reply'],ev)
            if matched:
                row['human_citation'] = dict(original=ev,quote=matched)
                ev,valid = matched,True
                row['warning'] = '；'.join(filter(None,[row['warning'],'人工引文漏中文引号，已唯一匹配原文，待复核']))
        issues = []
        if ev and not valid:
            issues.append('证据未匹配回复原文或误用“缺失”')
        if strict and not ev:
            issues.append('缺少原文证据')
        if strict and not note:
            issues.append('缺少评分理由')
        if issues:
            row['warning'] = '；'.join(filter(None,[row['warning'],'、'.join(issues)]))
            checks.append(k+'：'+row['warning'])
        notes = []
        if valid:
            notes.append('证据：'+ev)
        if note:
            notes.append('理由：'+note)
        row.update(human=h, rationale='；'.join(notes) or '—')
    if strict and checks:
        raise ValueError('严格模式请核对人工证据和理由：\n'+'\n'.join(checks))


def report(bundle, run, replies, invalid, grades, marks, *, strict=False, recovered=None):
    rows = observations(bundle, replies, invalid, grades, marks, strict=strict, recovered=recovered, review=True)
    skipped = dict(invalid)
    pairs, feedback, checks, missing = [], [], [], []
    for r in rows:
        k, point = r['id'], r['scale']['观察点']
        if r['feedback']:
            feedback.append((k, point, r['feedback']))
        if r['warning']:
            checks.append(k+'：'+r['warning'])
        if r['human_issue']=='人工未评':
            missing.append(k)
        issue = r['reply_issue'] or r['human_issue'] or r['judge_issue']
        if issue:
            skipped[k] = issue
        else:
            pairs.append((k, point, r['human'], r['judge'], r['rationale'], r['reason']))
    def ratio(x):
        return f'{x}/{len(pairs)}（{x/len(pairs):.1%}）' if pairs else '无有效配对，无法计算'
    diff = sorted((p for p in pairs if p[2]!=p[3]),key=lambda p:-abs(p[2]-p[3]))
    lines = ['# 试评校准｜'+bundle['title'], '', f'直跑 Run：{run}。同一原文、单轮裁判。共 {len(bundle["cases"])} 条，有效配对 {len(pairs)} 条，排除 {len(skipped)} 条。', '',
             '评分版本：P4-'+bundle['version'][:12], '',
             ('人评模式：严格（等级、证据和理由）。' if strict else '人评模式：轻量（证据和理由选填，表中“—”表示无可展示说明）。'),
             f'已填写 {len(marks)-len(missing)}/{len(marks)}，其中不可评 {sum(m.get("grade")=="不可评" for m in marks)} 条。'
             + (' 待评分：'+'、'.join(map(cell,missing))+'。' if missing else ''), '',
             '- 等级一致：'+ratio(len(pairs)-len(diff)),
             '- 达标判定一致：'+ratio(sum((p[2]==2)==(p[3]==2) for p in pairs)),
             f'- 机评等级更高 {sum(p[3]>p[2] for p in diff)} 条，更低 {sum(p[3]<p[2] for p in diff)} 条。',
             '', '小样只用于核对评分口径。先复核 0 与 2 的分歧，再分辨题面歧义、标准不清、证据误读和人工漏判。不能仅凭一致率认定产品表现。', '',
             '## 分歧（按等级差降序）', '', '|编号|考点|人评|机评|人工证据与理由|裁判依据|','|---|---|---|---|---|---|']
    lines.extend('|'+'|'.join(map(cell,p))+'|' for p in diff)
    lines += ['', '## 未纳入配对', ''] + [f'- {k}：{v}' for k,v in skipped.items()]
    if checks:
        lines += ['', '## 选填证据待复核（保留人评分，不引用未核实的证据）', '']
        lines += ['- '+cell(v) for v in checks]
    lines += ['', f'## 评测反馈与建议（{len(feedback)} 条，不影响评分）', '']
    if feedback:
        lines += ['|编号|观察点|人工反馈原文|','|---|---|---|']
        lines.extend('|'+'|'.join(map(cell,f))+'|' for f in feedback)
    else:
        lines.append('本次未填写反馈。')
    return '\n'.join(lines)+'\n'
