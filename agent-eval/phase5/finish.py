"""Offline closeout of verified runs, with or without human marks."""
from collections import Counter

from core import specialties, tasks
from core.files import digest, dump, require, file_hash
from phase5 import analyze, machine
from task_io import rebuild


def gather(root, ids, forms=None, calibration=False, *, auto=False):
    """Keep task order for display only; evidence is keyed by (group, id) and snapshot."""
    parts, sources, dbs, projects = [], {}, set(), set()
    require(not forms or (not calibration and len(forms)==len(ids)), '每个任务对应一个回收目录，冻结校准不替换原表')
    for i,key in enumerate(ids):
        folder, doc = tasks.select(root, key)
        plan = doc['plan']
        human = bool(forms or calibration)
        if human:
            from phase5.review import form_paths, paired
            require(plan['protocol']=='phase4' and doc['stage']=='verified','人机交付需全卷已核验')
            require(len({bool(s['pilot']) for s in plan['sections'].values()})==1,'试评与正式卷请分开交付')
            require(not calibration or plan['human']=='form','没有冻结人评，先导出并回收原批次盲评表')
            require(not forms or plan['human']!='form','已绑定历史人评，请用 --calibration 核回原表')
            batches,_ = rebuild(folder,plan)
            directory = forms[i] if forms else None
            paths = form_paths(folder,plan,directory)
            hashes = {g:list(map(file_hash,ps)) for g,ps in paths.items()}
            data = paired(folder,doc,batches,directory,paths=paths)
            data.update(stage=doc['stage'],protocol=plan['mode'],form_hashes=hashes,
                        readonly=plan['kind']=='review' or plan['human']!='planned')
        else:
            require(doc['stage'] in ('verified','partial') and not doc['counts']['pending']
                    and plan['kind'] in ('new','retest') and not any(s['pilot'] for s in plan['sections'].values()),
                    '仅接收已核回的正式纯机评；人评用 --forms 或 --calibration')
            data = machine.collect_task(folder, doc)
            if auto and doc.get('automation') and doc['stage']=='partial':
                from auto_repair import repair
                repair(folder,doc,data)
        parts.append(data)
        projects.add(plan['project'])
        dbs.add((folder/doc['database']).resolve())
        for name,s in plan['sections'].items():
            require(name not in sources, '同一专项不可重复汇总：'+name)
            sources[name] = {k:tasks.checked(folder,s[k],internal=True) for k in ('source','anchors','prompt')}
            if human:
                require(hashes[name]==list(map(file_hash,paths[name])),'回收表读取期间发生变化')
                sources[name].update(forms=paths[name],pilot=s['pilot'])
    require(len(projects)==len(dbs)==1,'不可跨项目或数据库汇总')
    data = parts[0]
    if len(parts)>1:
        require(len({(p['mode'],p.get('readonly')) for p in parts})==1,'试评、正式、追加人评或历史任务请分开交付')
        complete = all(p['stage']=='verified' for p in parts)
        require(complete or (auto and not human),'有隔离题的批次须单独处理')
        runs = {g:v for p in parts for g,v in p['runs'].items()}
        rows = [r for p in parts for r in p['rows']]
        require(len({(tuple(v['models']),v['judge'],v.get('adapter')) for v in runs.values()})==1
                and len({p['protocol'] for p in parts})==1,'取答、裁判或协议不一致，分开交付')
        require(len({digest(r['conversation']) for r in rows})==len(rows),'不同卷有重复对话，请分开交付')
        data = dict(data,task=' + '.join(ids),plan_hash=digest([p['plan_hash'] for p in parts]),
                    runs=runs,rows=rows,samples=len(rows))
        if not complete:
            data.update(stage='partial',complete_groups=[g for p in parts if p['stage']=='verified' for g in p['runs']])
        if human:
            data['form_hashes'] = {g:h for p in parts for g,h in p['form_hashes'].items()}
    return data, sources, projects.pop(), dbs.pop()


def needs_review(r):
    return r.get('judge') in (0,1) or r.get('human') in (0,1)


