"""Platform-free checks for frozen plans, disjoint batches and execution receipts."""
import re
from .files import digest, index, require
from .tasks import now
from .review import gate


def label(value):
    require(isinstance(value, str) and re.fullmatch(r'[\w.: /@+-]{1,160}', value)
            and value.strip() == value and '://' not in value and not value.lower().startswith(('bearer ', 'sk-')),
            '只填名称或标识符，不能含 URL、请求头或密钥')
    return value


def fingerprint(value):
    require(isinstance(value, str) and re.fullmatch('[a-f0-9]{64}', value), '配置需要完整 SHA-256 指纹')
    return value


def scope(raw):
    """Allow-list only. Approval covers execution, never publication or baseline promotion."""
    fields = {'model','judge','endpoint_hash','evaluator_hash','max_calls','max_retries','destinations'}
    if 'isolate_one' in raw:
        require(raw['isolate_one'] is True, '仅显式启用时填写 isolate_one: true')
        fields.add('isolate_one')
    if 'adapter' in raw:
        require(raw['adapter']=='router-v1','不支持的适配模式')
        fields.add('adapter')
    if 'resume_preflight' in raw:
        require(raw['resume_preflight'] is True and raw.get('adapter')=='router-v1'
                and raw['max_retries']==0,'预检恢复仅适用于不重试评分的适配计划')
        fields.add('resume_preflight')
    if 'max_judge_repairs' in raw:
        require(raw.get('isolate_one') and raw.get('adapter')=='router-v1'
                and type(raw['max_judge_repairs']) is int and 0<=raw['max_judge_repairs']<=2,
                '仅 H1 可在预算内补评 0–2 条已核实原答')
        fields.add('max_judge_repairs')
    require(set(raw) == fields, '确认范围字段不符，禁止传入完整端点或裁判配置')
    for key in ('model', 'judge'):
        label(raw[key])
    for key in ('endpoint_hash', 'evaluator_hash'):
        fingerprint(raw[key])
    for key in ('max_calls','max_retries'):
        require(type(raw[key]) is int and raw[key] >= 0, '调用和重试上限必须为非负整数')
    require(isinstance(raw['destinations'], list) and raw['destinations']
            and all(label(s) for s in raw['destinations']), '缺少数据去向')
    return raw


def partition(batches, expected):
    """A batch is a set of planned IDs, not just a preflight count."""
    seen = set()
    for tag, keys in batches.items():
        label(tag)
        require(isinstance(keys, list) and keys, '批次题号不能为空')
        ids = index(keys, lambda k:k).keys()
        require(not seen.intersection(ids), '分批题号有交集')
        seen.update(ids)
    require(seen == set(expected), '分批题号并集不是原卷')


def layout(plan):
    tags = {}
    for name, section in plan['sections'].items():
        for tag, keys in section['batches'].items():
            require(tag not in tags, '批次标签重复')
            tags[tag] = (name, keys)
    require(tags, '空任务')
    require(list(tags) == plan.get('order',list(tags)), '分批顺序与冻结计划不符')
    return tags


def confirm(doc, plan_hash, record, *, smoke_only=False, remaining=False):
    plan = doc['plan']
    require(plan_hash == doc['plan_hash'] == digest(plan), '确认卡与计划指纹不一致')
    if remaining:
        prior = doc['approval']
        require(not smoke_only and prior and prior['action']=='smoke' and prior['plan_hash']==plan_hash
                and doc['stage']=='awaiting_remaining' and record!=prior['record'],
                '仅在首批通过后，凭新的明确授权确认余量')
        prior['remaining'] = dict(record=label(record), at=now())
        prior['action'] = 'execute'
        return
    require(plan['kind'] != 'review' and not doc['approval'] and not doc['progress'], '不能重复确认或授权历史复盘')
    block = gate(doc)
    if block:
        raise ValueError(block[1])
    require(plan['scope'], '仅设计的方案缺少执行范围，需另建执行版本')
    limits = scope(plan['scope'])
    require(limits['max_calls'] >= 2*plan['items'], '授权调用上限不足')
    approval = dict(plan_hash=plan_hash, record=label(record), at=now(), action='execute')
    if smoke_only:
        first = next(iter(layout(plan)))
        require(first.endswith('-smoke'), '首批不是冒烟批次，不能仅授权冒烟')
        approval.update(action='smoke', only_tag=first)
    doc['approval'] = approval


def pending(doc, tag):
    require(not gate(doc), '准备或复核尚未完成')
    require(doc['approval'] and doc['approval']['plan_hash'] == digest(doc['plan']), '无本计划的执行确认')
    require(doc['approval']['action']=='execute' or (doc['approval']['action']=='smoke'
            and tag==doc['approval']['only_tag']), '仅授权首批，余量需另行确认')
    require(doc['stage'] == 'confirmed' and tag == doc['next_tag'], '批次不在待处理位置，禁止重复提交')
    require(tag not in doc['progress'], '已有提交记录，禁止覆盖')
    doc['progress'][tag] = dict(state='unknown', runs=[], since=now())


def isolated(entry, local):
    """Only a known single fault in a terminal, otherwise healthy batch."""
    return (entry['state']=='verified' and entry['status'] in ('COMPLETED','COMPLETED_WITH_ERRORS')
            and not entry.get('error') and len(entry['ok'])>=4 and len(entry['issues'])==1
            and set(entry['issues'])==set(local))


