"""Agent Eval 任务档案。只读平台；没有启动、重试、改分或发布命令。"""
import argparse
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

SKILL = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(SKILL), str(SKILL/'phase4')]
from core import tasks
from core.review import accept
from core.checks import confirm, label, pending, reconcile
from core.files import digest, require
from task_io import plan_for, verify
from scripts import cortex

ROOT = SKILL.parent/'评测任务'
WORKSPACE = SKILL.parents[1]


def legacy(folder, manifest):
    """Use the original dual-dimension/voting reader, NOT Phase 4 partition semantics."""
    from evaluate import human
    cfg = cortex.profile(manifest)
    cases = cortex.data(cfg['dataset'])
    src, runs, prompts, ledger = cortex.extract(cfg, cases)
    require(runs, '旧协议历史导入需要原裁判 Run')
    valid = [k for k,r in ledger.items() if r['reply']]
    votes = [g for r in ledger.values() for v in r['votes'] for g in v['grades'].values()]
    entry = dict(state='verified', runs=[src['id']]+[r['id'] for r in runs],
                 result_hash=digest(ledger), models=sorted({ledger[k]['model'] for k in valid}),
                 judges=[r['judge'] for r in runs], settings_hash=digest([r['judge_settings'] for r in runs]),
                 status=[r['status'] for r in [src,*runs]], ok=valid,
                 issues={k:'reply' for k in ledger if k not in valid})
    if cfg.get('human'):
        human(cfg['human'],ledger)
        entry['human_items'] = sum('human_scores' in r for r in ledger.values())
    evidence = dict(source=tasks.reference(folder,cfg['dataset']), prompt_hashes=prompts,
                    form=tasks.reference(folder,cfg['human']) if cfg.get('human') else None,
                    cases=sorted(cases), min_valid=cfg['min_valid'], pass_votes=cfg['pass_votes'])
    counts = dict(valid_replies=len(valid), invalid_replies=len(cases)-len(valid),
                  votes=len(votes), valid_votes=sum('issue' not in g for g in votes))
    return evidence, entry, counts


def archive(doc, stage, folder, args):
    manifest = args.manifest.resolve(strict=True)
    raw = tasks.unique_json(manifest)
    doc['artifacts']['manifest'] = tasks.reference(folder, manifest)
    if 'judge_runs' in raw:
        require(not args.db and not args.origin, '旧双维协议只使用原配置的只读数据源')
        evidence, entry, counts = legacy(folder, manifest)
        doc.update(plan=dict(project=label(args.project), id=args.id, protocol='legacy-dual', mode='historical',
                             kind='review', origin=None, scope=None, human='form' if evidence['form'] else 'none',
                             samples=len(evidence['cases']), items=2*len(evidence['cases']), evidence=evidence),
                   progress={'dual':entry}, counts=counts, stage='verified', next_tag=None,
                   next='只用旧双维协议复盘；区分原始输入、有效回复和有效判定')
        return
    require(args.db, '专项历史导入需要 --db')
    plan = doc['plan'] = plan_for(args.id,args.project,raw,args.base,stage,True,args.origin)
    for name, spec in raw.items():
        form = tasks.reference(folder,args.base/spec['form']) if spec.get('form') else None
        plan['sections'][name]['history'] = dict(run=label(spec['run']), form=form,
            previous_run=label(spec['previous_run']) if spec.get('previous_run') else None,
            commit=label(spec['commit']) if spec.get('commit') else None, strict=bool(spec.get('strict')))
    verify(doc,folder,stage=stage,dbpath=args.db,importing=raw)


def refresh(doc, folder):
    if doc['plan']['protocol']=='legacy-dual':
        refs = {k:tasks.checked(folder,v) for k,v in doc['artifacts'].items()}
        require(legacy(folder,refs['manifest']) ==
                (doc['plan']['evidence'],doc['progress']['dual'],doc['counts']), '旧协议版本或结果发生变化')
    else:
        verify(doc,folder)


def build(doc, stage, folder, args):
    if args.action=='import':
        archive(doc,stage,folder,args)
    else:
        spec = tasks.unique_json(args.manifest)
        doc['plan'] = plan_for(args.id,args.project,spec,args.base,stage,False,args.origin)
        require(not any('layers' in tasks.unique_json(stage/s['source']['path'])
                        for s in doc['plan']['sections'].values()), '分层专项须走 prepare.py，不能绕过独立审核')
        verify(doc,folder,stage=stage)
    if args.origin:
        parent, source = tasks.select(args.root,args.origin,args.project)
        refresh(source,parent)
        orig = source['plan']
        require(orig['protocol']=='phase4', '原任务协议不符')
        require(orig['sections'].keys()==doc['plan']['sections'].keys(), '原专项范围不同')
        def ids(s):
            return {k for batch in s['batches'].values() for k in batch}
        for name, section in doc['plan']['sections'].items():
            previous = orig['sections'][name]
            require(section['version']==previous['version'], '复测不允许更换原卷或规则')
            require(ids(section) == ids(previous), '复测题号不符')
            prior = {rid for tag in previous['batches'] for rid in source['progress'].get(tag,{}).get('runs',[])}
            if args.action=='import':
                require(section['history']['previous_run'] in prior, '原任务与 previous_run 不一致')
        doc['plan']['origin_hash'] = source['plan_hash']
    if args.report:
        doc['artifacts']['report'] = tasks.reference(folder,args.report)


