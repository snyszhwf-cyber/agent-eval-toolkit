"""Explicit live Loona workflow or offline replay. No worker, no second model client."""
from datetime import datetime
from pathlib import Path
import subprocess
import time
from xml.etree.ElementTree import ParseError

from adapters.cortex_eval import Cortex, execute
from core import tasks,specialties
from core.checks import confirm, reconcile, scope
from core.files import digest,dump,require,file_hash
from core.review import gate
from phase5 import cloud,efficiency,finish,machine
from scripts.task import ROOT,refresh
from auto_repair import repair


# Pinned to the local Loona integration, not "whatever model happens to be available".
PROFILE = dict(model='deepseek-v4.1-flash-1017',judge='gemini-3.8-flash',adapter='router-v1',
    endpoint_hash='fbb64fc074cb339ef9e289459d455e69aaca76d86e962141a174358d4be89130',
    evaluator_hash='df902d983c050d3e7fb0f6be5b6f73798f848ae8fc52e815c48383160538ea0b',
    destinations=['127.0.0.1','dashscope.aliyuncs.com','generativelanguage.googleapis.com'])
CLOUD_ERRORS = (ValueError,KeyError,TypeError,AttributeError,OSError,subprocess.SubprocessError,ParseError)


def policy(items,human):
    require(human in ('none','planned') and 0<items<=60,'超出 Loona 自动方案')
    extra = dict(isolate_one=True,max_judge_repairs=2) if human=='none' else {}
    return dict(PROFILE,max_calls=2*items+(2 if extra else 0),max_retries=0,resume_preflight=True,**extra)


def preflight(docs,hashes,local):
    require(1<=len(docs)<=3 and hashes==[d['plan_hash'] for d in docs]
            and len(set(hashes))==len(docs),'自动批次须逐卷匹配完整计划指纹，最多三卷')
    plans = [d['plan'] for d in docs]
    require(sum(p['items'] for p in plans)<=60 and len({(p['human'],p['mode']) for p in plans})==1,
            '单次总量上限 60 题，不混合人评或协议')
    expected = dict(group=digest([hashes,PROFILE]),local=local)
    for doc,p in zip(docs,plans):
        require(p['project']=='Loona' and p['protocol']=='phase4' and p['kind'] in ('new','retest')
                and len(p['sections'])==1 and not next(iter(p['sections'].values()))['pilot']
                and p.get('preparation') and not gate(doc) and not doc.get('closure'),
                '仅限独立复核通过的新正式 Loona 专项')
        limits = scope(p['scope'])
        batches = list(next(iter(p['sections'].values()))['batches'].values())
        require(p['items']<=5 or (len(batches)==2 and len(batches[0])<=5),
                '超过 5 题须先小批核验，不允许整卷直跑')
        max_scope = policy(p['items'],p['human'])
        # Older frozen plans retain exactly their old permissions. Never upgrade on resume.
        for key in ('resume_preflight','max_judge_repairs'):
            if key not in limits:
                max_scope.pop(key,None)
        if 'max_judge_repairs' in limits and 'max_judge_repairs' in max_scope:
            max_scope['max_judge_repairs'] = limits['max_judge_repairs']
        require(2*p['items']<=limits['max_calls']<=max_scope['max_calls']
                and limits==dict(max_scope,max_calls=limits['max_calls']),
                '配置、模型、目的地、隔离策略或预算不在自动范围')
        if doc['approval']:
            require(doc.get('automation')==expected and doc['approval']['action']=='execute'
                    and doc['approval']['record']=='auto-'+expected['group'],'不继承手工或其他轮次授权')
        else:
            require(doc['stage']=='planned' and not doc['progress'],'禁止重用历史进度')
    require(len({next(iter(p['sections'])) for p in plans})==len(plans),'专项重复')
    return expected


def advance(pairs,args):
    require(args.root.resolve()==ROOT.resolve() and args.port==4310,'仅支持本机默认任务库及 Eval')
    docs = [doc for _,doc in pairs]
    refreshed = []
    for folder,doc in pairs:
        before = digest(doc['progress'])
        refresh(doc,folder)
        if before!=digest(doc['progress']):
            refreshed.append((folder,doc))
    batch = preflight(docs,args.hashes,args.local_only)
    proof_task = None
    if getattr(args,'question_proof',None) is not None:
        require(not args.notes and not args.forms and all(d['approval'] and d['stage'] in ('partial','verified')
                and d['plan']['human']=='none' for d in docs),'原答凭据只用于已核回的本轮 H1 任务')
        matches = [f for f,d in pairs if d['stage']=='partial' and (f/'work/question-proof.json').is_file()
                   and file_hash(f/'work/question-proof.json')==args.question_proof]
        require(len(matches)==1,'须唯一匹配已核实的原答凭据')
        proof_task = matches[0]
    for folder,doc in refreshed:
        tasks.save(folder,doc)
    ledger = pairs[0][0]/'work'
    session = ledger/'自动批次.json'
    api = Cortex(4310)
    if not session.exists():
        require(not any(d['approval'] for d in docs) and not args.notes and not args.forms,
                '未找到原自动批次；交付或回收不触发实跑')
        seen = set()
        for folder,doc in pairs:
            plan = doc['plan']
            api.selection(plan['scope'])
            source = next(iter(plan['sections'].values()))['source']
            for c in tasks.unique_json(tasks.checked(folder,source,internal=True))['cases']:
                key = digest(c['request_body']['conversation'])
                require(key not in seen,'跨卷或卷内重复对话，请先核对')
                seen.add(key)
        account = None
        if not args.local_only:
            try:
                account = cloud.account(ledger)
            except CLOUD_ERRORS:
                pass  # never let an unavailable cloud service invalidate the evaluation
        dump(session,dict(batch=batch,account=account,started=tasks.now()))
    state = tasks.unique_json(session)
    require(state['batch']==batch,'批次或发布范围已变，不继承原记录')
    for folder,doc in pairs:
        if args.notes or args.forms:
            require(doc['approval'] and doc['stage'] in ('verified','partial'),'交付不启动、续跑或补测')
            continue
        if not doc['approval']:
            confirm(doc,doc['plan_hash'],'auto-'+batch['group'])
            doc['automation'] = batch
            reconcile(doc)
            tasks.save(folder,doc)
        if doc['stage'] not in ('verified','partial'):
            execute(api,folder,doc,specialties.DATABASE,auto=True)
        if doc['stage'] not in ('verified','partial'):
            return dict(status=doc['stage'],task=folder.name,next=doc['next'])
        if doc['stage']=='partial':
            if proof_task is None or folder==proof_task:
                repair(folder,doc,machine.collect_task(folder,doc),api,
                       proof_hash=args.question_proof if proof_task else None)
    if docs[0]['plan']['human']=='planned' and not args.forms:
        from phase5.review import handoff
        return dict(status='等待人工盲评',forms=[handoff(f,d) for f,d in pairs])
    return None


