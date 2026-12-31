"""Offline, case-scoped repair. Never submit, replace Run records or inherit approval."""
from calibration import machine
from rubric import NO_PARTIAL, SLOTS
from core.files import digest, require
from core.tasks import checked, unique_json
from adapters.router import adapt


def citation(text, evidence):
    """Accept missing Chinese double quotes only; return a unique, contiguous original slice."""
    pos = [i for i,c in enumerate(text) if c not in '“”']
    flat = ''.join(text[i] for i in pos)
    start = flat.find(evidence)
    if not evidence or start<0 or flat.find(evidence,start+1)>=0:
        return None
    left,right = pos[start],pos[start+len(evidence)-1]+1
    if left and text[left-1]=='“' and text[right:right+1]=='”':
        left,right = left-1,right+1
    return text[left:right]


def use_citation(row):
    """Apply only a previously verified, uniquely located quote to the in-memory view."""
    if row.get('citation') and row['judge'] is None and row['judge_issue']=='机评证据不在候选中':
        c = row['citation']
        row.update(judge=c['grade'],reason=c['original'],judge_issue='',citation_verified=True,
                   warning='；'.join(filter(None,[row['warning'],'引文漏中文引号，已唯一匹配原文，待复核'])))


def classify(rows, grades, faults, enabled):
    local = []
    for r in rows:
        k = r['id']
        if r['judge'] is not None:
            continue
        if k in faults:
            r['fault'] = faults[k]
        elif r['judge_issue'] in ('机评格式错误','机评无效或缺失','机评证据不在候选中'):
            r['fault'] = 'judge'
        else:
            continue  # model mismatch, contradictory grades, NA, unknown transport etc.
        if r['judge_issue']=='机评证据不在候选中':
            mark = grades[k]
            label, ev, why = mark['reason'].strip().split('｜')
            quote = citation(r['reply'],ev.strip())
            if quote:
                fixed = dict(mark,reason='｜'.join((label,quote,why)))
                n,_ = machine(fixed,r['reply'],r['scale']['1分']==NO_PARTIAL)
                if n is not None:
                    r['citation'] = dict(original=mark['reason'],quote=quote,grade=n)
                    if enabled:
                        use_citation(r)
                        continue
        local.append(k)
    return sorted(local)


def queue(folder, doc, data, proofs=()):
    """Materialize only missing work. Optional log extracts are local evidence, never scores."""
    plan = doc['plan']
    require(data['plan_hash']==doc['plan_hash'] and plan['kind'] in ('new','retest')
            and all(e['state']=='verified' for e in doc['progress'].values()), '仅处理已核回的纯机评任务，先核对未知提交')
    inputs = {}
    for p in proofs:
        key = (p['run'],p['id'])
        require(key not in inputs,'重复的取答凭据')
        inputs[key] = p
    todo, pending, resolved, review, prompts = [], [], [], [], {}
    packages = {}
    for name,s in plan['sections'].items():
        cases = unique_json(checked(folder,s['package'],internal=True))
        packages[name] = {c['metadata']['case_id']:c for c in cases}
    for r in data['rows']:
        k, rid, group = r['id'],r['run'],r['group']
        s = plan['sections'][group]
        item = dict(id=k,group=group,run=rid,tag=r['tag'],version=s['version'])
        if r.get('citation'):
            resolved.append(dict(item,**r['citation'],counted=bool(r.get('citation_verified'))))
            continue
        if r['judge'] is not None:
            continue
        if not rid:
            if not doc.get('closure'):
                pending.append(item)
            continue
        entry = doc['progress'][r['tag']]
        if not r.get('fault') or entry['state']!='verified' or entry.get('error'):
            review.append(dict(item,reason=r['reply_issue'] or r['judge_issue']))
            continue
        case = packages[group][k]
        text = r['reply']
        proof = inputs.pop((rid,k),None)
        if proof is not None:
            model = plan['scope']['model']
            raw = proof['result']
            require(r['fault']=='unrecoverable_chat' and proof['conversation']==r['conversation']
                    and raw['model']==model and raw.get('provider_finish_reason')=='stop'
                    and proof['req_id'], '原取答证据与任务不符')
            out = adapt(dict(ok=True,task_name='router',resolved_config=dict(model=model),
                             parsed_output=None,llm_result=raw),model)
            require(out['ok'],'原取答不可恢复')
            text = out['parsed_output']['text']
            item.update(proof_hash=digest(proof),req_id=proof['req_id'],recovery='历史正文待复核')
        if not text and r['fault']=='unrecoverable_chat':
            review.append(dict(item,reason='先核对原取答日志，不自动重答'))
            continue
        if group not in prompts:
            prompts[group] = unique_json(checked(folder,s['prompt'],internal=True))['definition']
            require(digest(prompts[group])==s['prompt_hash'],'恢复用裁判提示词已变化')
        item.update(action='judge_only' if text else 'answer_then_judge',reason=r['fault'],
                    case=case,prompt=s['prompt'],prompt_hash=s['prompt_hash'])
        if text:
            item.update(reply=text,reply_hash=digest(text))
            # Split the trusted template first. Never substitute inside user text.
            system,user = prompts[group]['messages']
            require(user['content']==SLOTS,'补评模板不符')
            header,tail = SLOTS.split('{{rubric}}')
            content = header+case['assert'][0]['value']+tail.replace('{{output}}',text)
            item['judge_messages'] = [system,dict(user,content=content)]
        todo.append(item)
    require(not inputs,'取答凭据不属于可恢复题')
    return dict(task=plan['id'],plan_hash=doc['plan_hash'],authorized=False,stage=doc['stage'],
                model=plan['scope']['model'],judge=plan['scope']['judge'],
                answers=sum(t['action']=='answer_then_judge' for t in todo),judges=len(todo),
                todo=todo,review=review,pending=pending,citations=resolved,prompts=prompts)
