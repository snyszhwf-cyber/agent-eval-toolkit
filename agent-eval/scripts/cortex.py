"""Read-only Cortex adapter. Never use the latest run or endpoint implicitly."""
import json, re, sqlite3, sys
from collections import Counter
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.files import digest, dump, index, load, require  # re-export for older callers

RULES = {'共情达标': (['E1','E2','E3'], 2), '自然口语化达标': (list('ABCD'), 3)}
LABELS = [k for keys,_ in RULES.values() for k in keys]

def profile(p):
    config=load(p)
    for k in ['database','dataset','input_template','human','assertion_template','extra_anchors']:
        if config.get(k): config[k]=Path(p).resolve().parent/config[k]
    return config

def data(path):
    cases=index(load(path),lambda x:x['metadata']['case_id'])
    require(cases,'空集')
    for k,x in cases.items():
        conv=x['vars']['request_body'].get('conversation')
        require(isinstance(conv,list) and conv and conv[-1]['role']=='user', f'{k} 缺少直跑对话或末轮非用户；检查是否误传回放集')
        require(all(m['role'] in ('assistant','user') and isinstance(m['text'],str) and m['text'].strip() for m in conv),f'{k} 轮次有误')
        require(x['metadata'].get('scenario_tag') and x['assert'],f'{k} 场景或断言缺失')
    return cases

def inspect_data(cases):
    a=list(cases.values())
    return {'total':len(a),'scenes':dict(Counter(x['metadata']['scenario_tag'] for x in a)),
            'multi_turn':sum(len(x['vars']['request_body']['conversation'])>1 for x in a),
            'duplicate_contexts':len(a)-len({digest(x['vars']['request_body']['conversation']) for x in a}),
            'prompts':sorted({y['rubricPrompt'] for x in a for y in x['assert']})}

def validate_assertions(case,conv,cfg):
    checks=index(case['assert'],lambda x:x['metric'])
    require(checks.keys()==RULES.keys(),'断言不是双维协议；不要把旧版分项或其他任务合并')
    for name,a in checks.items():
        payload=json.loads(a['value'])
        require((payload.get('对话') if isinstance(payload,dict) else payload)==conv,'裁判收到的上下文不一致')
        require(a['rubricPrompt']=='prompt://'+cfg['rubrics'][name] and a['threshold']==1 and a['type']=='llm-rubric','提示词版本或阈值不符：'+name)
    return checks

def prepare(cfg,cases):
    """Rebuild DIRECT input, not frozen replies. Preserve original request bodies."""
    bank=index(load(cfg['assertion_template']),lambda x:x['metadata']['case_id'])
    extra=load(cfg['extra_anchors']) if cfg.get('extra_anchors') else {}
    require(bank and set(bank)<=set(cases) and set(cases)-set(bank)==set(extra),'补充锚点须恰好覆盖缺失 ID')
    template=next(iter(bank.values()))['assert']
    require([a['metric'] for a in template]==list(RULES),'模板顺序错误')
    result=[]
    for k,case in cases.items():
        conv=case['vars']['request_body']['conversation']
        if k in bank:
            checks=bank[k]['assert']
        else:
            anchors=extra[k]
            require(set(anchors)=={'E1 情绪理解','E2 上下文理解','E3 回应方式'} and all(anchors.values()),'缺锚点 '+k)
            checks=[dict(a,value=json.dumps(v,ensure_ascii=False,separators=(',',':'))) for a,v in zip(template,[{'对话':conv,'本题参考锚点':anchors},conv])]
        x={**case,'assert':checks,'threshold':1}
        validate_assertions(x,conv,cfg)
        result.append(x)
    return result

def reply(row):
    p=json.loads(row['provider_output_json'] or 'null') or {}
    body=p.get('parsed_output') or {}
    model=(p.get('resolved_config') or {}).get('model') or '未记录'
    if row['rest_status']!='SUCCEEDED' or p.get('ok') is not True: return '',model,'请求异常'
    if body.get('llm_intent')!='CHAT': return '',model,'非 CHAT：'+str(body.get('llm_intent'))
    frames=body.get('reply_frames')
    text=''.join(f['text'] for f in frames if isinstance(f,dict) and isinstance(f.get('text'),str)).strip() if isinstance(frames,list) else ''
    return text,model,'' if text else '空正文'

def passed(values,minimum):
    return min(values)>=1 and values.count(2)>=minimum

def grade(a,name,text):
    keys,minimum=RULES[name]
    if not text or not a or a.get('status') not in ('PASS','FAIL'): return {'issue':'服务或结果缺失'}
    reason=(a.get('reason') or '').replace(r'\n','\n').strip()
    matches=[re.fullmatch(r'\s*(E[123]|[ABCD])\s*[=＝:：]\s*([012])\s*[|｜]\s*([^|｜]+?)\s*[|｜]\s*([^|｜]+?)\s*',line) for line in reason.splitlines()]
    if not all(matches) or [m[1] for m in matches]!=keys: return {'issue':'分项格式异常'}
    scores={m[1]:int(m[2]) for m in matches}; ok=passed(list(scores.values()),minimum)
    if a.get('score')!=int(ok) or (a['status']=='PASS')!=ok: return {'issue':'总判与分项矛盾'}
    warnings=[m[1] for m in matches if m[3].strip() not in text and not (keys[0]=='E1' and m[3].strip().strip('「」')=='缺失')]
    return {'pass':ok,'scores':scores,'evidence_warnings':warnings,'reason':reason}