def workflow(args):
    started = time.monotonic()
    pairs = [tasks.select(args.root,key) for key in args.ids]
    docs = [d for _,d in pairs]
    require(args.pm_turns is None or args.pm_turns>=0,'人工交互轮数不能为负')
    args.sandbox = not args.live
    if args.live:
        require(not args.out and args.hashes,'实跑须绑定顺序一致的指纹，不自定义交付目录')
        wait = advance(pairs,args)
        if wait:
            return wait
        require(bool(args.forms)==(docs[0]['plan']['human']=='planned'),'与冻结评分模式不符')
    else:
        require(not getattr(args,'question_proof',None),'离线不接收补评请求')
        require(not args.hashes and (not args.notes or args.out),'离线不收授权；交付需独立 --out')
        if args.notes and args.out.exists():
            require((args.out/'效率记录.json').is_file(),'请另选新目录，不能修改旧版报告')
    prepared = finish.gather(args.root,args.ids,args.forms,auto=True)
    if not args.notes:
        packet = finish.packet(prepared[0])
        packet['next'] = 'Codex 立即逐题复核并用同一 auto 命令加 --notes 收尾；不等待 PM，不重新取答。'
        return packet
    data,sources,_,db = prepared
    metrics = efficiency.measure(data,sources,db,docs,args.pm_turns if args.live else None)
    ledger = pairs[0][0]/'work'
    if args.live:
        session = tasks.unique_json(ledger/'自动批次.json')
        args.out = args.root.parent/'评测产出'/('自动-'+session['batch']['group'][:16])
    render = time.monotonic()
    result = finish.finish(args,prepared,metrics)
    folder = Path(result['directory'])
    delivered = time.monotonic()
    stats = dict(metrics,offline=not args.live,verify_s=round(render-started,3),
                 deliver_s=round(delivered-render,3),assets=None)
    if result['assets'] and all('candidates' in a for a in result['assets']):
        stats['assets'] = {k:sum(a[k] for a in result['assets']) for k in ('candidates','review','regression','invalid')}
    if args.live and not args.local_only:
        try:
            result['feishu'] = cloud.publish(folder,ledger,session['account'])
            if not (folder/'飞书核验回执.json').exists():
                dump(folder/'飞书核验回执.json',result['feishu'])
        except CLOUD_ERRORS as exc:
            result['feishu'].update(published=None if (ledger/'飞书提交占位.json').exists() else False,
                                    verified=False,error=str(exc),next='核查飞书账号或回执，仅恢复交付，不重跑')
            receipt = ledger/'飞书创建回执.json'
            if receipt.exists():
                result['feishu'].update(published=True,url=tasks.unique_json(receipt)['url'])
    stats['closeout_s'] = round(time.monotonic()-started,3)
    if args.live:
        stats['auto_wall_s'] = round((datetime.fromisoformat(tasks.now())-datetime.fromisoformat(session['started'])).total_seconds(),3)
    report = folder/'效率记录.json'
    if not report.exists():
        dump(report,stats)
    result['efficiency'] = tasks.unique_json(report)
    result['status'] = ('离线验收' if args.sandbox else '本地交付' if args.local_only else
                        '已发布并核验' if result['feishu'].get('verified') else '本地已交付，飞书待核查')
    result['attention'] = []
    if result['feishu'].get('warning') or not (result['feishu'].get('verified') or result['feishu'].get('status')=='passed'):
        result['attention'].append('飞书预检、回读或资源警告待核查')
    if result['feishu'].get('error'):
        result['attention'].append('飞书交付未核验，不要重复建文档')
    if stats['assets'] is None or len(result['assets'])!=len(sources):
        result['attention'].append('候选沉淀不完整，核查资产回执')
    if metrics['unresolved']:
        result['attention'].append('技术缺失已隔离，不按零分计')
    return result
