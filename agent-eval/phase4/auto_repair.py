"""One reserved Run per gap. Never rewrite a Run or count both answers."""
from argparse import Namespace
from contextlib import closing
import sqlite3
from adapters import router
from core import tasks
from core.checks import judge_pair
from core.files import digest, dump, require, file_hash
from recovery import queue
import supplement


def eligible(doc, pack):
    gaps = pack['todo']
    if (doc['stage']!='partial' or doc['counts']['issues']!=len(gaps) or pack['pending']
            or pack['review'] or not gaps):
        return []
    s = doc['plan']['scope']
    used = 2*doc['plan']['items'] + sum(doc['execution']['retries'].values())
    if (all(g['action']=='judge_only' and g.get('reply') for g in gaps)
            and len(gaps)<=s.get('max_judge_repairs',1) and (len(gaps)==1 or judge_pair(doc))):
        cost = len(gaps)
    elif len(gaps)==1 and gaps[0]['action']=='answer_then_judge' and gaps[0]['reason']=='upstream_failure':
        cost = 2
    else:
        return []
    return gaps if used+cost<=s['max_calls'] else []


def question_proof(folder,doc,data,proof_hash):
    """Only a checked, complete question from the same call. Never search runtime logs."""
    path = folder/'work/question-proof.json'
    holes = [r for r in data['rows'] if r.get('fault')=='unrecoverable_chat' and r['judge'] is None]
    if proof_hash is None and len(holes)!=1:
        return None
    require(len(holes)==1 and doc['counts']['issues']==1 and not doc['counts']['pending'],
            '仅支持已核回的单个句首提问缺口')
    row, = holes
    key = digest([row['tag'],[row['id']]])[:24]
    if proof_hash is None and not (folder/'supplements'/key/'approval.json').is_file():
        return None  # a local file alone cannot initiate a submission
    require(path.is_file(),'原答凭据缺失，核查原补评占位，不得重发')
    plan = doc['plan']
    scope = plan['scope']
    require(doc.get('automation') and doc['approval']['record']=='auto-'+doc['automation']['group']
            and plan['human']=='none' and scope.get('max_judge_repairs',0)>0 and scope.get('adapter')=='router-v1'
            and path.resolve().parent==folder.resolve()/'work','未获本轮 H1 补评范围')
    proofs = tasks.unique_json(path)
    require(isinstance(proofs,list) and len(proofs)==1 and (proof_hash is None or file_hash(path)==proof_hash),
            '原答凭据改变')
    proof, = proofs
    raw = proof['result']
    require((proof['run'],proof['id'],proof['conversation'])==(row['run'],row['id'],row['conversation'])
            and raw['model']==scope['model'] and raw.get('provider_finish_reason')=='stop'
            and raw['text'].startswith('[CHAT]\n<q>')
            and router.recover(raw['text'],stopped=True)['toolkit_recovery']=='leading_question',
            '非本轮完整原答或非句首提问标记')
    with closing(sqlite3.connect((folder/doc['database']).resolve(strict=True).as_uri()+'?mode=ro',uri=True)) as db:
        records = db.execute("""SELECT c.run_result_hash,c.completed_at,e.eval_status,e.score,e.token_usage_json
            FROM case_result c JOIN eval_result e ON c.run_id=e.run_id AND c.case_key=e.case_key
            WHERE c.run_id=? AND c.case_key=? AND c.reused_from_run_id IS NULL AND e.reused_from_run_id IS NULL""",
            (row['run'],row['id'])).fetchall()
    require(records==[(proof['run_result_hash'],proof['completed_at'],'EVALUATION_ERROR',None,None)],
            '原批次回执不符或已有机评')
    return path,proofs


def repair(folder,doc,data,api=None,*,proof_hash=None):
    """api=None is read-back only, including when resuming the review step."""
    if doc['stage']!='partial':
        return
    path,proofs = question_proof(folder,doc,data,proof_hash) or (None,())
    gaps = eligible(doc,queue(folder,doc,data,proofs))
    if path:
        require(len(gaps)==1 and gaps[0]['action']=='judge_only' and gaps[0].get('proof_hash')==digest(proofs[0])
                and (not proof_hash or file_hash(path)==proof_hash),'仅限本轮原答补评，检查凭据和剩余额度')
    for gap in gaps:
        repair_one(folder,doc,data,api,gap,len(gaps),path,proofs)


def repair_one(folder,doc,data,api,gap,count,path=None,proofs=()):
    card,part,replay = supplement.material(folder,doc,gap['action'],[gap['id']],proofs)
    key = digest([card['tag'],card['ids']])[:24]
    work = folder/'supplements'/key
    record = doc['approval']['record']
    db = folder/doc['database']
    if not work.exists():
        if api is None:
            return
        request = folder/'work'/('auto-'+digest(card)+'.json')
        if not request.exists():
            dump(request,card)
        supplement.submit(api,folder,doc,Namespace(supplement=request,hash=digest(card),
            record=record,smoke_only=False,wait=600,db=db,proofs=path))
    # An interrupted request has a durable reservation. Never replace, repay or guess its result.
    require((work/'receipt.json').is_file(),'补测已占位，结果未知；只核对原补测，不重发')
    auth = tasks.unique_json(work/'approval.json')
    bind = tasks.unique_json(work/'binding.json')
    require(auth['record']==record and auth['hash']==digest(card) and auth['card']==card,
            '补测授权或原题不符')
    entry,rows = supplement.check(db,card,part,bind['run'],bind['suite'],auth['at'],replay)
    require(entry==tasks.unique_json(work/'receipt.json'),'补测结果发生变化')
    info = data['runs'][gap['group']]
    if count==1:
        info['supplement'] = bind['run']
    else:
        info.setdefault('supplements',{})[gap['id']] = bind['run']
    if entry['state']!='verified' or entry['issues']:
        return  # one failed attempt remains isolated
    row, = rows
    old, = [r for r in data['rows'] if (r['group'],r['id'])==(gap['group'],gap['id'])]
    require(old['judge'] is None and row['judge'] in (0,1,2) and not row['reply_issue']
            and old['conversation']==row['conversation'] and old['scale']==row['scale']
            and old['run']==gap['run'] and bind['run']!=old['run'],'补测非原缺口或非有效成绩')
    note = '原答补评' if replay else '定向补取答及评分'
    row.update(group=old['group'],tag=old['tag'],machine_only=True,run=bind['run'],
               original_run=old['run'],supplement=note,warning=note+'，单列待复核；'+row['warning'])
    data['rows'][data['rows'].index(old)] = row
    if 'contrast' in info:
        from phase5.machine import contrast_stats
        spec = doc['plan']['sections'][gap['group']]
        pairs = tasks.unique_json(tasks.checked(folder,spec['source'],internal=True))['pairs']
        info['contrast'] = contrast_stats(pairs,{r['id']:r['judge'] for r in data['rows']})
    # Retain the original partial status and conservative asset gate, even when coverage is restored.
