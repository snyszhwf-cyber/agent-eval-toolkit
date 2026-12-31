"""One approved gap per independent Run. No mutation of the source task or scores."""
from contextlib import closing
from datetime import datetime
import sqlite3
import time

from adapters import router
from core import tasks
from core.checks import judge_pair, label, scope
from core.files import digest, dump, require
from phase5.machine import collect_task
from recovery import queue
from task_io import rebuild, result


def material(folder, doc, action, keys, proofs=()):
    data = collect_task(folder,doc)
    plan = doc['plan']
    limits = scope(plan['scope'])
    pair = doc['stage']=='partial' and judge_pair(doc)
    require(limits.get('adapter')==router.MODE and not doc.get('closure') and len(plan['sections'])==1
            and doc['stage'] in ('blocked','partial') and (doc['counts']['issues']==1 or pair),
            '仅支持已核回的单题缺口或自动范围内两条原答补评')
    manual = action=='reviewed_replay'
    pack = queue(folder,doc,data,() if manual else proofs)
    require(not pack['review'] and len(pack['todo'])==doc['counts']['issues'],'缺少可核验的缺口')
    if pair:
        require(action=='judge_only' and not proofs and not pack['pending']
                and all(g['action']=='judge_only' and g.get('reply') for g in pack['todo']),
                '两处缺口仅允许逐题回放完整原答')
        chosen = [g for g in pack['todo'] if [g['id']]==keys]
        require(len(chosen)==1,'仅可选择一条待补评原答')
        gap, = chosen
    else:
        gap, = pack['todo']
    replay = None
    if action=='remaining':
        require(keys and keys==[r['id'] for r in pack['pending']] and
                len({r['tag'] for r in pack['pending']})==1,'余量与原计划不符')
        tag = pack['pending'][0]['tag']
    elif manual:
        require(keys==[gap['id']] and gap['action']=='answer_then_judge' and len(proofs)==1,
                '只允许对未获评分的补取答单题进行单独确认的回放')
        tag = gap['tag']
    else:
        require(keys==[gap['id']] and action==gap['action'],'题号或补测方式与核验结果不符')
        tag = gap['tag']
        replay = gap.get('reply')
        require((action=='judge_only')==bool(replay),'缺少冻结原答或错误重答')
    part = rebuild(folder,plan)[0][tag]
    cases = [c for c in part['cases'] if c['metadata']['case_id'] in keys]
    require(keys==[c['metadata']['case_id'] for c in cases],'补测题号与原卷不符')
    if manual:
        prior = folder/'supplements'/digest([tag,keys])[:24]
        receipt = tasks.unique_json(prior/'approval.json')
        binding = tasks.unique_json(prior/'binding.json')
        original,_,_ = material(folder,doc,'answer_then_judge',keys)
        require(original==receipt['card'] and digest(original)==receipt['hash'],'补取答凭证不符')
        entry,rows = check(folder/doc['database'],original,dict(part,cases=cases),binding['run'],
                           binding['suite'],receipt['at'],None)
        proof, = proofs
        raw = proof['result']
        require(entry['status']=='COMPLETED_WITH_ERRORS' and rows[0].get('fault')=='unrecoverable_chat'
                and proof['run']==binding['run'] and proof['id']==keys[0] and proof['req_id']
                and proof['conversation']==rows[0]['conversation'] and raw['ok'] is True
                and raw['provider_finish_reason']=='stop' and raw['model']==limits['model']
                and raw['tool_calls']==[] and not raw.get('error_code') and not raw.get('error_msg'),
                '补取答日志或原 Run 不可采信')
        lines = raw['text'].splitlines()
        require(len(lines)==4 and lines[2]=='{}' and lines[3]=='{"selected":[],"domain":"embodied"}',
                '与单独复核的控制行不符')
        replay = router.recover('\n'.join(lines[:2]))['text']
    card = dict(task=plan['id'],plan_hash=doc['plan_hash'],revision=doc['revision'],action=action,
                ids=keys,tag=tag,scope=dict(limits,max_calls=len(keys)*(1 if replay else 2),max_retries=0),
                package_hash=digest(pack),answers=0 if replay else len(keys),judges=len(keys))
    if manual:
        card.update(source_run=binding['run'],proof_hash=digest(proof),approved_text=replay)
    return card,dict(part,cases=cases),replay