def get_run(db,rid,approved=()):
    r=db.execute('SELECT id,status,stage,error_code,started_at,completed_at,rest_completed_count,eval_completed_count FROM run_log WHERE id=?',(rid,)).fetchone()
    require(r is not None,'找不到指定 Run：'+rid)
    require(r['status'] in ('COMPLETED','COMPLETED_WITH_ERRORS') or (rid in approved and r['status']=='FAILED' and r['error_code']=='REPORT_STAGE_FAILED'),f"{rid} 不可采信：{r['status']}")
    rows=index(db.execute('SELECT case_key,case_definition_json,provider_output_json,rest_status FROM case_result WHERE run_id=? ORDER BY ordinal',(rid,)),lambda x:x['case_key'])
    return dict(r),rows

def extract(cfg,cases):
    source=cfg.get('source_run'); ids=cfg.get('judge_runs',[])
    require(source,'未指定 source_run，不自动选取历史回复')
    require(len(ids)==len(set(ids)),'裁判轮次重复')
    if ids: require(1<=cfg['pass_votes']<=cfg['min_valid']<=len(ids) and cfg['pass_votes']>len(ids)/2,'检查固定多数票门槛与最低有效票数')
    with closing(sqlite3.connect(cfg['database'].resolve().as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory=sqlite3.Row;db.execute('PRAGMA query_only=ON');db.execute('BEGIN')
        src,rows=get_run(db,source);require(rows.keys()==cases.keys(),'源 Run 与计划集 ID 不同，请核对版本')
        ledger={};valid={};runs=[];contracts={};prompt_hashes={}
        for k,r in rows.items():
            x=json.loads(r['case_definition_json']);body=x['vars']['request_body'];conv=body['conversation']
            require(x['metadata']['case_id']==k and body==cases[k]['vars']['request_body'],k+' 源输入变化')
            text,model,issue=reply(r)
            row={'id':k,'scene':x['metadata']['scenario_tag'],'model':model,'issue':issue,'input_hash':digest(body),'context_hash':digest(conv),'reply_hash':digest(text) if text else None,
                 'context':'\n'.join(('用户：' if m['role']=='user' else 'Cortex（历史）：')+m['text'] for m in conv),'reply':text,'votes':[]}
            ledger[k]=row
            if text:valid[k]=row
        for rid in ids:
            info,items=get_run(db,rid,cfg.get('approved_report_failures',[]))
            fields=('model','temperature','thinkingLevel','topP','maxOutputTokens','structuredOutput','providerType')
            cols=','.join("json_extract(evaluator_snapshot_json,'$.definition."+key+"')" for key in fields)
            meta=db.execute('SELECT '+cols+',rubric_prompts_snapshot_json FROM run_log WHERE id=?',(rid,)).fetchone()
            info['judge']=meta[0];require(info['judge'],'缺少裁判模型')
            info['judge_settings']=dict(zip(fields,meta[:-1]))
            prompts={p['definition']['promptKey']:digest(p['definition']) for p in json.loads(meta[-1])['items']}
            current={v:prompts[v] for v in cfg['rubrics'].values()}
            require(not prompt_hashes or prompt_hashes==current,'轮次间实际提示词发生变化');prompt_hashes=current
            grades=index(db.execute('SELECT case_key,assertion_results_json FROM eval_result WHERE run_id=?',(rid,)),lambda x:x['case_key'])
            require(set(valid)<=set(items)<=set(ledger) and set(valid)<=set(grades)<=set(items),rid+' 评分与回复 ID 不匹配')
            if info['status']=='FAILED':require(info['eval_completed_count']==info['rest_completed_count']==len(valid)==len(items)==len(grades),rid+' 失败轮评分不完整')
            runs.append(info)
            for k,row in valid.items():
                item=items[k];case=json.loads(item['case_definition_json']);body=case['vars']['request_body']
                require(case['metadata']['case_id']==k and body.get('caseKey',k)==k,k+' 绑定 ID 不符')
                conv=cases[k]['vars']['request_body']['conversation']
                if 'replySha256' in body:require(body['replySha256']==row['reply_hash'],k+' 回放哈希不一致')
                else:require(body.get('conversation')==conv,k+' 直跑上下文不符')
                checks=validate_assertions(case,conv,cfg)
                require(contracts.setdefault(k,digest(checks))==digest(checks),k+' 轮次间断言发生变化')
                text,_,_=reply(item);require(not text or text==row['reply'],k+' 回复发生变化，不能投票')
                actual=index(json.loads(grades[k]['assertion_results_json'] or '[]') or [],lambda a:a['metric'])
                row['votes'].append({'run':rid,'judge':info['judge'],'grades':{n:grade(actual.get(n),n,text) for n in RULES}})
        for k,row in valid.items():row['contract_hash']=contracts.get(k)
        return src,runs,prompt_hashes,ledger
