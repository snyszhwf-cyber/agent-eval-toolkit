"""Local synthetic acceptance runner. No HTTP client, service configuration or live task writes."""
import argparse
import csv
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from tempfile import mkdtemp
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent
SKILL = ROOT/'agent-eval'
sys.path[:0] = [str(SKILL), str(SKILL/'phase4'), str(SKILL/'scripts')]
from core.files import digest, dump, load, require, file_hash
from scripts import pool
from phase5 import analyze, delivery, finish
from phase4.auto_repair import eligible

TOPICS = load(ROOT/'examples/topics.json')
HEADER = ['编号','用户','模拟回复','判据','人评 0/1/2']


def library(root):
    cases, probes = [], []
    for n,(topic,spec) in enumerate(TOPICS.items()):
        for i,prompt in enumerate(spec['prompts']):
            for j,item in enumerate(spec['items']):
                key = f'SIM-{n}-{i}-{j}'
                cv = [dict(role='user',text=prompt.format(x=item))]
                cases.append(dict(id=key,scene=f'{topic}-{i}',story=key,abilities=[topic],
                    conversation=cv,turns=1,input_hash=digest(cv),source='CHAT',policy='仅合成演示',locator=key,origin='合成演示',status='合成演示',tags=[]))
                probes.append(dict(id=key,extra={topic:spec['rule']}))
    files = {'统计.json':dict(version='offline-1',count=len(cases),families=len(cases),reserved=0),
             '01_来源与候选/来源清单.json':[dict(code='CHAT',name='本地合成',note='仅演示',policy='仅合成演示')],
             '05_预留/预留清单.json':[], '03_专项/断言模板.json':{},
             '02_通用池/cases.jsonl':cases,'02_通用池/考点.jsonl':probes}
    for name in ['empathy','natural','dual','control']:
        files[f'03_专项/{name}.json']=dict(name=name,version='offline-1',count=0,ids=[],selection_hash=digest([]))
    for rel,data in files.items():
        p=root/rel
        p.parent.mkdir(parents=True,exist_ok=True)
        if p.suffix=='.jsonl':
            p.write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in data),encoding='utf8')
        else:
            dump(p,data)
    dump(root/'文件指纹.json',{k:file_hash(root/k) for k in files})
    return pool.read_library(root)


def simulate(out,topic,count,seed,repair=False):
    root=out/'合成题库'
    cases,probes,views=library(root)
    opts=SimpleNamespace(ability=topic,count=count,source=None,tag=None,seed=seed,
                         metric='input',multi=0,min_observed=0,variants=False)
    ids=pool.choose(cases,opts,probes)
    receipt,tasks,cards,_=pool.assemble(root,ids,'input',cases,probes,views,vars(opts))
    dump(out/'试卷.json',dict(receipt=receipt,tasks=tasks,cards=cards))
    spec=TOPICS[topic]
    rows=[]
    events=[]
    for i,t in enumerate(tasks):
        k=t['case_id']
        cv=t['request_body']['conversation']
        reply=spec['answers'][int(digest(cv)[:8],16)%3]
        events.append([k,'模拟取答','首批' if i<5 else '后续'])
        if repair and i==0:
            events.append([k,'模拟裁判超时'])
            doc=dict(stage='partial',counts=dict(issues=1),execution=dict(retries={}),
                     plan=dict(items=count,scope=dict(max_calls=count*2+1)))
            gap=dict(action='judge_only',reply=reply)
            require(eligible(doc,dict(todo=[gap],pending=[],review=[]))==[gap],'超出恢复预算')
        score=sum(a in reply for a in spec['anchors'])
        events.append([k,'模拟评分',score])
        rows.append(dict(group=topic,id=k,reply=reply,reason=f'命中 {score}/2 个演示关键词',
            scale={'观察点':'、'.join(spec['anchors']),'子维度':topic,'2分':spec['rule']},
            conversation=cv,judge=score,human=None,reply_issue='',judge_issue='',human_issue='',
            warning='',feedback='',run='demo',tag='demo',machine_only=True))
    archive=dict(version=1,rows=rows,events=events,topic=topic)
    dump(out/'snapshot.json',dict(payload=archive,checksum=digest(archive)))
    return archive


def replay(path):
    snap=load(path)
    data=snap['payload']
    require(digest(data)==snap['checksum'] and data['version']==1,'快照不完整或已修改')
    require(data['topic'] in TOPICS and len({r['id'] for r in data['rows']})==len(data['rows'])>0,
            '专项或编号无效')
    spec=TOPICS[data['topic']]
    for row in data['rows']:
        require(row['group']==data['topic'] and row['id'].startswith('SIM-')
                and row['reply'] in spec['answers'] and row['scale']['2分']==spec['rule']
                and row['judge']==sum(a in row['reply'] for a in spec['anchors'])
                and row['human'] is None and row['conversation'][-1]['text'] in {
                    prompt.format(x=x) for prompt in spec['prompts'] for x in spec['items']},
                '只允许回放本工具生成的合成快照')
    return data


def blind(rows):
    return [[r['id'],r['conversation'][-1]['text'],r['reply'],r['scale']['2分'],''] for r in rows]


def table(path,header,records):
    with path.open('x',encoding='utf-8-sig',newline='') as f:
        writer=csv.writer(f)
        writer.writerow(header)
        writer.writerows(records)


