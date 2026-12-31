"""Offline case pool: audit, quota sampling, versioned assembly and release receipt."""
from pathlib import Path
from collections import Counter
import argparse, hashlib, json, sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.files import digest, dump, index, load, require


def jsonl(path):
    with path.open(encoding='utf-8-sig') as f:
        return [json.loads(s) for s in f if s.strip()]


def read_library(root):
    stamps=load(root/'文件指纹.json')
    require(set(stamps)=={p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_file() and p!=root/'文件指纹.json'},'资产文件有增减；请另存派生文件')
    for rel,expected in stamps.items():
        p=(root/rel).resolve()
        require(p.is_relative_to(root.resolve()) and hashlib.sha256(p.read_bytes()).hexdigest()==expected,'指纹不符：'+rel)
    pool=index(jsonl(root/'02_通用池/cases.jsonl'),lambda x:x['id'])
    probes=index(jsonl(root/'02_通用池/考点.jsonl'),lambda x:x['id'])
    require(pool.keys()==probes.keys(),'用例与考点未一一对应')
    stats=load(root/'统计.json')
    hold=load(root/'05_预留/预留清单.json');reserved={x['input_hash'] for x in hold}
    require(len(pool)==stats['count'] and len(reserved)==stats['reserved'] and not set(pool).intersection(x['id'] for x in hold),'统计或预留不符')
    sources={'MAIN','CHAT','EXP','CTRL'}
    for source in load(root/'01_来源与候选/来源清单.json'):
        if source['code'] in ('CMT','MT101') and source['policy']=='中文改编候选' and source.get('revision'):
            sources.add(source['code'])
        if source['code'].startswith('ADD-') and source['policy']=='人工确认可入池' and source.get('approval',{}).get('reviewer'):
            sources.add(source['code'])
    require(len({x['input_hash'] for x in pool.values()})==len(pool),'对话重复')
    for k,x in pool.items():
        require(x['input_hash']==digest(x['conversation']) and x['input_hash'] not in reserved,k+' 预留或输入错误')
        require(x['status'] not in ('隔离','停用') and x['source'] in sources,k+' 非默认来源')
        if x['source'] in ('CMT','MT101'):
            require(x.get('origin')=='公开题型 · AI 中文改编' and x.get('source_hash') and x.get('locator')
                    and probes[k].get('extra') and x.get('turns',0)>1,k+' 公开改编来源、轮次或观察点不完整')
        cv=x['conversation']
        require(len(cv)==2*x['turns']-1 and all(m['role']==('assistant' if i%2 else 'user') and m['text'].strip() for i,m in enumerate(cv)), k+' 对话格式错误')
    views={}
    for name in ['empathy','natural','dual','control']:
        view=load(root/f'03_专项/{name}.json');ids=view['ids']
        require(view['version']==stats['version'],'专项版本错误')
        require(len(ids)==len(set(ids))==view['count'] and set(ids)<=pool.keys(),name+' 清单不完整')
        require(digest([[k,pool[k]['input_hash'],probes[k]] for k in ids])==view['selection_hash'],name+' 版本不符')
        views[name]=view
    return pool,probes,views


def choose(pool,args,probes=None):
    rows=[x for x in pool.values() if args.ability in x['abilities'] and (not args.source or x['source'] in args.source)
          and (not args.tag or args.tag in [x['scene'],*x['tags']])]
    # Matching a topic alone does not establish eligibility for a particular rubric.
    if getattr(args,'metric','input')!='input' and probes is not None:
        keys={'empathy':['empathy'],'natural':['natural','primary'],'dual':['empathy','natural','primary'],'control':['control']}[args.metric]
        rows=[x for x in rows if all(probes[x['id']].get(k) for k in keys)]
    rows.sort(key=lambda x:digest([args.seed,x['id']]))
    require(0<=args.multi<=args.count and args.count>0 and 0<=args.min_observed<=args.count,'配额超出题量')
    if args.min_observed:
        raise ValueError(f'默认池可用线上观测题为 0，缺 {args.min_observed} 条。不得使用任务重建、合成或留出题顶替。')
    # Reserve multi-turn slots first. One story per draw, unless variants are explicitly requested.
    picks=[];families=set();used=Counter()
    def draw(multi_only):
        allowed=[x for x in rows if (not multi_only or x['turns']>1) and (args.variants or x['story'] not in families)]
        if not allowed:return False
        x=min(allowed,key=lambda a:used[a['scene']]);rows.remove(x);used[x['scene']]+=1;families.add(x['story']);picks.append(x['id']);return True
    while len(picks)<args.multi and draw(True):pass
    require(len(picks)>=args.multi,f'多轮缺 {args.multi-len(picks)} 条；未输出不合格卷。')
    while len(picks)<args.count and draw(False):pass
    require(len(picks)==args.count,f'符合条件 {len(picks)} 条，缺 {args.count-len(picks)} 条；先补考点或放宽条件。')
    return picks


