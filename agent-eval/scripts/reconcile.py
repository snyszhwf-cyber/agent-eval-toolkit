"""Read-only reconciliation of a single blocked H1 paper and its verified supplements."""
import argparse
from pathlib import Path

from execute import ROOT, analyze, machine, tasks
from core.files import digest, dump, require
from recovery import use_citation
from supplement import material, check


def reconcile(folder, proofs=(), reviewed=()):
    doc=tasks.read(folder)
    plan=doc['plan']
    require(plan['human']=='none' and doc['stage']=='blocked' and len(plan['sections'])==1
            and not doc.get('closure') and all(e['state']=='verified' for e in doc['progress'].values()),
            '仅处理已核回的单卷 blocked 纯机评，不处理未知提交')
    name,=plan['sections']
    data=machine.collect_task(folder,doc)
    rows={r['id']:r for r in data['rows']}
    require(len(rows)==len(data['rows'])==plan['items'],'题单不完整')
    for row in rows.values():
        use_citation(row)
    trace=[]
    for parent in sorted((folder/'supplements').glob('*/approval.json')):
        work=parent.parent
        if (work/'reviewed-replay').is_dir():
            work=work/'reviewed-replay'
        auth=tasks.unique_json(work/'approval.json')
        bind=tasks.unique_json(work/'binding.json')
        saved=auth['card']
        action=saved['action']
        card,part,replay=material(folder,doc,action,saved['ids'],reviewed if action=='reviewed_replay' else proofs)
        require(parent.parent.name==digest([card['tag'],card['ids']])[:24] and card==saved
                and auth['hash']==digest(card) and auth['record'],'补测凭证不符')
        entry,patches=check(folder/doc['database'],card,part,bind['run'],bind['suite'],auth['at'],replay)
        require(entry==tasks.unique_json(work/'receipt.json') and entry['state']=='verified'
                and entry['status']=='COMPLETED' and not entry['issues']
                and entry['actual']['prompt_hash']==plan['sections'][name]['prompt_hash']
                and sorted(r['id'] for r in patches)==sorted(card['ids']),'补测与原卷或回执不符')
        for patch in patches:
            old=rows[patch['id']]
            require(old['judge'] is None and old['conversation']==patch['conversation']
                    and old['scale']==patch['scale'] and (not old['reply'] or old['reply']==patch['reply']),
                    '禁止覆盖已有分数、原答或判据')
            old.clear()
            old.update(patch,group=name,run=bind['run'],tag=card['tag'],human_issue='',machine_only=True)
        trace.append(dict(run=bind['run'],action=action,ids=card['ids'],hash=digest(card)))
    require(all(r['judge'] in (0,1,2) and r['reply'] and not r['reply_issue'] and not r['judge_issue']
                and r['human'] is None for r in rows.values()),'仍有缺口，不生成完整报告')
    require(tasks.read(folder)==doc,'任务核验期间发生改变')
    info=data['runs'][name]
    info.pop('retention',None)
    info['run']=' / '.join(dict.fromkeys(r['run'] for r in rows.values()))
    data.update(stage='verified',pending=0,origin_stage=doc['stage'],supplements=trace)
    return data


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('task')
    parser.add_argument('--root',type=Path,default=ROOT)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--proofs',type=Path)
    parser.add_argument('--reviewed',type=Path)
    args=parser.parse_args()
    require(Path(args.task).name==args.task and args.task not in ('','.','..'),'请提供任务 ID')
    require(not args.out.resolve().is_relative_to(args.root.resolve()),'请在任务库外新建输出')
    data=reconcile(args.root/args.task,*[tasks.unique_json(p) if p else [] for p in (args.proofs,args.reviewed)])
    notes=machine.automatic_notes(data)
    notes['decision']='本地跨批次核回，原任务状态保留。仅供复核，不更新基线。'
    analyze.publish(data,notes,args.out,'Loona',workbook=True)
    dump(args.out/'核回记录.json',dict(task=args.task,runs=data['runs'],supplements=data['supplements'],
                                      items=[dict(id=r['id'],run=r['run'],judge=r['judge']) for r in data['rows']]))
    print(len(data['rows']),sum(r['judge']==2 for r in data['rows']),args.out)
