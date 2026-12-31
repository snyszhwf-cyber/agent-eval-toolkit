"""Validate an independent review record; never generate a verdict from structure alone."""
from .files import index, require
from .tasks import reference, unique_json, now


def accept(doc, folder, path):
    from .checks import label
    plan = doc['plan']
    prep = plan.get('preparation')
    require(prep and not doc.get('review') and not doc['approval'] and not doc['progress'],
            '本任务不接受重复复核或事后更换意见')
    data = unique_json(path)
    require(set(data)-{'suggestions'} == {'author','reviewer','independent','plan_hash','packet_hash','checks','general'},
            '请按独立复核模板填写')
    require(isinstance(data.get('suggestions',''),str), '非阻塞建议应为文本')
    require(data['author']==prep['author'] and data['independent'] is True and
            label(data['reviewer']).casefold()!=prep['author'].casefold(), '需要不同上下文的独立复核，不能自审')
    require(data['plan_hash']==doc['plan_hash'] and data['packet_hash']==doc['artifacts']['packet']['sha256'],
            '复核与本次计划或审核包不匹配')
    rows = index(data['checks'],lambda r:r['id'])
    keys = {k for s in plan['sections'].values() for batch in s['batches'].values() for k in batch}
    subset = prep.get('recheck')
    if subset:
        require('prior_review' in doc['artifacts'] and set(subset) < keys and
                (set(prep['changed']) & keys) <= set(subset), '增量复核缺上轮依据或变更题')
    require(rows.keys()==(set(subset) if subset else keys), '独立复核未覆盖本轮送审题或出现未知题号')
    issues = []
    for k,r in rows.items():
        require(set(r)=={'id','alternative','issue'} and isinstance(r['issue'],str) and
                isinstance(r['alternative'],str) and r['alternative'].strip().casefold()
                not in ('','通过','无','待填','—','pass','ok','同上','无问题','todo'),
                k+' 需提供另一种合理答法或误判反例')
        if r['issue'].strip():
            issues.append(k)
    require(isinstance(data['general'],str), '整卷意见应为文本')
    if data['general'].strip():
        issues.append('*')
    doc['artifacts']['review'] = reference(folder,path)
    doc['review'] = dict(reviewer=data['reviewer'],at=now(),plan_hash=doc['plan_hash'],
                         checked=len(rows),issues=issues)
    if subset:
        doc['review']['carried'] = len(keys)-len(rows)


def gate(doc):
    prep = doc['plan'].get('preparation')
    if not prep:
        return None
    review = doc.get('review')
    if not review:
        if prep.get('recheck'):
            return 'review_pending',f"待独立增量复核 {len(prep['recheck'])}/{doc['plan']['items']} 题，未通过不可执行"
        return 'review_pending','待独立上下文逐题复核；程序校验不代替语义审核'
    require(review['plan_hash']==doc['plan_hash'] and 'review' in doc['artifacts'], '复核记录失效')
    if prep.get('recheck'):
        require('prior_review' in doc['artifacts'] and review['checked']==len(prep['recheck']) and
                review['checked']+review.get('carried',0)==doc['plan']['items'], '增量复核记录不完整')
    if review['issues']:
        if prep['round'] >= 2:
            return 'pm_needed','两轮修订后仍有争议，交 PM 决定，不再自动修订'
        return 'needs_revision','依据复核意见另建修订版，保留本轮记录'
    if not doc['plan']['scope']:
        return 'design_only','设计复核完成；缺真实执行配置，不能确认执行'
    return None