def packet(data):
    """Shortlist every miss and one control per specialty; show other passes for anomaly scan."""
    view = analyze.inspect(data)
    codes = {(r['group'],r['id']):f'Q{i:03}' for i,r in enumerate(data['rows'],1)}
    for r in view['evidence']:
        r['code'] = codes[r['group'],r['id']]
    shown = {r['code'] for r in view['evidence']}
    view['other_passes'] = [dict(code=code,group=r['group'],id=r['id'],last=r['conversation'][-1],
                                 reply=r['reply'],rule=r['scale']['2分'])
                            for r in data['rows'] if r['judge']==2
                            and (code:=codes[r['group'],r['id']]) not in shown]
    # Seed identities and excerpts, never infer a semantic verdict from the grade.
    outline = [dict(group=r['group'],id=r['id'],title='',quote=r['reply'][:140],
                    target='',why='',fix='',**(dict(audit='',ideal='',retest='') if needs_review(r) else {}),
                    **(dict(cause='') if r['kind']=='评分分歧' else {}))
               for r in view['evidence'] if r['kind'] not in ('未配对','执行异常','待核回','本轮不执行')]
    view['notes_template'] = dict(snapshot=view['snapshot'],decision='',actions=[],
                                  findings=dict.fromkeys(data['runs'],''),cases=outline)
    if data.get('review')=='joint' and data['mode']=='formal':
        view['notes_template'].update(calibration='',calibration_actions=[])
        view['report_guidance'] = ('先按完整机评写产品表现、亮点、短板与复测优先级，actions 只放产品行动。'
                                   '另在 calibration 解释配对与分歧，calibration_actions 写评测体系优化。')
    view['next'] = 'Codex 同轮逐题复核，补齐 notes 后继续 finish；不是等待用户打分，不重调模型。'
    return view


def validate(data, notes):
    analyze.validate_notes(data, notes)
    keyed = {(a['group'],a['id']):a for a in notes['cases']}
    expected, checked = set(), set()
    for row in data['rows']:
        a = keyed.get((row['group'],row['id']))
        label = analyze.kind(row)
        if a:
            require(a.get('target') in ('产品','题目','评分规则','裁判争议','待复核','正常对照'),'缺少问题归因对象')
        if label=='正常对照':
            expected.add(row['group'])
            if a:
                checked.add(row['group'])
                require(a['target']!='产品','满分异常须先标争议，不得直接作为确定产品缺口')
        elif needs_review(row):
            require(a and a['target']!='正常对照' and all(
                analyze.word(a.get(k)) for k in ('audit','ideal','retest')),
                row['id']+' 缺逐题归因、裁判复核、参考回复或复测方法')
            require(a['ideal'].strip()!=row['reply'].strip() or a['target']=='裁判争议',
                    row['id']+' 请提供针对本题的改写')
            if label=='评分分歧':
                require(a.get('cause') in analyze.CAUSES,row['id']+' 缺人机分歧原因')
            if label in ('评分分歧','单方未达标'):
                require(a['target']!='产品',row['id']+' 争议或单侧判分不能直接确认为产品缺陷')
    require(checked==expected,'缺满分对照或异常复核：'+'、'.join(sorted(expected-checked)))
    return Counter(keyed[r['group'],r['id']]['target'] for r in data['rows'] if needs_review(r))