def assemble(root,ids,metric,pool,probes,views,selection):
    require(metric in ('input','control','dual','empathy','natural'),'不支持的协议')
    require(ids and len(set(ids))==len(ids) and set(ids)<=pool.keys(),'存在重复、未入池或隔离编号')
    rows=[pool[k] for k in ids];tasks=[];cases=[];cards=[];draft=[]
    template=load(root/'03_专项/断言模板.json');emp='共情达标';nat='自然口语化达标'
    for x in rows:
        k=x['id'];p=probes[k];cv=x['conversation'];user=cv[-1]['text'];body={'conversation':cv,'lang':'zh-Hans','timezone':'Asia/Shanghai'}
        tasks.append({'case_id':k,'request_body':body});card={'id':k,'scene':x['scene'],'story':x['story']}
        checks=[]
        if metric in ('empathy','dual'):
            require('empathy' in p,k+' 未有共情分项锚点，不套用其他题；请先补齐。')
            card['empathy']=p['empathy'];card['anchor_state']=p['empathy_status']
            if p['empathy_status']=='待确认':draft.append(k)
            checks.append(dict(template[emp],value=json.dumps({'对话':cv,'本题参考锚点':p['empathy']},ensure_ascii=False,separators=(',',':'))))
        if metric in ('natural','dual'):
            require(p.get('primary') and p.get('natural'),k+' 缺口语化考点')
            card.update(primary=p['primary'],observation=p['natural'])
            checks.append(dict(template[nat],value=json.dumps(cv,ensure_ascii=False,separators=(',',':'))))
        if metric=='control':card['control']=p['control']
        if metric=='input':
            card['candidate_tags']=x['abilities']
            if p.get('extra'):card['observations']=p['extra']
        cards.append(card)
        if checks:
            cases.append({'contractVersion':'cortex.case-definition.v1','description':x['scene']+'｜'+user[:55],'threshold':1,
              'vars':{'task':user,'request_body':body},'metadata':{'case_id':k,'scenario_tag':x['scene'],'req_id':'LOONA-ZH-'+metric.upper()+'-POOL','task_id':'CHAT','business_module':'Loona 对话体验','capabilities':['故事族：'+x['story'],str(x['turns'])+'轮']},'assert':checks})
    receipt={'library':views['empathy']['version'],'library_hash':digest(load(root/'文件指纹.json')),'selection':selection,'metric':metric,'status':'待审，不自动执行',
             'ids':ids,'count':len(ids),'families':len(set(x['story'] for x in rows)),'multi':sum(x['turns']>1 for x in rows),'source_counts':dict(Counter(x['source'] for x in rows)),
             'scenes':dict(Counter(x['scene'] for x in rows)),'new_empathy_anchors':draft,'input_hash':digest(tasks),'cases_hash':digest(cases) if cases else None,'cards_hash':digest(cards)}
    return receipt,tasks,cards,cases