def judge_pair(doc):
    """An auto H1 plan may spend its two spare calls on two distinct verified answers."""
    p = doc['plan']
    limits = p.get('scope') or {}
    approval = doc.get('approval') or {}
    if not (limits.get('max_judge_repairs')==2 and limits.get('isolate_one')
            and p['human']=='none' and len(p['sections'])==1 and doc.get('automation')
            and approval.get('action')=='execute' and approval['record']=='auto-'+doc['automation']['group']
            and limits['max_calls']>=2*p['items']+2 and not doc.get('execution',{}).get('retries')):
        return False
    issues = [kind for e in doc['progress'].values() for kind in e.get('issues',{}).values()]
    return issues==['judge','judge']


def can_advance(plan, entry, *, pair=False):
    if not entry['issues']:
        return entry['status']=='COMPLETED' and not entry.get('error')
    if pair and len(entry['issues'])==2:
        return (entry['state']=='verified' and entry['status'] in ('COMPLETED','COMPLETED_WITH_ERRORS')
                and not entry.get('error') and len(entry['ok'])>=3
                and set(entry['issues'])==set(entry.get('local_issues',[]))
                and set(entry['issues'].values())=={'judge'})
    return ((plan.get('scope') or {}).get('isolate_one') is True
            and isolated(entry,entry.get('local_issues',[])))


def reconcile(doc):
    """Reject mixed sources. Never advance uncertain or systemic failures."""
    plan, progress = doc['plan'], doc['progress']
    tags = layout(plan)
    require(progress.keys() <= tags.keys(), '额外批次')
    index([rid for item in progress.values() for rid in item['runs']], lambda x:x)
    configs, suites, ok, failed = set(), {}, 0, 0
    for tag, entry in progress.items():
        name, keys = tags[tag]
        if entry['state'] == 'unknown':
            require(not entry['runs'], '未知提交不能假定 Run')
            continue
        require(len(entry['runs']) == 1, '专项分卷只能直接绑定一个 Run')
        actual = entry['actual']
        identity = (actual['suite'], actual['prompt'], actual['prompt_hash'])
        require(suites.setdefault(name,identity) == identity, '专项内 Suite 或 Prompt 不一致')
        require(actual['prompt_hash'] == plan['sections'][name]['prompt_hash'], '裁判 Prompt 漂移')
        configs.add(tuple(actual[k] for k in ('endpoint','evaluator','endpoint_hash','evaluator_hash','judge')))
        if plan['scope']:
            for k in ('endpoint_hash','evaluator_hash','judge'):
                require(actual[k] == plan['scope'][k], '实际配置不符：'+k)
        if entry['state'] == 'verified':
            partition({k:v for k,v in [('ok',entry['ok']),('issues',list(entry['issues']))] if v}, keys)
            ok += len(entry['ok'])
            failed += len(entry['issues'])
    require(len(configs) <= 1, '跨批次端点或裁判配置漂移')
    models = {m for e in progress.values() for m in e.get('actual',{}).get('models',[])}
    require(len(models) <= 1, '跨批次本体版本漂移')
    if plan['scope'] and models:
        require(models == {plan['scope']['model']}, '本体模型与计划不符')
    doc['counts'] = dict(valid=ok, issues=failed, pending=plan['items']-ok-failed)
    doc['next_tag'] = next((t for t in tags if t not in progress), None)
    states = {v['state'] for v in progress.values()}
    pair = failed==2 and judge_pair(doc)
    if 'unknown' in states:
        stage, action = 'unknown', '提交结果未知，先核对平台，不得重发'
    elif 'blocked' in states or (failed>1 and not pair) or any(e['state']=='verified' and not can_advance(plan,e,pair=pair)
                                                for e in progress.values()):
        stage, action = 'blocked', '核查异常与原 Run，不自动补跑或合并'
    elif 'bound' in states:
        stage, action = 'bound', '查询已绑定的 Run，不重新发起'
    elif not doc['next_tag'] and failed:
        stage, action = 'partial', '已完成批次，异常题单独隔离；查看恢复清单，不自动重试'
    elif not doc['next_tag']:
        stage, action = 'verified', '仅复盘已核验结果，不重新取答'
    elif doc['approval'] and doc['approval']['action']=='smoke' and doc['next_tag']!=doc['approval']['only_tag']:
        stage, action = 'awaiting_remaining', '冒烟已核验，余量未授权，等待另行确认'
        doc['next_tag'] = None
    elif doc['approval']:
        stage, action = 'confirmed', '核对平台状态、剩余额度及下一批，不自动发起'
        if failed:
            action = f'已隔离 {failed} 题，仅可继续获批余量，不补跑异常题'
    else:
        stage, action = 'planned', '审核方案；未获本次确认不得执行'
    block = gate(doc)
    if block:
        require(not progress and not doc['approval'], '准备未通过，不接受执行记录')
        stage, action = block
    if block or stage in ('unknown','blocked','bound'):
        doc['next_tag'] = None
    if doc.get('closure'):
        require(stage=='awaiting_remaining', '结项记录与已核验的首批不一致')
        doc['counts'].update(skipped=doc['counts']['pending'], pending=0)
        stage, action = 'closed', '首批已核验并结项，余量本轮不执行；仅可复盘，重测请另建任务'
    doc.update(stage=stage, next=action)