def collect(rows,path):
    with path.open(encoding='utf-8-sig',newline='') as f:
        reader=csv.reader(f)
        require(next(reader,None)==HEADER,'盲评表头不符')
        values=list(reader)
    expected={r[0]:r[:4] for r in blind(rows)}
    scores={}
    for line in values:
        require(len(line)==5 and line[:4]==expected.get(line[0]) and line[0] not in scores
                and line[4] in ('0','1','2'),'请检查盲评表编号、原文、重复行或缺分')
        scores[line[0]]=int(line[4])
    require(scores.keys()==expected.keys(),'盲评表缺题')
    return [dict(r,human=scores[r['id']],machine_only=False) for r in rows]


def report(out,archive,form=None):
    topic=archive['topic']
    rows=archive['rows'] if form is None else collect(archive['rows'],form)
    mode='H2' if form else 'H1'
    run=dict(title=topic,version='offline-1',run='demo',started='',models=['合成对话'],judge='关键词规则',review='轻量')
    data=dict(mode='formal' if form else 'machine',runs={topic:run},rows=rows,task='demo',
              stage='verified',pending=0,sample=False,samples=len(rows),plan_hash=digest(rows))
    if form:
        data['review']='joint'
    notes=finish.packet(data)['notes_template']
    spec=TOPICS[topic]
    notes.update(decision='合成演示，不能用于判断真实模型表现',actions=['用授权数据重新测试'],
        findings={topic:f"共 {len(rows)} 题，按两个关键词计分。"},review_summary='规则演示',
        calibration='逐题核对人工与规则分差异',calibration_actions=['用语义判据复核分歧'])
    by_id={r['id']:r for r in rows}
    for item in notes['cases']:
        row=by_id[item['id']]
        item.update(title=row['reason'],target='待复核' if finish.needs_review(row) else '正常对照',
                    why=row['reason'],fix=spec['rule'])
        if 'audit' in item:
            item.update(audit=spec['rule'],ideal='参考改写：'+spec['answers'][2],retest='换一种表达重测')
        if 'cause' in item:
            item.update(cause='待复核')
    finish.validate(data,notes)
    project='合成演示 · '+mode+(' · 模拟人评' if form and form.name=='simulated-human.csv' else '')
    view=analyze.workbook_inputs(data,notes,project)
    (out/(mode+'.md')).write_text(analyze.render(data,notes,project),encoding='utf8')
    (out/(mode+'.html')).write_text(delivery.dashboard(view,notes,delivery.overview_text(data)),encoding='utf8')
    doc=ET.Element('doc')
    if view.get('h2'):
        from phase5 import h2
        delivery.block(doc,'title',project)
        h2.feishu(doc,view['h2'])
    else:
        delivery.standard_content(doc,view,notes,delivery.overview_text(data),out,Path('H1.xml'))
    ET.ElementTree(doc).write(out/(mode+'.xml'),encoding='utf-8')
    records=[line[:4]+[r['judge'],r['human'],r['reason']] for line,r in zip(blind(rows),rows)]
    header=HEADER[:4]+['规则分','模拟人评分' if '模拟人评' in project else '人评分','依据']
    table(out/(mode+'.csv'),header,records)
    try:
        from openpyxl import Workbook
    except ImportError:
        return
    book=Workbook()
    sheet=book.active
    sheet.title='合成演示'
    sheet.append(header)
    for line in records:
        sheet.append(line)
    sheet.freeze_panes='B2'
    sheet.auto_filter.ref=sheet.dimensions
    for col,width in zip('ABCDEFG',[18,46,42,56,10,10,32]):
        sheet.column_dimensions[col].width=width
    book.save(out/(mode+'.xlsx'))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--topic',choices=list(TOPICS),default='共情')
    parser.add_argument('--count',type=int,choices=range(1,61),metavar='1..60',default=10)
    parser.add_argument('--seed',default='demo')
    parser.add_argument('--replay',type=Path)
    parser.add_argument('--form',type=Path)
    parser.add_argument('--repair',action='store_true')
    parser.add_argument('--sample-joint',action='store_true',help='自动生成模拟人评分，仅演示')
    parser.add_argument('--blind',action='store_true')
    args=parser.parse_args()
    if args.sample_joint and (args.blind or args.form or args.repair):
        parser.error('模拟人评分不能与盲评、回收或 H1 补评混用')
    if args.form and not args.replay or args.repair and (args.replay or args.blind) or args.blind and args.form:
        parser.error('回收需同时指定 --replay 和 --form，补评只用于新 H1 演示')
    out=Path(mkdtemp(prefix='demo-',dir=ROOT))
    if args.replay:
        archive=replay(args.replay)
    else:
        archive=simulate(out,args.topic,args.count,args.seed,args.repair)
    if args.blind:
        form=out/'blind.csv'
        table(form,HEADER,blind(archive['rows']))
        print('仅将 blind.csv 交给盲评人，填写最后一列并以 UTF-8 CSV 保存。回收命令')
        print(f'python -X utf8 toolkit.py --replay "{args.replay or out/"snapshot.json"}" --form "{form}"')
    else:
        report(out,archive,args.form)
        if args.sample_joint:
            form=out/'simulated-human.csv'
            lines=blind(archive['rows'])
            for i,line in enumerate(lines):
                line[-1]=str(i%3)
            table(form,HEADER,lines)
            report(out,archive,form)
    print('合成演示，未调用真实模型。输出目录',out)


if __name__=='__main__':
    main()