def pack(root,out,ids,metric,pool,probes,views,selection):
    require(not out.exists(),'请用新目录，避免覆盖')
    receipt,tasks,cards,cases=assemble(root,ids,metric,pool,probes,views,selection)
    credits=[]
    for source in load(root/'01_来源与候选/来源清单.json'):
        if source['code'] in ('CMT','MT101') and source['code'] in receipt['source_counts']:
            credits.append({'source':source,'mapping':{k:pool[k]['locator'] for k in ids if pool[k]['source']==source['code']}})
    out.mkdir(parents=True,exist_ok=False)
    if credits:dump(out/'改编来源.json',credits)
    dump(out/'组卷记录.json',receipt);dump(out/'输入.json',tasks);dump(out/'判分侧考点.json',cards)
    if cases:dump(out/'CortexEval-待试测.json',cases)
    print(f"{metric}：{len(ids)} 条 / {receipt['multi']} 多轮 / {receipt['families']} 组。{out}")


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('root',type=Path);cmds=ap.add_subparsers(dest='cmd',required=True)
    cmds.add_parser('audit');p=cmds.add_parser('pack');p.add_argument('view',choices=['natural','empathy','dual','control']);p.add_argument('out',type=Path)
    p=cmds.add_parser('select');p.add_argument('list',type=Path);p.add_argument('out',type=Path)
    p=cmds.add_parser('sample');p.add_argument('ability');p.add_argument('count',type=int);p.add_argument('out',type=Path)
    p.add_argument('--source',action='append');p.add_argument('--tag');p.add_argument('--multi',type=int,default=0);p.add_argument('--min-observed',type=int,default=0);p.add_argument('--seed',default='20261216');p.add_argument('--variants',action='store_true')
    for sub in ('sample','select'):cmds.choices[sub].add_argument('--metric',default='input',choices=['input','natural','empathy','dual','control'])
    p=cmds.add_parser('archive');p.add_argument('pack',type=Path);p.add_argument('decision',type=Path);p.add_argument('out',type=Path)
    a=ap.parse_args();pool,probes,views=read_library(a.root)
    if a.cmd=='audit':print(json.dumps(load(a.root/'统计.json'),ensure_ascii=False));return
    if a.cmd=='archive':
        v=load(a.pack/'组卷记录.json');decision=load(a.decision)
        expected,*_=assemble(a.root,v['ids'],v['metric'],pool,probes,views,v['selection'])
        require(v==expected,'组卷记录与当前资产不符')
        if 'view' in v['selection']:
            require(v['metric']==v['selection']['view'] and v['ids']==views[v['metric']]['ids'],'专项题单不符')
        require(decision.get('decision')=='批准复用' and all(str(decision.get(k) or '').strip() for k in ('reviewer','date','run_id','evidence','review_notes')),'缺少人审与运行证据，不可归档')
        require(decision.get('input_hash')==v['input_hash']==digest(load(a.pack/'输入.json')),'未绑定同一批输入')
        require(digest(load(a.pack/'判分侧考点.json'))==v['cards_hash'],'判分锚点被改动')
        if v['cases_hash']:require(digest(load(a.pack/'CortexEval-待试测.json'))==v['cases_hash'],'执行包被改动')
        require(v['ids']==[r['case_id'] for r in load(a.pack/'输入.json')],'题单和输入不符')
        dump(a.out,{'receipt':v,'confirmation':decision,'ids':v['ids'],'library':v['library'],'library_hash':v['library_hash'],'input_hash':v['input_hash'],'metric':v['metric']});return
    if a.cmd=='pack':ids=views[a.view]['ids'];metric=a.view;selection={'view':a.view}
    if a.cmd=='select':
        sel=load(a.list);require(sel['library']==views['natural']['version'],'题单版本不匹配');ids=sel['ids'];metric=a.metric;selection={'list':a.list.name}
        if 'library_hash' in sel:require(sel['library_hash']==digest(load(a.root/'文件指纹.json')),'不同的资产快照')
        if sel.get('metric'):require(metric==sel['metric'],'复用归档请明确指定原评分协议 --metric '+sel['metric'])
        if 'input_hash' in sel:require(sel['input_hash']==digest([{'case_id':k,'request_body':{'conversation':pool[k]['conversation'],'lang':'zh-Hans','timezone':'Asia/Shanghai'}} for k in ids]),'输入已变更')
    if a.cmd=='sample':ids=choose(pool,a,probes);metric=a.metric;selection={k:v for k,v in vars(a).items() if k not in ('root','out','cmd')}
    pack(a.root,a.out,ids,metric,pool,probes,views,selection)

if __name__=='__main__':
    try:main()
    except (OSError,ValueError,KeyError,TypeError) as e:sys.exit('停止：'+str(e))
