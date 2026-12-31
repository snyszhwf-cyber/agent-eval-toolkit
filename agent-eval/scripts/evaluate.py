"""Offline Loona experience metrics and paired retest."""
import argparse,sys,json
from collections import Counter,defaultdict
from pathlib import Path
from cortex import RULES,LABELS,profile,load,dump,data,inspect_data,prepare,extract,require,passed,digest,index


def human(path,ledger):
    if not path:return
    if path.suffix.lower()=='.json':
        for k,item in index(load(path),lambda x:x['id']).items():
            require(k in ledger and not ledger[k]['issue'] and all(ledger[k][a]==item[a] for a in ('context','reply')),k+' 盲评原文不符')
            scores=item['scores']
            require(set(scores)==set(LABELS) and all(v is None or (type(v) is int and v in (0,1,2)) for v in scores.values()),k+' 非法人工分')
            ledger[k]['human_scores']=scores;ledger[k]['note']=item.get('note','')
        return
    from openpyxl import load_workbook
    wb=load_workbook(path,read_only=True,data_only=True)
    try:
        it=wb['逐条盲评'].iter_rows(min_row=7,max_col=14,values_only=True)
        header=next(it)
        require([str(x).split()[0] for x in header[4:11]]==LABELS,'E:K 表头不符')
        seen=set()
        for cells in it:
            _,k,context,text,*rest=cells
            if k is None and all(v is None for v in rest[:7]):continue
            require(k in ledger and k not in seen,f'未知/重复人工编号：{k}');seen.add(k)
            row=ledger[k];scores=rest[:7]
            if row['issue'] and all(v in (None,'—') for v in scores):continue
            if not any(v is not None for v in scores):continue
            require(not row['issue'] and context==row['context'] and text==row['reply'],k+' 盲评原文或上下文不符')
            require(all(s is None or (type(s) in (int,float) and s in (0,1,2)) for s in scores),k+' 非法人工分')
            row['human_scores']=dict(zip(LABELS,scores));row['note']=rest[9]
    finally:wb.close()


def classify(row,cfg):
    row['human']={};row['machine']={};row['details']={};reasons=[]
    for n,(keys,need) in RULES.items():
        hs=[row.get('human_scores',{}).get(a) for a in keys]
        h=passed(hs,need) if None not in hs else None
        votes=[v['grades'][n] for v in row['votes'] if 'pass' in v['grades'][n]]
        yes=sum(g['pass'] for g in votes);total=len(votes)
        m=yes>=cfg['pass_votes'] if total>=cfg['min_valid'] else None
        row['human'][n]=h;row['machine'][n]=m
        row['details'][n]={'pass':yes,'valid':total,'invalid':len(row['votes'])-total}
        if h is False:reasons.append(n+('：机评放过' if m else '：人评未过'))
        elif m is False:reasons.append(n+('：机评偏严' if h else '：机评未过'))
        if m is None and row['votes']:reasons.append(n+'：票数不足')
        if 0<yes<total:reasons.append(n+'：裁判分歧')
    for side in ['human','machine']:
        v=list(row[side].values());row[side]['双维']=None if None in v else all(v)
    row['review']=reasons


def counts(rows,n):
    pairs=[(r['human'][n],r['machine'][n]) for r in rows]
    paired=Counter((a,b) for a,b in pairs if a is not None and b is not None)
    return {'human_pass':sum(a is True for a,b in pairs),'human_n':sum(a is not None for a,b in pairs),
            'machine_pass':sum(b is True for a,b in pairs),'machine_n':sum(b is not None for a,b in pairs),
            'paired':sum(paired.values()),'agree':paired[True,True]+paired[False,False],
            'both_pass':paired[True,True],'both_fail':paired[False,False],'lenient':paired[False,True],'strict':paired[True,False]}


