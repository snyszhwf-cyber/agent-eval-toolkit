"""Freeze an original Chinese Markdown design, without pool sampling, API calls or approval."""
import argparse
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

import prepare as p
from core.files import digest, index, load, require
from core import tasks


def tables(md):
    """Only accept the two published table layouts. Never parse examples as questions."""
    found = {}
    lines = md.splitlines()
    def cells(line):
        return [v.strip().replace(r'\|','|') for v in re.split(r'(?<!\\)\|',line.strip().strip('|'))]
    for i,line in enumerate(lines):
        head = cells(line)
        if head[0] not in ('题号','编号') or len(head)<2:
            continue
        if head[1].startswith(('对话','固定对话','完整对话')):
            width = 2
        elif head[1].startswith('关键线索'):
            width = 5
            require(all(re.match(str(n)+r'\s*分',s) for n,s in zip((2,1,0),head[2:])), '分档顺序须为 2/1/0')
        else:
            continue
        require(len(head)==width and width not in found, '题面或判据列数不符，或同一张表出现多次')
        sep = cells(lines[i+1]) if i+1<len(lines) else []
        require(len(sep)==width and all(re.fullmatch(':?-+:?',s) for s in sep),'缺 Markdown 表格分隔行')
        rows = []
        for n,body in enumerate(lines[i+2:],i+3):
            if not body.strip() or body.startswith('#'):
                break
            row = cells(body)
            require(len(row)==width and all(row) and re.fullmatch(r'[\w-]+',row[0]) and '\t' not in body,
                    f'第 {n} 行字段、题号或分隔符异常')
            rows.append(row)
        found[width] = index(rows,lambda r:r[0])
    require(found.get(2) and found.get(5) and found[2].keys()==found[5].keys(),
            '需要对话、关键线索与 2/1/0 判据两张表，题号必须一一对应')
    return found[2],found[5]


def dialogue(value, key):
    turns = []
    for part in re.split(r'\s*→\s*(?=(?:U|A|用户|助手|Loona)[：:])|<br\s*/?>',value):
        m = re.fullmatch(r'(U|用户|A|助手|Loona)[：:](.+)',part.strip())
        require(m and (m[1] in ('U','用户'))==(len(turns)%2==0),key+' 角色或顺序错误')
        turns.append(m[2])
    return p.assemble.dialogue(turns,key)