def finish(args, prepared=None, metrics=None):
    data, sources, project, db = prepared or gather(args.root,args.ids,getattr(args,'forms',None),getattr(args,'calibration',False))
    joint = data['mode']!='machine'
    if not args.notes:
        result = packet(data)
        if args.out:
            dump(args.out,result.pop('notes_template'))
            result['template_file'] = str(args.out)
        return result
    notes = tasks.unique_json(args.notes)
    counts = validate(data,notes)
    totals = '、'.join(f'{key} {n} 条' for key,n in counts.items()) or '没有已计分的未达标案例'
    if data.get('review')=='joint' and data['mode']=='formal' and notes.get('calibration_actions'):
        summary = (f'已逐题复核任一方给出低分的 {sum(counts.values())} 条回复，其中{totals}。'
                   '保留双方原分，分歧依据见第六节。') if counts else ''
        notes = dict(notes,review_summary=summary)
    elif joint:
        notes = dict(notes,review_summary=f'任一方未达标逐题复核：{totals}。保留人机原分，归因不是仲裁。')
    else:
        notes = dict(notes,review_summary=f'未达标逐题复核：{totals}。归因仅为复核建议，保留原始机评分；未经人工校准。')
    filename = '专项试评报告.md' if data['mode']=='pilot' else '专项评测报告.md'
    frozen = {}
    if joint and not data['readonly']:
        for i,(name,s) in enumerate(sources.items(),1):
            for j,(path,h) in enumerate(zip(s['forms'],data['form_hashes'][name]),1):
                frozen[f'回收表/{i}-{j}.xlsx'] = (path,h)
    root = args.out or args.root.parent/'评测产出'/(('隔离验证-' if args.sandbox else '专项-')+digest(notes)[:16])
    root = root.resolve()
    if args.sandbox and project.casefold()=='loona':
        require(all(s['source'].drive.casefold()==root.drive.casefold() for s in sources.values()),
                '离线归档使用相对路径，请将 --out 放在与任务快照相同的盘符下')
    if root.exists():
        record = tasks.unique_json(root/'交付清单.json')
        require(record['notes']==digest(notes) and record['sandbox']==args.sandbox,'请使用新交付目录')
        require({filename,analyze.BOOK,'复核记录.json','评测看板.html','飞书草稿状态.json',*frozen}
                <= {ref['path'] for ref in record['files']},'交付清单不完整')
        for ref in record['files']:
            tasks.checked(root,ref)
        require(tasks.unique_json(root/'复核记录.json')==notes,'复核记录与本轮不符')
    else:
        analyze.publish(data,notes,root,project,final=True,quiet=True,frozen=frozen,metrics=metrics)
        record = dict(notes=digest(notes),sandbox=args.sandbox,
                      files=[tasks.reference(root,p) for p in sorted(root.rglob('*')) if p.is_file()])
        dump(root/'交付清单.json',record)
    report = root/filename
    if frozen:
        for i,(name,s) in enumerate(sources.items(),1):
            s['forms'] = [root/'回收表'/f'{i}-{j}.xlsx' for j in range(1,len(s['forms'])+1)]
            require(list(map(file_hash,s['forms']))==data['form_hashes'][name],'归档人评表与原始输入不一致')
    if args.sandbox:
        assets = specialties.retain(data,sources,report,project,notes,root/'隔离资产库')
    elif data.get('readonly'):
        assets = []  # Historical or appended review must not rewrite the original task or library.
    else:
        assets = specialties.after_report(data,sources,report,project,notes,db)
    from phase5.delivery import overview_text
    result = dict(summary=overview_text(data),review=counts,assets=assets,directory=str(root),
                  feishu=tasks.unique_json(root/'飞书草稿状态.json'),sandbox=args.sandbox)
    if joint:
        result.update(status='人机报告已生成',report=str(report),total=analyze.stats(data['rows']),
                      causes=analyze.causes(data['rows'],notes))
        if not args.sandbox and not data['readonly']:
            key = 'joint-'+digest(notes)[:16]
            for task_id in args.ids:
                folder,doc = tasks.select(args.root,task_id)
                if doc.get('joint_report')!=key:
                    doc['artifacts'][key] = tasks.reference(folder,report)
                    doc['artifacts'][key+'-manifest'] = tasks.reference(folder,root/'交付清单.json')
                    for name in doc['plan']['sections']:
                        for j,path in enumerate(sources[name]['forms'],1):
                            doc['artifacts'][f'{key}-{name}-{j}'] = tasks.reference(folder,path)
                    doc['joint_report'] = key
                    tasks.save(folder,doc)
                result['revision'] = doc['revision']
    return result