def summarize(rows,runs):
    issues=Counter();by_run=[];subs={};stability={}
    for info in runs:
        summary={'run':info['id'],'judge':info['judge']}
        for n in RULES:
            gs=[v['grades'][n] for row in rows for v in row['votes'] if v['run']==info['id']]
            issues.update(g['issue'] for g in gs if 'issue' in g)
            summary[n]={'pass':sum(g.get('pass',False) for g in gs),'valid':sum('pass' in g for g in gs),'errors':sum('issue' in g for g in gs),'evidence_warning':sum(bool(g.get('evidence_warnings')) for g in gs)}
        by_run.append(summary)
    for judge in sorted({v['judge'] for v in runs}):
        stability[judge]={}
        for n in RULES:
            votes=[[v['grades'][n]['pass'] for v in row['votes'] if v['judge']==judge and 'pass' in v['grades'][n]] for row in rows]
            stability[judge][n]={'flip':sum(len(set(x))==2 for x in votes),'repeat_valid':sum(len(x)>1 for x in votes)}
    for n,(keys,_) in RULES.items():
        for key in keys:
            h=Counter(x['human_scores'][key] for x in rows if x.get('human_scores',{}).get(key) is not None)
            m=Counter(v['grades'][n]['scores'][key] for x in rows for v in x['votes'] if 'pass' in v['grades'][n])
            subs[key]={'human_cases':[h[i] for i in range(3)],'machine_votes':[m[i] for i in range(3)]}
    return {'metrics':{n:counts(rows,n) for n in [*RULES,'双维']},'invalid_votes':dict(issues),'by_run':by_run,'stability':stability,'subscores_012':subs,
            'scenes':{s:{n:counts([x for x in rows if x['scene']==s],n) for n in [*RULES,'双维']} for s in sorted({x['scene'] for x in rows})}}


def rate(x,n):return f'{x}/{n}（{x/n:.1%}）' if n else '—'

def report(s):
    def listing(counter):return '、'.join(f'{key} {num} 条' for key,num in counter.items()) or '无'
    lines=['# 对话专项评测｜离线复核','',f"源 Run：`{s['source']['id']}`；回复模型（实录）：{listing(s['models'])}。",
           f"可评正文：{rate(s['valid'],s['total'])}。排除：{listing(s['excluded'])}。",
           f"评分轮数：{len(s['runs'])}。仅报告阶段失败、经单独批准纳入：{sum(i['status']=='FAILED' for i in s['runs'])} 轮。",
           f"判定：{s['policy']}。异常不记负票。异常明细：{listing(s['invalid_votes'])}。",'',
           '|指标|人工通过|机评通过|人机一致|均通过|均未过|人未过机过|人过机未过|','|---|---|---|---|---|---|---|---|']
    for n,v in s['metrics'].items():
        fields=[rate(v['human_pass'],v['human_n']),rate(v['machine_pass'],v['machine_n']),rate(v['agree'],v['paired'])]+[str(v[k]) if v['paired'] else '—' for k in ('both_pass','both_fail','lenient','strict')]
        lines.append('|'+n+'|'+'|'.join(fields)+'|')
    lines+=['','— 表示没有有效分母。人工只代表所提供的一份记录；分歧不等于模型错误。','', '## 场景定位（人工 / 机评双维通过）','']
    for scene,metrics in s['scenes'].items():
        v=metrics['双维'];lines.append(f"- {scene}：{rate(v['human_pass'],v['human_n'])} / {rate(v['machine_pass'],v['machine_n'])}")
    if s['runs']:
        lines+=['','## 裁判复核','',f"有效单维判分：{rate(s['valid_votes'],s['planned_votes'])}。以下按人工未通过样本计算机评识别率。",'']
        for n,v in s['metrics'].items():
            lines.append(f"- {n}：{rate(v['both_fail'],v['both_fail']+v['lenient'])}。")
    lines+=['','## 后续复核','优先抽看人未过机过、反向分歧和正常对照。未做人工仲裁、独立校准或版本验收，不自动放行。','详见 summary.json 的分项、轮次与翻转；review.json 只是候选，不是已确认缺陷。']
    return '\n'.join(lines)+'\n'


def make_form(out,rows):
    if not rows:return
    template=(Path(__file__).resolve().parents[1]/'assets'/'review.html').read_text(encoding='utf-8-sig')
    payload=json.dumps({'rows':rows},ensure_ascii=False).replace('<',r'\u003c')
    (out/'blind.html').write_text(template.replace('__PAYLOAD__',payload),encoding='utf8')


