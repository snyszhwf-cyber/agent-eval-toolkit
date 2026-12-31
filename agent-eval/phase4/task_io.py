"""Bind Phase 3/4 inputs and read Cortex snapshots. No request or database writes."""
from contextlib import closing
from copy import deepcopy
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from rubric import digest, index, pilot, prepare, require
from calibration import blind_rows, excel, observations, read_run
from scripts.cortex import reply
from core.checks import fingerprint, label, layout, partition, reconcile, scope
from core.files import dump
from core.tasks import checked, reference, snapshot, unique_json


def versions(bundle):
    prompt = bundle['prompt']['definition']
    return dict(version=fingerprint(bundle['version']), display='P4-'+bundle['version'][:12],
                cases_hash=bundle['source_hash'], prompt_key=prompt['promptKey'], prompt_hash=digest(prompt))


def split(pack, bundle, prefix, smoke):
    keys = [c['metadata']['case_id'] for c in bundle['cases']]
    if smoke is None:
        return {prefix+'-whole':keys}
    require(len(keys) == pack['count'] and type(smoke) is int and 0 < smoke < len(keys),
            '冒烟须从全卷划出并保留余量，不能与历史试评抽样混用')
    if pack.get('pairs'):
        # The smoke count is a ceiling. Never split a pair or add a sixth call.
        pairs = [(r['left'],r['right']) for r in pack['pairs']]
        paired = {k for pair in pairs for k in pair}
        require(len(paired)==2*len(pairs) and paired<=set(keys), '对照题缺失或重复配对')
        picked = {k for pair in pairs[:smoke//2] for k in pair}
        singles = [k for k in keys if k not in paired]
        picked.update(singles[:smoke-len(picked)])
        first = [k for k in keys if k in picked]
        require(first, '首批额度不足以容纳一组对照')
    else:
        first = pilot(pack['cases'], smoke)
    return {prefix+'-smoke':first, prefix+'-rest':[k for k in keys if k not in first]}


def material(folder, section):
    pack = unique_json(checked(folder, section['source'], internal=True))
    anchors = checked(folder, section['anchors'], internal=True)
    bundle = prepare(pack, anchors, section['pilot'])
    require(bundle['tailored'], '任务需要正式逐题边界')
    if section['card']:
        checked(folder, section['card'], internal=True)
    return pack, bundle


def batches(bundle, groups):
    cases = index(bundle['cases'], lambda c:c['metadata']['case_id'])
    partition(groups, cases)
    for tag, keys in groups.items():
        selected = [deepcopy(cases[k]) for k in keys]
        if len(groups) > 1:
            for case in selected:
                caps = case['metadata']['capabilities']
                require(not set(caps).intersection(groups), '分批标签与原能力冲突')
                caps.append(tag)
        yield tag, dict(bundle, cases=selected)


def freeze(folder, sections, base, history):
    require(isinstance(sections,dict) and sections, '需要专项清单')
    result = {}
    for i,(name,spec) in enumerate(sections.items(),1):
        label(name)
        if not history:
            require(set(spec) <= {'source','anchors','card','smoke','pilot'}, '新任务不能继承 Run、结果或人评表')
        prefix = f'g{i}'
        def take(key, ext):
            return snapshot(folder, base/spec[key], prefix+'-'+key+ext)
        s = dict(source=take('source','.json'), anchors=take('anchors','.tsv'),
                 card=take('card','.md') if spec.get('card') else None, pilot=spec.get('pilot'))
        pack, bundle = material(folder, s)
        s.update(versions(bundle))
        if history:
            require(spec.get('version') in (s['version'],s['display']), name+' 评分版本不符')
            if spec['version'] == s['display']:
                require(spec.get('cases_hash') == s['cases_hash'] and spec.get('promptKey') == s['prompt_key'],
                        '短编号不能单独证明版本，缺少原卷指纹或 Prompt Key')
            require(spec.get('cases_hash',s['cases_hash']) == s['cases_hash'] and
                    spec.get('promptKey',s['prompt_key']) == s['prompt_key'], name+' 题面或 Prompt Key 不符')
        s['batches'] = split(pack, bundle, prefix, None if history else spec.get('smoke'))
        for kind, obj in [('prompt',bundle['prompt']),
                          ('package',[c for _,b in batches(bundle,s['batches']) for c in b['cases']])]:
            path = folder/'snapshots'/(prefix+'-'+kind+'.json')
            dump(path, obj)
            s[kind] = reference(folder, path)
        result[name] = s
    return result


def rebuild(folder, plan):
    if plan['context']:
        checked(folder, plan['context'], internal=True)
    parts, inputs, items = {}, set(), set()
    for name, s in plan['sections'].items():
        _, bundle = material(folder, s)
        require(all(s[k] == v for k,v in versions(bundle).items()), name+' 原卷、评分规则或 Prompt 版本漂移')
        require(unique_json(checked(folder,s['prompt'],internal=True)) == bundle['prompt'], '裁判 Prompt 已变化')
        package = []
        for tag, part in batches(bundle, s['batches']):
            parts[tag] = part
            package.extend(part['cases'])
            for case in part['cases']:
                inputs.add(digest(case['vars']['request_body']))
                key = (s['version'],case['metadata']['case_id'])
                require(key not in items, '相同协议和题号不能通过不同专项名重复计分')
                items.add(key)
        require(unique_json(checked(folder,s['package'],internal=True)) == package, '评测包与计划不符')
    return parts, dict(samples=len(inputs), items=len(items))


def plan_for(task_id, project, spec, base, folder, history, origin):
    if not history:
        require(set(spec) <= {'sections','mode','human','scope','context','kind'}, '方案含未支持字段')
    sections = freeze(folder, spec if history else spec['sections'], base, history)
    if history:
        human = 'form' if any(s.get('form') for s in spec.values()) else 'none'
        kind, mode, limits, context = 'review', 'historical', None, None
    else:
        kind, mode, human = spec.get('kind','new'), spec.get('mode','quick'), spec.get('human','none')
        require(kind in ('new','retest') and mode in ('quick','standard','calibration')
                and human in ('none','planned'), '任务类型、模式或人评状态无效')
        require((kind == 'retest') == bool(origin), '同题复测须同时指定 retest 和 --origin')
        require(mode != 'calibration', '冻结回复校准请用原 Phase 4 入口，不得按新取答计划执行')
        limits = scope(spec['scope']) if 'scope' in spec else None
        require(not (limits or {}).get('isolate_one') or human=='none','单题隔离仅适用于纯机评新取答')
        context = snapshot(folder, base/spec['context'], 'context.md') if spec.get('context') else None
    plan = dict(id=task_id, project=label(project), kind=kind, origin=origin, mode=mode, human=human,
                protocol='phase4', context=context, sections=sections, scope=limits)
    plan['order'] = list(layout(plan))
    _, counts = rebuild(folder, plan)
    plan.update(counts)
    return plan


def result(db, part, rid, form=None, strict=False, *, evidence=None, isolate=False):
    """Match the actual selected Suite even before a Run reaches its terminal state."""
    row = db.execute("""SELECT status,stage,error_code,source_run_id,suite_id,endpoint_config_id,created_at,
        evaluator_config_id,suite_snapshot_json,rubric_prompts_snapshot_json,started_at,
        json_extract(endpoint_snapshot_json,'$.sourceId') AS ep_id,
        json_extract(endpoint_snapshot_json,'$.configHash') AS ep_hash,
        json_extract(evaluator_snapshot_json,'$.sourceId') AS ev_id,
        json_extract(evaluator_snapshot_json,'$.configHash') AS ev_hash,
        json_extract(evaluator_snapshot_json,'$.definition.model') AS judge
        FROM run_log WHERE id=?""",(rid,)).fetchone()
    require(row is not None, '找不到指定 Run：'+rid)
    suite = json.loads(row['suite_snapshot_json'])
    require(row['suite_id'] == suite['id'] and row['endpoint_config_id'] == row['ep_id']
            and row['evaluator_config_id'] == row['ev_id'], '平台配置 ID 与快照不一致')
    actual = index(suite['cases'], lambda c:c['caseKey'])
    expected = index(part['cases'], lambda c:c['metadata']['case_id'])
    require(actual.keys() == expected.keys(), rid+' 题号集合不同，不能混用分卷')
    for k,c in expected.items():
        require(actual[k]['definition'] == c, k+' 题面、标签或判据与 Run 快照不一致')
    prompt = part['prompt']['definition']
    matched = [x for x in json.loads(row['rubric_prompts_snapshot_json'])['items']
               if x['definition']['promptKey']==prompt['promptKey']]
    require(len(matched)==1 and matched[0]['definition']==prompt, 'Run 的裁判 Prompt 正文不符')
    config = dict(suite=label(suite['id']), suiteHash=fingerprint(suite['suiteHash']),
                  endpoint=label(row['ep_id']), endpoint_hash=fingerprint(row['ep_hash']),
                  evaluator=label(row['ev_id']), evaluator_hash=fingerprint(row['ev_hash']),
                  judge=label(row['judge']), prompt=label(matched[0]['sourceId']), prompt_hash=digest(prompt),
                  source_run=row['source_run_id'])
    entry = dict(runs=[rid], actual=config, status=row['status'], stage=row['stage'],
                 error=row['error_code'], started=row['started_at'], created=row['created_at'])
    if row['status'] not in ('COMPLETED','COMPLETED_WITH_ERRORS'):
        entry['state'] = 'blocked' if row['status'] in ('FAILED','CANCELED','CANCELLED','INTERRUPTED') else 'bound'
        return entry
    info = {}
    replies, invalid, grades = read_run(part, db, rid, True, metadata=info)
    config['models'] = [label(m) for m in info['models']]
    marks = [dict(id=k) for k in replies]
    if form:
        with TemporaryDirectory() as tmp:
            data = excel(Path(tmp), blind_rows(part['cases'],replies), form, title=part['title'],
                         scope=part['scope'], version=versions(part)['display'], strict=strict)
        marks, strict = data['marks'], strict or data['strict']
    if info.get('recovered'):
        entry['recovered'] = info['recovered']
    rows = observations(part, replies, invalid, grades, marks, strict=strict, recovered=info.get('recovered'))
    from recovery import classify
    local = classify(rows,grades,info.get('faults',{}),isolate)
    if isolate:
        entry['local_issues'] = local
        entry['citations'] = sorted(r['id'] for r in rows if r.get('citation_verified'))
    if evidence is not None:
        evidence[rid] = rows  # Only for the caller, never a second persisted score table.
    # Bind actual bodies and raw assertion records, never persist the texts or scores.
    raw = {r[0]:r[1] for r in db.execute(
        'SELECT case_key, assertion_results_json FROM eval_result WHERE run_id=?',(rid,))}
    issues = {r['id']:('reply' if r['reply_issue'] else 'judge') for r in rows if r['judge'] is None}
    entry.update(state='verified', ok=sorted(expected.keys()-issues.keys()), issues=issues,
                 result_hash=digest([replies,invalid,raw]))
    if form:
        entry['human_items'] = sum(r['human'] is not None for r in rows)
    return entry


def answer_fingerprint(db, part, rid, model):
    """Pin the complete original REST set, without storing provider output in the ledger."""
    cases = {c['metadata']['case_id']:c for c in part['cases']}
    rows = index(db.execute("""SELECT case_key,case_definition_json,provider_output_json,
        rest_status,run_result_hash,completed_at,reused_from_run_id,reused_from_execution_id
        FROM case_result WHERE run_id=?""",(rid,)),lambda r:r['case_key'])
    require(rows.keys()==cases.keys(),'评分恢复缺少原题或原答')
    records = {}
    for k,row in rows.items():
        text,actual,issue = reply(row)
        require(not issue and text and actual==model and row['completed_at']
                and not row['reused_from_run_id'] and not row['reused_from_execution_id']
                and json.loads(row['case_definition_json'])==cases[k],
                '评分恢复时原答、模型或题面不符')
        records[k] = [fingerprint(row['run_result_hash']),row['completed_at'],digest(row['provider_output_json'])]
    return digest(records)


def preflight_receipt(folder, doc, tag, run):
    """Only a failed runtime probe can prove no judge dispatch. Zero committed grades alone cannot."""
    rid = run['id']
    part = rebuild(folder,doc['plan'])[0][tag]
    dbpath = (folder/doc['database']).resolve(strict=True)
    with closing(sqlite3.connect(dbpath.as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        entry = result(db,part,rid)
        require(entry==doc['progress'][tag] and entry['status']==run['status']
                and entry['stage']==run['stage'] and entry['error']==run['errorCode'],
                '评分恢复前原批次已变化')
        row = db.execute("""SELECT lock_revision,error_message,eval_completed_count,
            evaluation_result_set_hash,report_result_set_hash,cancel_requested_at,
            result_set_hash,run_mode,run_name FROM run_log WHERE id=?""",(rid,)).fetchone()
        require(row['lock_revision']==run['lockRevision'] and row['error_message']==run['errorMessage']
                and row['run_mode']=='PIPELINE' and row['run_name']==run['name'] and row['result_set_hash']
                and row['cancel_requested_at'] is None and row['eval_completed_count']==0
                and row['evaluation_result_set_hash'] is None and row['report_result_set_hash'] is None
                and db.execute('SELECT 1 FROM eval_result WHERE run_id=? LIMIT 1',(rid,)).fetchone() is None,
                '预检故障、评分记录或版本无法核实，不恢复')
        answers = answer_fingerprint(db,part,rid,doc['plan']['scope']['model'])
    return dict(tag=tag,run=rid,revision=run['lockRevision'],answers_hash=answers)


def match_history(spec, entry):
    require(entry['state']=='verified', '历史任务只能导入已完成的 Run')
    actual, op = entry['actual'], spec.get('operation',{})
    rid = entry['runs'][0]
    require(rid != spec.get('previous_run') and op.get('id',rid) == rid, '当前与原 Run 关系不符')
    for k in ('suite','suiteHash','endpoint','evaluator','prompt','judge'):
        require(all(r.get(k,actual[k]) == actual[k] for r in (spec,op)), '历史 Run 配置不符：'+k)
    for r in (spec,op):
        require(r.get('status',entry['status'])==entry['status'] and
                r.get('started_at',entry['started'])==entry['started'], '历史 Run 状态或时间不符')
    for k in ('responseModels','models'):
        if k in spec:
            require(sorted(spec[k])==actual['models'], '历史本体模型不符')
    require(spec.get('valid',len(entry['ok'])) == len(entry['ok']), '历史有效题数不符')


def verify(doc, folder, *, stage=None, dbpath=None, importing=None, evidence=None):
    """Refresh in memory. Only the caller may commit a successful reconciliation."""
    plan = doc['plan']
    parts, counts = rebuild(stage or folder, plan)
    require(all(plan[k] == v for k,v in counts.items()), '计划数不符')
    tags = layout(plan)
    for ref in doc['artifacts'].values():
        checked(folder, ref)
    if importing is None and not any(e['runs'] for e in doc['progress'].values()):
        reconcile(doc)
        return
    if dbpath:
        rel = Path(os.path.relpath(dbpath.resolve(strict=True),folder)).as_posix()
        require(doc['database'] in (None,rel), '不能切换已绑定的数据库')
        doc['database'] = rel
    require(doc['database'], '需要显式指定 Cortex Eval 数据库')
    dbpath = (folder/doc['database']).resolve(strict=True)
    with closing(sqlite3.connect(dbpath.as_uri()+'?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        for tag,(name,_) in tags.items():
            old = doc['progress'].get(tag)
            if importing is not None:
                spec = importing[name]
                rid = label(spec['run'])
                binding = plan['sections'][name]['history']
            elif old and old['runs']:
                rid = old['runs'][0]
                binding = plan['sections'][name].get('history',{})
                require(binding.get('run',rid) == rid, 'Run 与历史计划不符')
            else:
                continue
            form = checked(folder,binding['form']) if binding.get('form') else None
            entry = result(db,parts[tag],rid,form if importing is not None else None,binding.get('strict',False),
                           evidence=evidence,isolate=(plan.get('scope') or {}).get('isolate_one') is True)
            resumed = doc.get('execution',{}).get('preflight_resume')
            if resumed and resumed['tag']==tag:
                require(resumed['run']==rid and resumed['answers_hash']==answer_fingerprint(
                        db,parts[tag],rid,plan['scope']['model']),'评分恢复后原答发生变化，停止核回')
            if importing is not None:
                match_history(spec, entry)
                if binding.get('previous_run'):
                    read_run(parts[tag],db,binding['previous_run'])
            elif plan['kind'] != 'review':
                approval = doc['approval']
                if approval and tag != approval.get('only_tag',tag):
                    approval = approval.get('remaining')
                require(approval and datetime.fromisoformat(entry['created']) >=
                        datetime.fromisoformat(approval['at']), '不能将确认前的 Run 当作新取答')
                require(not entry['actual']['source_run'], '新取答不能绑定重评或复用 Run')
            if old and 'actual' in old:
                if 'human_items' in old:
                    entry['human_items'] = old['human_items']  # workbook digest checked above
                if old['state']=='verified':
                    require(old == entry, rid+' 已核验的 Run 结果、状态或版本发生变化')
                else:
                    require(all(entry['actual'].get(k)==v for k,v in old['actual'].items()), 'Run 绑定后配置漂移')
            doc['progress'][tag] = entry
    reconcile(doc)