def pairs(md, explicit, bodies, grades, selected):
    links = []
    # Existing drafts use "（I01/06）" or "（01/11）" in their contrast notes.
    for line in md.splitlines():
        if '对照' in line and '|' not in line:
            for a,b in re.findall(r'（([\w-]+)/([\w-]+)）',line):
                if a in bodies and b.isdigit() and b not in bodies:
                    b = re.sub(r'\d+$','',a)+b
                if a in bodies or b in bodies or re.search(r'[a-zA-Z]',a+b):
                    links.append((a,b))
    for spec in explicit:
        require(spec.count(':')==1,'对照题用 左题号:右题号')
        links.append(tuple(spec.split(':')))
    result, used = [], set()
    for a,b in dict.fromkeys(links):
        require(a in bodies and b in bodies and a!=b, f'对照题号无效：{a}/{b}')
        require((a in selected)==(b in selected), f'不能拆对：须同时选择或排除 {a}/{b}')
        if a not in selected:
            continue
        require(not used.intersection((a,b)), '同题不能重复配对：'+a+'/'+b)
        x,y = bodies[a],bodies[b]
        diff = [i for i,(u,v) in enumerate(zip(x,y)) if u!=v]
        require(len(x)==len(y) and len(diff)==1 and diff[0]%2==0 and grades[a][2]!=grades[b][2],
                f'{a}/{b} 需要仅一轮用户输入变化、两端满分预期不同')
        result.append(dict(left=a,right=b,user_turn=diff[0]//2+1,change=grades[a][1]+' → '+grades[b][1]))
        used.update((a,b))
    return result


def compile_design(md, args):
    questions, grades = tables(md)
    selected = set(args.ids or questions)
    require(selected <= questions.keys() and (not args.ids or len(selected)==len(args.ids)), '抽题编号重复或不存在')
    bodies = {k:dialogue(r[1],k) for k,r in questions.items()}
    links = pairs(md,args.pair,bodies,grades,selected)
    stories = {k:'对照:'+r['left']+'/'+r['right'] for r in links for k in (r['left'],r['right'])}
    evidence = {k:2*(r['user_turn']-1) for r in links for k in (r['left'],r['right'])}
    goal = next((s.strip() for s in md.splitlines() if s.strip() and not s.startswith('#')),'')
    rule = re.search(r'^(?:\*\*(?:专项规则|本轮假设)\*\*[ \u3000]*|先查输入[^\n]*\n)([^\n]+)',md,re.M)
    require(goal and '|' not in goal and rule and rule[1].strip(),
            '请在标题下说明评测目标，并填写 **专项规则** 或 **本轮假设**')
    pool,_,_ = p.read_library(p.LIBRARY)
    reserved = load(p.LIBRARY/'05_预留/预留清单.json')
    blocked = {r['input_hash'] for r in reserved}
    blocked_ids = pool.keys() | {r['id'] for r in reserved}
    occupied = {p.assemble.normalized(c['conversation']) for c in pool.values()}
    groups, cases, bounds = {}, [], []
    for k,cv in bodies.items():
        if k not in selected:
            continue
        sig = p.assemble.normalized(cv)
        require(k not in blocked_ids and
                sig not in occupied and digest(cv) not in blocked, k+' 与库题、预留题或卷内对话重复，不得冒充原创')
        occupied.add(sig)
        _,cue,high,mid,low = grades[k]
        # The original cue summarizes intent; it is not necessarily a verbatim user quote.
        g = groups.setdefault(cue,dict(tag=cue,dimension=args.ability,focus=cue,count=0,multi=0))
        g['count'] += 1
        g['multi'] += int(len(cv)>1)
        cases.append(dict(case_id=k,story=stories.get(k,k),scene=args.ability,turns=(len(cv)+1)//2,
                          provenance=dict(source='DRAFT',origin='AI 原创设计稿',locator=k),
                          request_body=dict(conversation=cv,lang='zh-Hans',timezone='Asia/Shanghai'),
                          review=dict(dimension=args.ability,tag=cue,focus=cue,expected=high,
                                      cue=cv[evidence.get(k,-1)]['text'],miss=low)))
        bounds.append('\t'.join((k,mid,low)))
    title = args.project+' '+args.ability
    layers = dict(product='中文对话，按固定历史只评最后一次回复。',ability=rule[1],exclude='历史助手表现和真实设备操作。')
    card = f'# {args.ability}\n\n{goal}\n\n{rule[1]}\n'
    plan = dict(title=title,scope=goal,total=len(cases),groups=list(groups.values()))
    pack = dict(schema='agent-eval.review.v1',status='原稿直交，待独立审核，未执行',plan=plan,layers=layers,
                count=len(cases),cases=cases,cases_hash=digest(cases),pairs=links,
                card=dict(name=args.ability,hash=digest(card)),library_hash=digest(load(p.LIBRARY/'文件指纹.json')),
                sources=[dict(code='DRAFT',name='AI 原创设计稿')])
    return pack,card,p.text([pack['cases_hash'],*bounds])


def build(args,doc,stage,folder):
    original = stage/'work'/'原设计稿.md'
    original.write_bytes(args.source.read_bytes())
    pack,card,anchors = compile_design(original.read_text(encoding='utf-8-sig'),args)
    name,n = args.ability,pack['count']
    record = tasks.unique_json(args.sourcing) if args.sourcing else None
    search = p.sourcing.recall(p.LIBRARY,name,record['terms'] if record else [])
    pack['sourcing'] = p.sourcing.audit(search,pack['cases'],record,original=True)
    d = dict(project=args.project,ability=name,total=n,author=args.author,context='draft',
             mode='quick',human=args.human,smoke=5 if n>5 else None)
    if args.scope:
        d['scope'] = tasks.unique_json(args.scope)
    origin = p.previous(args,d)
    old = origin[2]
    if old:
        require('pairs' in old and [c['case_id'] for c in old['cases']]==[c['case_id'] for c in pack['cases']],
                '设计稿修订须保留原题号及顺序')
        require([(r['left'],r['right']) for r in old['pairs']]==[(r['left'],r['right']) for r in pack['pairs']],
                '禁止在修订中拆改对照关系')
    with TemporaryDirectory(dir=stage) as td:
        tmp = Path(td)
        p.write(tmp/'card.md',card)
        p.write(tmp/'context.md',f"# {args.project}｜待核实\n\n{pack['layers']['product']}\n\n{pack['plan']['scope']}\n")
        p.finish(args,doc,stage,folder,d,pack,anchors,tmp,origin)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('id')
    cli.add_argument('source',type=Path)
    cli.add_argument('--root',type=Path,default=p.task.ROOT)
    cli.add_argument('--project',default='Loona')
    cli.add_argument('--ability',required=True)
    cli.add_argument('--author',required=True)
    cli.add_argument('--ids',nargs='+')
    cli.add_argument('--pair',action='append',default=[])
    cli.add_argument('--scope',type=Path)
    cli.add_argument('--human',choices=('none','planned'),default='none',help='仅机评 / 机评后人工盲评')
    cli.add_argument('--sourcing',type=Path)
    cli.add_argument('--previous')
    cli.add_argument('--edit',nargs='+',default=[])
    args = cli.parse_args()
    require(not args.root.resolve().is_relative_to(p.LIBRARY.resolve().parent.parent),'不能写入资产库')
    doc = tasks.create(args.root,args.id,lambda *a:build(args,*a))
    print(json.dumps(p.task.summary(doc),ensure_ascii=False))


if __name__=='__main__':
    try:
        main()
    except (ValueError,TypeError,KeyError,OSError,subprocess.SubprocessError) as exc:
        raise SystemExit('停止：'+str(exc))