def summary(doc):
    p = doc['plan']
    next_action = doc['next']
    if p['human']=='planned' and doc['stage']=='verified':
        next_action = '人机报告已生成' if doc.get('joint_report') else '等待人工盲评：report 取表，填好后 report --forms 回收'
    return dict(id=p['id'],project=p['project'],protocol=p['protocol'],kind=p['kind'],mode=p['mode'],
                human=p['human'], sections=list(p.get('sections',{})), samples=p['samples'],items=p['items'],stage=doc['stage'],
                counts=doc['counts'],next=next_action,next_tag=doc['next_tag'],
                revision=doc['revision'],plan_hash=doc['plan_hash'],
                review=doc.get('review'),round=p.get('preparation',{}).get('round'),
                batches={k:dict(state=v['state'],runs=v['runs'],platform=v.get('status'),error=v.get('error'))
                         for k,v in doc['progress'].items()})


def execute(args):
    if args.action in ('create','import'):
        return summary(tasks.create(args.root,args.id,lambda *parts:build(*parts,args)))
    if args.action=='list':
        return [summary(d) for _,d in tasks.candidates(args.root,project=args.project,run=args.run)]
    folder, doc = tasks.select(args.root,args.id,args.project,args.run)
    refresh(doc,folder)
    if args.action=='resume':
        return summary(doc)
    require(doc['revision']==args.rev, '修订号已变化，请先 resume')
    if args.action=='review':
        accept(doc,folder,args.path)
    elif args.action=='confirm':
        confirm(doc,args.hash,args.record,smoke_only=args.smoke_only,remaining=args.remaining)
    elif args.action=='close':
        require(doc['stage']=='awaiting_remaining', '仅能在冒烟已核验且余量未授权时结项')
        doc['closure'] = dict(record=label(args.record), at=tasks.now())
    elif args.action=='pending':
        pending(doc,args.tag)
    elif args.action=='bind':
        entry = doc['progress'].get(args.tag)
        require(entry and entry['state']=='unknown', '只能核对未知提交，不能改绑已知 Run')
        entry['runs'] = [label(args.rid)]
        verify(doc,folder,dbpath=args.db)
    elif args.action=='attach':
        require(args.kind not in doc['artifacts'], '已有同类交付物，不能覆盖')
        doc['artifacts'][args.kind] = tasks.reference(folder,args.path)
    if doc['plan']['protocol']=='phase4':
        reconcile(doc)
    tasks.save(folder,doc)
    return summary(doc)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,default=ROOT,help='个人任务根目录')
    actions = parser.add_subparsers(dest='action',required=True)
    for cmd in ('create','import'):
        p = actions.add_parser(cmd)
        p.add_argument('id')
        p.add_argument('manifest', type=Path)
        p.add_argument('--project',required=True)
        p.add_argument('--origin')
        p.add_argument('--base',type=Path,default=WORKSPACE,help='输入相对路径的起点，默认工作区')
        p.add_argument('--report',type=Path)
        if cmd=='import':
            p.add_argument('--db',type=Path)
    for cmd in ('list','resume'):
        p = actions.add_parser(cmd)
        if cmd=='resume':
            p.add_argument('id',nargs='?')
        p.add_argument('--project')
        p.add_argument('--run')
    for cmd in ('review','confirm','close','pending','bind','sync','attach'):
        p = actions.add_parser(cmd)
        p.add_argument('id')
        p.add_argument('--rev',required=True,type=int)
        if cmd=='review':
            p.add_argument('path',type=Path)
        if cmd=='confirm':
            part = p.add_mutually_exclusive_group()
            part.add_argument('--smoke-only',action='store_true',help='仅授权首个冒烟批次，禁止自动恢复评分')
            part.add_argument('--remaining',action='store_true',help='首批通过后凭新授权确认余量')
            p.add_argument('--hash',required=True)
        if cmd in ('confirm','close'):
            p.add_argument('--record',required=True,help='PM 明确确认的引用编号；不是密钥')
        if cmd in ('pending','bind'):
            p.add_argument('tag')
        if cmd=='bind':
            p.add_argument('rid')
            p.add_argument('--db',type=Path)
        if cmd=='attach':
            p.add_argument('kind',choices=('report','workbook','candidates'))
            p.add_argument('path',type=Path)
    parser.set_defaults(project=None,run=None)
    print(json.dumps(execute(parser.parse_args()),ensure_ascii=False,indent=2))


if __name__=='__main__':
    try:
        main()
    except (ValueError,KeyError,AttributeError,TypeError,OSError,ImportError,sqlite3.Error,subprocess.SubprocessError) as exc:
        sys.exit('停止：'+str(exc))
