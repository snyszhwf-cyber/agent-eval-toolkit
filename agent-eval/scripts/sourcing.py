"""Local recall, cross-check and evidence gate. Never fetch or generate test cases."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import sys
import unicodedata

from pool import read_library, assemble as pool_pack
from core.files import digest, dump, load, require
from core.specialties import ability_key, catalog

LIBRARY = Path(__file__).resolve().parents[2]/'评测资产库/版本/v1.1'
# Seeds are for recall, not labels or judgements. Codex adds scenario-specific cues.
CONCEPTS = (
    '幽默 笑点 玩笑 反话 反讽 自嘲 调侃 接梗 双关 谐音 夸张 反差 打趣 冷笑话 段子 搞笑 好笑',
    '共情 同理心 倾诉 委屈 失落 受惊 担心 喜悦 情绪 安慰 难受',
    '意图澄清 追问 歧义 缺失信息 指代 不明确 二选一 澄清',
    '多轮上下文理解 上下文理解 前文 纠正 更正 回指 省略 承接 指代 信息更新',
    '自然口语化 口语化 聊天 口语 自然接话 闲聊',
    '交流意愿 接话 暂缓 告别 不聊了 回头聊 晚安 结束话题 不想聊',
    '证据推理 推断 事实与推测 依据 矛盾 原因辨析 线索 条件推导 不能确定',
    '决策支持 取舍 权衡 优先级 备选方案 怎么选',
    '沟通代拟 代写 帮我写 表达方式 委婉 帮我回',
)


def specialty_priority(name):
    return {'已确认':0,'已验证':1,'部分候选':2.5}.get(name.partition('/')[0],2)


def norm(s):
    return unicodedata.normalize('NFKC',s).casefold().strip()


def expand(ability, terms):
    require(isinstance(ability,str) and ability.strip() and isinstance(terms,list)
            and all(isinstance(t,str) and t.strip() for t in terms),'需要能力名和有效检索词')
    seeds = {norm(t) for t in [ability,*terms]}
    keys = set(seeds)
    for s in seeds:
        keys.add(re.sub(r'(专项|能力|理解|评测|测试)+$','',s))
    for line in CONCEPTS:
        if any(t in s for s in seeds for t in line.split()):
            keys.update(line.split())
    return sorted(keys-{''})


def recall(root, ability, terms, *, library=None, scenes=None):
    keys = expand(ability,terms)
    pool,probes,views = library or read_library(root)
    if scenes is not None:
        scenes.update(Counter(r['scene'] for r in pool.values()))
    stamp = digest(load(root/'文件指纹.json'))
    total = len(pool)
    def matches(k,r,probe):
        fields = [k,r['scene'],*r['abilities'],*r['tags'],*(m['text'] for m in r['conversation']),
                  json.dumps(probe,ensure_ascii=False)]
        hay = norm('\n'.join(fields))
        return [q for q in keys if q in hay]

    def general():
        return {k:m for k,r in pool.items() if (m:=matches(k,r,probes[k]))}

    # Route by the requested dimension, never by a related term or the mere existence of a card.
    special = {name:(v['name'],v['ids']) for name,v in views.items()}
    skipped = []
    for path in sorted((root.parent.parent/'已确认专项').rglob('*.json')):
        a = load(path)
        if a.get('library_hash') != stamp:
            skipped.append(path.name)
            continue
        v,c = a['receipt'],a['confirmation']
        check = pool_pack(root,a['ids'],a['metric'],pool,probes,views,v['selection'])[0]
        require(check==v and a['input_hash']==c['input_hash']==v['input_hash']
                and c['decision']=='批准复用' and all(c.get(f) for f in ('run_id','reviewer','date','evidence','review_notes')),
                '专项归档核验失败：'+path.name)
        label = path.relative_to(root.parent.parent/'已确认专项').with_suffix('').as_posix()
        special['已确认/'+label] = (label,a['ids'])
    prior, extra = {}, {}
    blocked = {r['input_hash'] for r in load(root/'05_预留/预留清单.json')}
    by_input = {r['input_hash']:k for k,r in pool.items()}
    for label,token,cases,validated,tier in catalog(root.parent.parent,stamp,skipped):
        members = {'已验证':[],tier:[]}
        for c in cases:
            cv = c['request_body']['conversation']
            sig = digest(cv)
            if sig in blocked:
                continue
            k = by_input.get(sig)
            if k is None:
                # A task-local original or adaptation has no pool ID. Keep the original story.
                src = c['provenance']
                if src['source'] not in ('DRAFT','SPECIAL') and 'parent_hash' not in src:
                    continue
                k = 'SP-'+sig[:24]
                by_input[sig] = k
                extra[k] = specialty_row(label,token,c,sig)
            state = '已验证' if c['case_id'] in validated else tier
            members[state].append(k)
            prior.setdefault(k,[]).append(dict(ability=label,status=state,record=token,tag=c['review']['tag']))
        for status,keys_in_group in members.items():
            if keys_in_group:
                special[status+'/'+token] = (label,keys_in_group)

    target = ability_key(ability)
    direct = [n for n,(label,_) in special.items() if target and
              target in (ability_key(label),ability_key(label.split('/')[-1]),ability_key(n))]
    direct.sort(key=specialty_priority)
    # IDs in a matching specialty are retrieved in source order, even without a keyword hit.
    if direct:
        first = [k for name in direct for k in special[name][1]]
        hits = general()
    else:
        hits = general()
        first = sorted(hits,key=lambda k:-len(hits[k]))
    other = {k:m for k,r in extra.items() if (m:=matches(k,r,r['tags']))}
    cross = {}
    for name,(label,members) in special.items():
        by_name = name in direct or any(q in norm(name+' '+label) for q in keys)
        cross[name] = [k for k in members if by_name or k in hits or k in other]
    ids = list(dict.fromkeys(first+list(hits)+[k for seq in cross.values() for k in seq]))
    summary = dict(ability=ability,terms=terms,expanded=keys,library_hash=stamp,scanned=total,
                   route='专项优先' if direct else '通用优先',direct=direct,
                   general=list(hits),special=cross,other_versions=skipped)
    # Only expose additional material through this particular query, never write it to the pool.
    if library is not None:
        for k in extra.keys() & set(ids):
            pool[k] = extra[k]
            probes[k] = {}
    records = {**pool,**extra}
    template = dict(ability=ability,terms=terms,fingerprint=digest(summary),
                    rejected=[],external=dict(status='',reference='',reason=''),permission='',gaps={})
    rows = [dict(id=k,story=records[k]['story'],scene=records[k]['scene'],source=records[k]['source'],
                 origin=records[k]['origin'],turns=records[k]['turns'],
                 policy=records[k]['policy'],previous=prior.get(k,[]),matched=hits.get(k,other.get(k,[])),views=[n for n,v in cross.items() if k in v],
                 lines=[m['text'] for m in records[k]['conversation']]) for k in ids]
    return summary,rows,template


# Reading order only: these cues never expand the recall set or certify suitability.
AUDIENCE = (
    ('年龄|儿童|孩子|长辈', r'岁|小朋友|小班|幼儿|宝宝|孩子|小孩|儿童|小学|老人|爷爷|奶奶|长辈'),
    ('知识|新手|术语|基础', r'听不懂|没听懂|难懂|太难|名词|术语|新手|初学|刚学|没弄明白|举.{0,3}例|简单讲|零基础'),
    ('对象|关系|收件|称呼', r'写给|发给|群里|群发|家长|同事|领导|老师|伴侣|客户|称呼|不熟'),
    ('偏好|语气|口吻|风格', r'简短|短[一点的些]|别太长|简单点|肉麻|委婉|温和|语气|口吻|不想.{0,6}(像|说|听|显|解释)|听起来'),
)


def shortlist(summary, rows, design=None, limit=None):
    """Rank the reading queue; keep the exhaustive evidence and its fingerprint untouched."""
    if design is not None:
        require(ability_key(design['ability'])==ability_key(summary['ability']), '检索与设计能力不同')
        groups = design['groups']
        require(groups and all(type(g['count']) is int and type(g['multi']) is int and
                0<=g['multi']<=g['count'] and g['count']>0 for g in groups) and
                sum(g['count'] for g in groups)==design['total'], '检索设计的分组或配额不符')
    else:
        groups = [dict(tag=summary['ability'],focus='',count=1,multi=0)]
    if limit is None:
        limit = 3*design['total'] if design is not None else 60
    require(type(limit) is int and limit>0, '精读条数必须为正整数')
    direct = set(summary['direct'])
    general = set(summary['general'])
    concepts = {q:s for s in CONCEPTS for q in s.split()}
    def score(r):
        user = norm('\n'.join(r['lines'][::2]))
        scene = norm(r['scene'])
        # A tag such as 自然口语化 must not get three votes for nested synonyms.
        votes = {}
        for q in r['matched']:
            family = concepts.get(q,q)
            points = 5 if q in user else 2 if q in scene else 1
            votes[family] = max(votes.get(family,0),points)
        base = sum(votes.values())
        cues = []
        if '受众' in summary['ability'] or '听众' in summary['ability']:
            cues = [key for key,pattern in AUDIENCE if re.search(pattern,user)]
            action = re.search(r'怎么.{0,6}[写说讲回教]|帮我|替我|斟酌|写给|发给|想.{0,4}句|直接跟|举例',user)
            base += 6*len(cues) + (8 if action and cues else 0)
        tier = bool(direct.intersection(r['views'])) if direct else r['id'] in general
        return tier,base,user,scene,cues

    scores = {r['id']:score(r) for r in rows}
    queues,slots = {},[]
    for i,g in enumerate(groups):
        focus = norm(g['tag']+' '+g['focus'])
        phrases = set(re.findall(r'(?=(\w\w))',focus))
        def rank(r):
            tier,base,user,scene,cues = scores[r['id']]
            affinity = sum(2 if q in user else 1 if q in scene else 0 for q in phrases)
            return tier,base+min(affinity,8)+8*any(re.search(key,focus) for key in cues)
        ranked = {r['id']:rank(r) for r in rows}
        for multi,n in [(False,g['count']-g['multi']),(True,g['multi'])]:
            if n:
                # Interleave groups; if one turn type runs out, continue with the rest.
                def priority(r):
                    tier,value = ranked[r['id']]
                    return tier,design is None or (r['turns']>1)==multi,value
                queues[i,multi] = iter(sorted(rows,key=priority,reverse=True))
                slots.extend(((j+0.5)/n,i,multi) for j in range(n))
    ordered = {}
    slots.sort()
    while queues:
        for _,i,multi in slots:
            if (i,multi) not in queues:
                continue
            for r in queues[i,multi]:
                if r['id'] not in ordered:
                    ordered[r['id']] = r
                    break
            else:
                del queues[i,multi]
    # Keep source priority even if the first source has fewer stories than the limit.
    stories,order = set(),{}
    for k,r in ordered.items():
        order[k] = (not scores[k][0],r['story'] in stories)
        stories.add(r['story'])
    return sorted(ordered.values(),key=lambda r:order[r['id']])[:limit]


def evidence(s):
    return isinstance(s,str) and len(s.strip())>=4 and not re.search('待补|待填|待确认|TODO|占位',s,re.I)


def audit(search, cases, record, original=False):
    summary,rows,template = search
    chosen = {c['case_id'] for c in cases if c['provenance']['source']!='DRAFT'}
    synth = [c for c in cases if c['provenance']['source']=='DRAFT']
    ids = {r['id'] for r in rows}
    gaps = {}
    for c in synth:
        tag = summary['ability'] if original else c['review']['tag']
        gaps.setdefault(tag,[0,0])[int(c['turns']>1)] += 1
    if record is not None:
        require(record.keys()==template.keys() and all(record[k]==template[k] for k in ('ability','terms','fingerprint')),
                '检索记录与能力、检索词或当前资产不一致，请重新检索')
    if synth:
        require(record is not None,'AI 补题前须用 sourcing.py 检索通用池和专项，提交 --sourcing 复筛与外部补缺记录')
        require(len(summary['expanded'])>=3,'补充行为词和场景词，不能只搜能力名')
        rejected = set()
        for item in record['rejected']:
            keys = item['ids']
            require(isinstance(keys,list) and keys and len(set(keys))==len(keys) and
                    not rejected.intersection(keys) and evidence(item['reason']),'未选候选需分组记录不适配或不可改编的原因')
            rejected.update(keys)
        missing = ids-chosen-rejected
        require(not missing,'仍有候选未复筛：'+'、'.join(sorted(missing)[:10]))
        require(rejected==ids-chosen,'排除项含已用题或非本轮候选')
        ext = record['external']
        require(isinstance(ext,dict) and ext.get('status') in ('已检索仍缺','用户限定离线')
                and evidence(ext.get('reference')) and evidence(ext.get('reason')),
                '先核查外部来源、许可与剩余缺口；限定离线须引用用户决定')
        if ext['status']=='已检索仍缺':
            require(re.search(r'https?://[^\s/]+/\S+',ext['reference']) or Path(ext['reference']).is_file(),
                    '外部检索需注明原始数据页或可核对的本地记录路径')
        require(evidence(record['permission']),'缺少 AI 定向补题授权引用')
        require(record['gaps']==gaps and all(type(n) is int for v in record['gaps'].values() for n in v),
                'AI 题超出或不符已记录的观察点、单多轮缺口：'+str(gaps))
    return inventory(summary,ids,cases,record,original)


def inventory(summary,ids,cases,record,original=False):
    chosen = {c['case_id'] for c in cases if c['provenance']['source']!='DRAFT'}
    breakdown = {}
    for c in cases:
        tag = summary['ability'] if original else c['review']['tag']
        slot = breakdown.setdefault(tag,dict(原题=[0,0],改编=[0,0],新编=[0,0]))
        source = c['provenance']
        kind = '新编' if source['source']=='DRAFT' else '改编' if 'parent_hash' in source else '原题'
        slot[kind][int(c['turns']>1)] += 1
    return dict(search=summary,unique=len(ids),reused=len(chosen),additional_ids=sorted(chosen-ids),by_group=breakdown,
                adapted=sum('parent_hash' in c['provenance'] for c in cases),
                synthetic=len(cases)-len(chosen),record=record,archive='评测后凭实际结果与人工确认另存，未入库')


def specialty_row(label,token,c,sig):
    return dict(id='SP-'+sig[:24],story=c['story'],scene=c['scene'],turns=c['turns'],
                conversation=c['request_body']['conversation'],input_hash=sig,abilities=[label],
                tags=[c['review']['tag']],source='SPECIAL',origin='专项候选 · '+c['provenance']['origin'],
                locator=token+':'+c['case_id'],policy='仅本地候选，须复筛；外发另核准')


def restore_specials(root,library,frozen,edits):
    """Rehydrate only pinned SP rows from still-eligible evidence, never by text similarity."""
    wanted = {c['provenance']['locator']:c['case_id'] for c in frozen['cases']
              if c['case_id'] in edits and c['provenance']['source']=='SPECIAL'}
    if not wanted:
        return
    pool,probes,_ = library
    blocked = {r['input_hash'] for r in load(root/'05_预留/预留清单.json')}
    for label,token,cases,_,_ in catalog(root.parent.parent,frozen['library_hash'],[]):
        for c in cases:
            key = wanted.pop(token+':'+c['case_id'],None)
            if key is None:
                continue
            sig = digest(c['request_body']['conversation'])
            row = specialty_row(label,token,c,sig)
            require(key==row['id'] and key not in pool and sig not in blocked, key+' 专项来源或题号不符')
            pool[key],probes[key] = row,{}
    require(not wanted,'专项来源失效或已隔离，需重新检索：'+'、'.join(wanted.values()))


def fixed(frozen,cases,library_hash):
    """Only inherit source facts. No previous reply, score, approval or inferred rejection."""
    old = frozen['sourcing']
    summary = old['search']
    require(library_hash==frozen['library_hash']==summary['library_hash'], '原卷素材版本变化，需重新检索')
    prior = {c['case_id']:c for c in frozen['cases']}
    for c in cases:
        k = c['case_id']
        require(k in prior and c['provenance']['source']!='DRAFT' and
                all(c[f]==prior[k][f] for f in ('story','scene','request_body','provenance')) and
                all(c['review'][f]==prior[k]['review'][f] for f in ('tag','focus')),
                k+' 题面、考点或来源变化，需重新检索')
    if not old.get('reuse'):
        require(set(prior)=={c['case_id'] for c in cases}, '修订不能借用其他题的来源')
        return old
    ids = set(summary['general']).union(*summary['special'].values())
    result = dict(inventory(summary,ids,cases,None),reuse=old['reuse'])
    special = sum(c['provenance']['source']=='SPECIAL' for c in cases)
    if special:
        result['special'] = special
    return result


def describe(a):
    if ref:=a.get('reuse'):
        detail = (f"含已核对的专项候选 {a['special']} 题" if a.get('special') else
                  f"原库题 {a['reused']-a['adapted']}，沿用原改编 {a['adapted']}")
        return (f"固定复用 {ref['task']} / {ref['batch']}：{a['reused']} 题"
                f"（{detail}）。"
                "仅核对原卷与本地来源，不重新选题，不沿用历史评分或授权。")
    s = a['search']
    cross = set().union(*s['special'].values())
    ext = a['record']['external']['status'] if a['synthetic'] else '无补缺需求'
    return (f"{s.get('route','历史检索')}｜通用池 {s['scanned']} 条中召回 {len(s['general'])}，专项交叉命中 {len(cross)}，"
            f"合并去重 {a['unique']}，另选库题 {len(a['additional_ids'])}；复用 {a['reused']}（含改编 {a['adapted']}），"
            f"外部：{ext}，AI 补缺 {a['synthetic']}。{a['archive']}。")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('ability')
    p.add_argument('terms',nargs='*')
    p.add_argument('--library',type=Path,default=LIBRARY)
    p.add_argument('--out',type=Path,help='新建检索工作目录，含候选与补缺记录模板')
    p.add_argument('--design',type=Path,help='按设计.json 中的观察点和单多轮比例交错精读')
    p.add_argument('--limit',type=int,help='精读上限，默认题量的三倍，无设计时 60 条')
    a = p.parse_args()
    scenes = {}
    summary,rows,template = recall(a.library,a.ability,a.terms,scenes=scenes)
    first = shortlist(summary,rows,load(a.design) if a.design else None,a.limit)
    if a.out:
        require(not a.out.resolve().is_relative_to(a.library.resolve()),'不可写入资产快照')
        a.out.mkdir(parents=True,exist_ok=False)
        dump(a.out/'检索.json',summary)
        dump(a.out/'候选.json',rows)
        dump(a.out/'优先候选.json',first)
        dump(a.out/'补缺记录.json',template)
        dump(a.out/'全池场景分布.json',scenes)
    else:
        for r in first:
            print(json.dumps(r,ensure_ascii=False))
    print(f"{summary['route']}｜通用池 {summary['scanned']} → {len(summary['general'])}；专项交叉 {len(summary['special'])} 个视图；合并 {len(rows)} 条，优先精读 {len(first)} 条（不是全部复筛）",file=sys.stderr)


if __name__=='__main__':
    try:
        main()
    except (KeyError,TypeError,ValueError,OSError) as e:
        sys.exit('停止：'+str(e))