def analyze(cfg,cases,out):
    src,runs,prompts,ledger=extract(cfg,cases);human(cfg.get('human'),ledger)
    valid={k:r for k,r in ledger.items() if not r['issue']}
    for r in valid.values():classify(r,cfg)
    rows=list(valid.values());stats=summarize(rows,runs)
    policy={'min_valid':cfg['min_valid'],'pass_votes':cfg['pass_votes'],'rules':RULES} if runs else None
    s={'source':src,'total':len(ledger),'valid':len(rows),'models':dict(Counter(r['model'] for r in ledger.values())),
       'excluded':dict(Counter(r['issue'] for r in ledger.values() if r['issue'])),'runs':runs,'prompt_hashes':prompts,
       'policy':f"至少 {cfg['min_valid']} 张有效票且至少 {cfg['pass_votes']} 张通过" if runs else '未提供机评',
       'signature':digest([policy,prompts,sorted(digest(r['judge_settings']) for r in runs)]) if runs else None,**stats}
    s['planned_votes']=len(rows)*len(runs)*len(RULES)
    s['valid_votes']=s['planned_votes']-sum(s['invalid_votes'].values())
    review=[{k:r[k] for k in ('id','scene','review','context','reply','human','machine','details')} for r in rows if r['review']]
    out.mkdir(parents=True,exist_ok=False)
    for name,obj in [('summary',s),('records',ledger),('review',review),('blind',[{k:r[k] for k in ('id','context','reply')} for r in rows])]:dump(out/(name+'.json'),obj)
    make_form(out,[{'id':r['id'],'context':r['context'],'reply':r['reply'],'scores':dict.fromkeys(LABELS),'note':''} for r in rows])
    (out/'report.md').write_text(report(s),encoding='utf8')
    print(json.dumps({'total':s['total'],'valid':s['valid'],'metrics':s['metrics']},ensure_ascii=False))


def compare(old,new,out):
    a,b=(load(p/'summary.json') for p in (old,new));aa,bb=(load(p/'records.json') for p in (old,new))
    require(a['signature'] and a['signature']==b['signature'],'无机评或裁判、轮数、提示词、阈值不一致；先同口径回放')
    groups=defaultdict(list);paired=[]
    for k in sorted(set(aa)|set(bb)):
        x,y=aa.get(k),bb.get(k)
        if not x or not y:groups['新增' if y else '移除'].append(k)
        elif x['input_hash']!=y['input_hash']:groups['输入变化'].append(k)
        elif x['issue'] or y['issue']:groups['缺正文'].append(k)
        elif x['contract_hash']!=y['contract_hash']:groups['断言变化'].append(k)
        else:paired.append(k)
    result={'source_runs':[a['source']['id'],b['source']['id']],'excluded':groups,'paired':len(paired),'reply_changed':sum(aa[k]['reply_hash']!=bb[k]['reply_hash'] for k in paired),'metrics':{},'note':'仅比较同口径机评，不说明因果；核查实际配置、缓存和人评。'}
    for n in [*RULES,'双维']:
        sets={key:[] for key in ['改善','退化','均过','均未过','票数不足']}
        for k in paired:
            x,y=aa[k]['machine'][n],bb[k]['machine'][n]
            group='票数不足' if None in (x,y) else ('均过' if x and y else '均未过' if not x and not y else '改善' if y else '退化')
            sets[group].append(k)
        total=len(paired)-len(sets['票数不足']);result['metrics'][n]={'counts':{k:len(v) for k,v in sets.items()},'delta_pp':round(100*(len(sets['改善'])-len(sets['退化']))/total,2) if total else None,'ids':sets}
    dump(out,result);print('配对条数',len(paired))


def main():
    p=argparse.ArgumentParser(description=__doc__);subs=p.add_subparsers(dest='action',required=True)
    for cmd in ['check','prepare','analyze','compare']:
        sub=subs.add_parser(cmd)
        for k in (['old','new'] if cmd=='compare' else ['profile']):sub.add_argument(k,type=Path)
        if cmd!='check':sub.add_argument('out',type=Path)
    args=p.parse_args()
    if args.action=='compare':return compare(args.old,args.new,args.out)
    cfg=profile(args.profile)
    cases=data(cfg.get('input_template',cfg['dataset']) if args.action=='prepare' else cfg['dataset'])
    if args.action=='check':print(json.dumps(inspect_data(cases),ensure_ascii=False,indent=2))
    if args.action=='prepare':dump(args.out,prepare(cfg,cases))
    if args.action=='analyze':analyze(cfg,cases,args.out)

if __name__=='__main__':
    try:main()
    except (ValueError,KeyError,OSError,ImportError) as e:sys.exit('停止：'+str(e))