def check(dbpath,card,part,rid,sid,started,replay):
    evidence = {}
    with closing(sqlite3.connect(dbpath.resolve(strict=True).as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        entry = result(db,part,rid,evidence=evidence,isolate=True)
    x,limits = entry['actual'],card['scope']
    require(x['suite']==sid and not x['source_run'] and
            datetime.fromisoformat(entry['created'])>=datetime.fromisoformat(started) and
            all(x[k]==limits[k] for k in ('endpoint_hash','evaluator_hash','judge')),
            '补测 Run 配置、时间或来源不符')
    if entry['state']=='verified':
        require(x['models']==[limits['model']] or (not x['models'] and not entry['ok']
                and all(r['reply_issue'] for r in evidence[rid])), '补测本体模型不符')
        if replay:
            row, = evidence[rid]
            require(row['reply']==replay and row.get('recovery')=='replay','未逐字回放原答')
    return entry,evidence.get(rid,[])


def submit(api,folder,doc,args):
    expected = tasks.unique_json(args.supplement)
    require(args.hash==digest(expected) and args.record and not args.smoke_only
            and args.wait>0 and args.db.resolve()==(folder/doc['database']).resolve()
            and api.port==doc['execution']['port'],'缺少本次确认、指纹不匹配或运行位置不符')
    card,part,replay = material(folder,doc,expected['action'],expected['ids'],
                                tasks.unique_json(args.proofs) if args.proofs else ())
    require(card==expected,'补测范围已变化，请重新核对')
    limits = card['scope']
    selection = api.selection(limits)
    work = folder/'supplements'/digest([card['tag'],card['ids']])[:24]
    if card['action']=='reviewed_replay':
        require(args.record!=tasks.unique_json(work/'approval.json')['record'],'特殊回放需独立确认')
        work = work/'reviewed-replay'
    require(not work.exists(),'已有提交占位，查原补测 Run，不得重发')
    record = label(args.record)
    work.mkdir(parents=True)
    started = tasks.now()
    dump(work/'approval.json',dict(card=card,record=record,at=started,hash=args.hash))
    name = 'AE-repair-'+args.hash[:20]
    api.ensure_prompt(part['prompt'])
    sid = api.new_suite(name,part['cases'])
    selection.update(suiteId=sid)
    preview = api.request('runs/preflight',selection)
    require(preview['caseCount']==card['judges'] and preview['rubricPromptKeys']==[part['prompt']['definition']['promptKey']]
            and all(preview[k]==v for k,v in selection.items()),'补测预检不符')
    rid = label(api.request('runs',dict(selection,runMode='PIPELINE',name=name))['id'])
    dump(work/'binding.json',dict(run=rid,suite=sid))
    path = 'runs/'+rid
    entry,_ = check(args.db,card,part,rid,sid,started,replay)
    run = api.request(path)
    require(entry['status']==run['status']=='READY' and run['stage']=='REST' and run['name']==name
            and run['runMode']=='PIPELINE' and run['suite']['hash']==entry['actual']['suiteHash']
            and api.selection(limits)=={k:v for k,v in selection.items() if k!='suiteId'},'补测启动前配置变化')
    bodies = [c['vars']['request_body'] for c in part['cases']]
    with router.serve(bodies,limits['model'],replay=replay):
        api.request(path+'/start',dict(expectedRevision=run['lockRevision']))
        deadline = time.monotonic()+args.wait
        while True:
            run = api.request(path)
            if run['status'] in ('COMPLETED','COMPLETED_WITH_ERRORS','FAILED','INTERRUPTED','CANCELLED','CANCELED'):
                break
            require(time.monotonic()<deadline or run['stage']=='REST','等待超时，核查原 Run，不重发')
            time.sleep(1)
    entry,_ = check(args.db,card,part,rid,sid,started,replay)
    dump(work/'receipt.json',entry)
    return dict(run=rid,receipt=str(work/'receipt.json'),status=entry['status'],valid=len(entry.get('ok',[])),
                issues=entry.get('issues'),replayed=bool(replay))
