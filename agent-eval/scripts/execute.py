"""本地专项评测。仅 run 与受限的 auto --live 可提交；auto --offline 仅回放。"""
import argparse
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

SKILL = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(SKILL), str(SKILL/'phase4')]
from adapters.cortex_eval import Cortex, execute
from core import tasks, specialties  # specialties is also imported by offline fixtures
from core.files import digest, dump, require
from recovery import queue
from phase5 import analyze, machine
from scripts.task import ROOT, WORKSPACE, summary


def deliver(folder, doc, notes_path=None, *, workbook=True, forms=None):
    if doc['plan']['human']=='planned':
        from phase5.review import handoff
        return handoff(folder,doc,forms,notes_path,workbook)
    require(forms is None,'追加人评请用 review --mode joint，不改原报告')
    data = machine.collect_task(folder,doc)
    notes = tasks.unique_json(notes_path) if notes_path else machine.automatic_notes(data)
    analyze.validate_notes(data,notes)
    key = 'machine-'+digest([notes,workbook])[:16]
    out = folder/'deliverables'/key
    repair = None
    if (doc['counts']['issues'] and doc['plan']['kind'] in ('new','retest')
            and all(e['state']=='verified' for e in doc['progress'].values())):
        repair = queue(folder,doc,data)
    if key not in doc['artifacts']:
        report = analyze.publish(data,notes,out,doc['plan']['project'],workbook=workbook)
        doc['artifacts'][key] = tasks.reference(folder,report)
        if repair:
            dump(out/'定向恢复包.json',repair)
            doc['artifacts'][key+'-recovery'] = tasks.reference(folder,out/'定向恢复包.json')
        if workbook:
            doc['artifacts'][key+'-xlsx'] = tasks.reference(folder,out/analyze.BOOK)
        tasks.save(folder,doc)
    # Run summaries are never evidence of independent semantic review.
    result = dict(summary=machine.summary(data),directory=str(out),revision=doc['revision'],assets=[])
    if doc['stage'] in ('verified','partial') and not data['sample']:
        result['next'] = '待复核，未沉淀：同轮执行 finish '+doc['plan']['id']+'；多卷一起交付时传全部任务 ID。'
    if key+'-recovery' in doc['artifacts']:
        result['recovery'] = str(folder/doc['artifacts'][key+'-recovery']['path'])
    elif repair:
        result['recovery'] = '仅本地核对：execute.py recovery '+doc['plan']['id']+' --out <新文件.json>'
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,default=ROOT)
    parser.add_argument('--port',type=int,default=4310)
    commands = parser.add_subparsers(dest='action',required=True)
    commands.add_parser('configs',help='只列出本地平台配置标识、指纹和目标主机')
    budget = commands.add_parser('policy',help='离线打印 Loona 单卷自动范围，不授权')
    budget.add_argument('items',type=int)
    budget.add_argument('--human',choices=('none','planned'),required=True)
    auto = commands.add_parser('auto',help='已审核专项：连续执行、预检恢复、原答补评、复核、交付')
    auto.add_argument('ids',nargs='+')
    mode = auto.add_mutually_exclusive_group(required=True)
    mode.add_argument('--offline',action='store_true',help='只读原任务；隔离资产，绝不调用模型、发布')
    mode.add_argument('--live',action='store_true',help='仅本次明确实跑；在预授权范围内执行并创建个人飞书报告')
    auto.add_argument('--hashes',nargs='+',help='全部冻结计划指纹，与任务逐一对应')
    auto.add_argument('--local-only',action='store_true',help='不创建云文档')
    auto.add_argument('--question-proof',metavar='SHA256',help='仅续查本轮 H1 单个句首提问缺口，指定已核对的本地原答凭据文件指纹')
    auto.add_argument('--forms',nargs='+',type=Path)
    auto.add_argument('--notes',type=Path)
    auto.add_argument('--out',type=Path,help='离线验收独立目录')
    auto.add_argument('--pm-turns',type=int,help='本次需求后真实的人工回复轮数，未知留空')
    final = commands.add_parser('finish',help='离线：纯机评或人机对照，逐题复核后统一交付')
    final.add_argument('ids',nargs='+')
    human = final.add_mutually_exclusive_group()
    human.add_argument('--forms',type=Path,nargs='+',help='与任务 ID 一一对应的已填盲评表目录')
    human.add_argument('--calibration',action='store_true',help='只读核对历史档案已绑定的人评表')
    final.add_argument('--notes',type=Path,help='本轮逐题复核；省略时只返回证据与快照')
    final.add_argument('--out',type=Path,help='无 notes 时为新模板文件；有 notes 时为新交付目录')
    final.add_argument('--sandbox',action='store_true',help='仅在交付目录内验证候选沉淀')
    review_cmd = commands.add_parser('review',help='离线：纯机评复盘 / 联合盲评 / 冻结裁判校准')
    review_cmd.add_argument('id')
    review_cmd.add_argument('--mode',choices=('machine','joint','calibration'),required=True)
    review_cmd.add_argument('--forms',type=Path,help='joint 回收目录；省略时只生成盲评表')
    review_cmd.add_argument('--out',type=Path,help='新目录；复盘时不指定则只看分析与模板')
    review_cmd.add_argument('--notes',type=Path)
    review_cmd.add_argument('--markdown-only',action='store_true')
    repair = commands.add_parser('recovery',help='只读核验后导出定向恢复包，不提交、不回填')
    repair.add_argument('id')
    repair.add_argument('--out',type=Path,required=True)
    repair.add_argument('--proofs',type=Path,help='可选，本地核对过的原始取答凭据 JSON 数组')
    for cmd in ('run','inspect','report'):
        sub = commands.add_parser(cmd)
        sub.add_argument('id')
        if cmd=='run':
            sub.add_argument('--db',type=Path,default=WORKSPACE/'cortex-eval/.cortex-eval/db/cortex-eval.sqlite3')
            sub.add_argument('--rev',type=int,required=True)
            sub.add_argument('--wait',type=int,default=600,help='前台轮询秒数，结束不取消平台作业')
            sub.add_argument('--smoke-only',action='store_true')
            sub.add_argument('--supplement',type=Path,help='另行确认的定向补测卡；不复用历史授权')
            sub.add_argument('--hash',help='补测卡指纹')
            sub.add_argument('--record',help='本次补测授权引用')
            sub.add_argument('--proofs',type=Path,help='补评所需的已核对原答凭据')
        if cmd=='report':
            sub.add_argument('--notes',type=Path)
            sub.add_argument('--forms',type=Path,help='已计划人评：回收盲评表取复核模板，补齐 --notes 后统一交付')
        if cmd!='inspect':
            sub.add_argument('--markdown-only',action='store_true')
    args = parser.parse_args()
    if args.action in ('auto','policy'):
        from scripts.automatic import workflow,policy
        return workflow(args) if args.action=='auto' else policy(args.items,args.human)
    if args.action=='configs':
        return list(Cortex(args.port).configs())
    if args.action=='finish':
        from phase5.finish import finish
        return finish(args)
    folder,doc = tasks.select(args.root,args.id)
    if args.action=='review':
        from phase5.review import review
        return review(folder,doc,args)
    if args.action=='recovery':
        data = machine.collect_task(folder,doc)
        pack = queue(folder,doc,data,tasks.unique_json(args.proofs) if args.proofs else ())
        dump(args.out,pack)
        return dict(file=str(args.out),answers=pack['answers'],judges=pack['judges'],
                    **{k:len(pack[k]) for k in ('review','pending','citations')})
    if args.action=='inspect':
        return analyze.inspect(machine.collect_task(folder,doc))
    if args.action=='report':
        return deliver(folder,doc,args.notes,workbook=not args.markdown_only,forms=args.forms)
    require(args.rev==doc['revision'], '任务已变化，先 resume')
    if args.supplement:
        require(doc['plan']['human']=='none','定向补测只适用于纯机评')
        from supplement import submit
        return submit(Cortex(args.port),folder,doc,args)
    require(not (args.hash or args.record or args.proofs),'补测参数只允许搭配 --supplement')
    execute(Cortex(args.port),folder,doc,args.db,wait=args.wait,smoke_only=args.smoke_only)
    result = summary(doc)
    if doc['plan']['human']=='planned' and doc['stage']!='verified':
        return result  # no partial judge reports during blind review
    if doc['stage'] in ('verified','partial') or (doc['stage']=='blocked' and any(
            e['state']=='verified' for e in doc['progress'].values())):
        ready = (doc['plan']['human']=='none' and doc['stage'] in ('verified','partial')
                 and not any(s['pilot'] for s in doc['plan']['sections'].values()))
        result['delivery'] = deliver(folder,doc,workbook=not (ready or args.markdown_only))
        if doc['plan']['human']=='planned':
            result['next'] = result['delivery']['status']
        elif ready:
            result['next'] = result['delivery']['next']
        result['revision'] = doc['revision']
    return result


if __name__=='__main__':
    try:
        print(json.dumps(main(),ensure_ascii=False,indent=2))
    except (ValueError,KeyError,AttributeError,TypeError,OSError,ImportError,sqlite3.Error,subprocess.SubprocessError) as exc:
        sys.exit('停止：'+str(exc))
