"""Offline reviews and the optional blind handoff. Only a planned report records delivery."""
from pathlib import Path
from tempfile import TemporaryDirectory

from calibration import apply_marks, blind_rows, excel, from_run
from core.files import digest, require
from core.tasks import checked, unique_json
from phase4.run import form_name
from phase5 import analyze, machine
from recovery import use_citation
from task_io import rebuild, verify


def form_version(part,rid):
    return 'P4-'+part['version'][:12]+' / B-'+digest(rid)[:10]


def form_paths(folder, plan, directory):
    """Resolve once for reading, hashing and archiving. Preserve older split handoffs."""
    paths = {}
    for group,s in plan['sections'].items():
        if directory is None:
            ref = s.get('history',{}).get('form')
            require(ref,group+' 无冻结人评，请先用 joint 导出并回收盲评表')
            paths[group] = [checked(folder,ref)]
            continue
        combined = directory/form_name(dict(title=group),True)
        if combined.is_file():
            paths[group] = [combined]
        else:
            legacy = [directory/(tag+'.xlsx') for tag in s['batches']]
            require(all(p.is_file() and p.parent==directory for p in legacy),
                    group+' 盲评表缺失，请核对原目录和文件名：'+combined.name)
            paths[group] = legacy
    return paths


def form_content(doc, parts, tags, replies):
    """Bind the ordered batch membership and every Run, retaining single-Run versions."""
    part = parts[tags[0]]
    cases = [c for tag in tags for c in parts[tag]['cases']]
    bindings = [(tag,doc['progress'][tag]['runs'][0],
                 [c['metadata']['case_id'] for c in parts[tag]['cases']]) for tag in tags]
    version = form_version(part,bindings[0][1] if len(tags)==1 else bindings)
    return blind_rows(cases,replies), dict(title=part['title'],scope=part['scope'],version=version)


def export_blind(folder, doc, parts, out):
    require(out and not out.exists(), '导出盲评请指定不存在的 --out 目录')
    out.parent.mkdir(parents=True,exist_ok=True)
    files = {}
    with TemporaryDirectory(dir=out.parent) as tmp:
        stage = Path(tmp)/'forms'
        stage.mkdir()
        for group,s in doc['plan']['sections'].items():
            tags = list(s['batches'])
            replies = {}
            for tag in tags:
                rid = doc['progress'][tag]['runs'][0]
                batch,_,_ = from_run(parts[tag],folder/doc['database'],rid,compare=False)
                replies.update(batch)
            if not replies:
                continue
            rows,options = form_content(doc,parts,tags,replies)
            name = form_name(dict(title=group),True)
            require(not (stage/name).exists(),'专项文件名重复：'+name)
            with TemporaryDirectory(dir=tmp) as td:
                excel(Path(td),rows,quiet=True,**options)
                (Path(td)/'人工盲评表.xlsx').rename(stage/name)
                files[name] = dict(title=options['title'],items=len(rows))
        require(files,'没有可盲评的有效回复')
        stage.rename(out)
    return dict(status='等待人工盲评',directory=str(out),files=files)


def paired(folder, doc, parts, forms, *, paths=None):
    evidence = {}
    verify(doc,folder,evidence=evidence)
    runs,rows = {},[]
    plan = doc['plan']
    if paths is None:
        paths = form_paths(folder,plan,forms)
    for group,s in plan['sections'].items():
        history = s.get('history',{})
        ids,levels,models = [],set(),set()
        files = paths[group]
        chunks = [list(s['batches'])] if len(files)==1 else [[tag] for tag in s['batches']]
        for form,tags in zip(files,chunks,strict=True):
            # Keep references to the verified rows so marks join by ID without losing Run provenance.
            selected = [r for tag in tags for r in evidence[doc['progress'][tag]['runs'][0]]]
            replies = {r['id']:r['reply'] for r in selected if r['reply']}
            if not replies:
                continue
            expected,options = form_content(doc,parts,tags,replies)
            if forms is None:
                options['version'] = s['display']
            strict = history.get('strict',False)
            with TemporaryDirectory() as td:
                result = excel(Path(td),expected,form,strict=strict,quiet=True,**options)
            strict = strict or result['strict']
            apply_marks(selected,result['marks'],strict=strict)
            levels.add('严格' if strict else '轻量')
            missing = [r['id'] for r in selected if r['human_issue']=='人工未评']
            require(not missing,group+' 仍有空白评分，请填等级或明确标为不可评：'+'、'.join(missing))
        for tag in s['batches']:
            entry,part = doc['progress'][tag],parts[tag]
            rid = entry['runs'][0]
            ids.append(rid)
            models.update(entry['actual']['models'])
            batch = evidence[rid]
            for r in batch:
                use_citation(r)  # only after original run hashes have been verified
                rows.append(dict(r,group=group,run=rid,tag=tag))
        runs[group] = dict(run=' / '.join(ids),title=part['title'],version=s['display'],
                           review=' / '.join(sorted(levels)) or '无有效回复',models=sorted(models),
                           started=doc['progress'][next(iter(s['batches']))]['started'],judge=entry['actual']['judge'])
        if (plan.get('scope') or {}).get('adapter'):
            runs[group]['adapter'] = plan['scope']['adapter']
    pilot = any(s['pilot'] for s in plan['sections'].values())
    return dict(mode='pilot' if pilot else 'formal',runs=runs,rows=rows,task=plan['id'],
                plan_hash=doc['plan_hash'],review='joint' if forms else 'calibration')


def draft(data):
    """No semantic verdict without reviewed evidence. Include every unresolved item."""
    cases = []
    for r in data['rows']:
        label = analyze.kind(r)
        if label in ('正常对照','未配对'):
            continue
        item = dict(group=r['group'],id=r['id'],title=r['scale']['观察点'],quote=r['reply'][:160],
                    why='待复核：'+label+'。',fix='对照末轮和逐题判据复查，保留双方原分。')
        if label=='评分分歧':
            item['cause'] = '待复核'
        cases.append(item)
    groups = analyze.grouped(data['rows'],lambda r:r['group'])
    return dict(snapshot=digest(data),cases=cases,decision='本次仅核对原回复与判分，不据此决定上线。',
                findings={g:'等级一致 '+analyze.ratio(s['agree'],s['paired'],True) for g,s in groups.items()},
                actions=['先核查无效记录和 0 ↔ 2 冲突，再复核相邻分档。共同未达标单列跟进。'])


def handoff(folder,doc,forms=None,notes_path=None,workbook=True):
    """Stop at editable forms until explicitly collected. Never submit a run here."""
    plan = doc['plan']
    require(plan['human']=='planned' and plan['kind'] in ('new','retest') and doc['stage']=='verified',
            '联合评测须先核回全卷；暂不展示机评、不自动补跑')
    parts,_ = rebuild(folder,plan)
    dest = folder/'deliverables'
    if forms is None:
        require(not notes_path,'先指定 --forms 回收盲评表')
        last = doc.get('joint_report')
        if last:
            return dict(status='人机报告已生成',report=str(checked(folder,doc['artifacts'][last])))
        out = dest/'人工盲评'
        if not out.exists():
            return export_blind(folder,doc,parts,out)
        paths = form_paths(folder,plan,out)
        return dict(status='等待人工盲评',directory=str(out),
                    files={p.name:dict(title=group) for group,files in paths.items() for p in files})

    # Compatibility alias: a filled sheet unlocks evidence, not an automatic verdict.
    from argparse import Namespace
    from phase5.finish import finish
    require(workbook or not notes_path,'正式交付统一生成全套报告，不使用 --markdown-only')
    return finish(Namespace(root=folder.parent,ids=[plan['id']],forms=[forms],
                            notes=notes_path,out=None,sandbox=False))


def review(folder,doc,args):
    require(args.mode=='joint' or not args.forms,'只有 joint 接收外部盲评表，校准不得替换冻结人评')
    require(not args.notes or args.out,'发布分析请指定 --out')
    if args.mode=='machine':
        data = machine.collect_task(folder,doc)
    else:
        plan = doc['plan']
        require(plan['protocol']=='phase4','旧双维协议请使用历史复盘入口')
        parts,_ = rebuild(folder,plan)
        require(all(doc['progress'].get(t,{}).get('state')=='verified' for t in parts),
                '只读复盘需要全部批次已核验，先核回原任务')
        if args.mode=='joint' and not args.forms:
            require(not args.notes and not args.markdown_only,'盲评前不出报告')
            return export_blind(folder,doc,parts,args.out)
        data = paired(folder,doc,parts,args.forms)
    if not args.out:
        view = analyze.inspect(data)
        if args.mode!='machine':
            view['notes_template'] = draft(data)
        return view
    notes = unique_json(args.notes) if args.notes else (
        machine.automatic_notes(data) if args.mode=='machine' else draft(data))
    report = analyze.publish(data,notes,args.out,doc['plan']['project'],workbook=not args.markdown_only,quiet=True)
    return dict(mode=args.mode,report=str(report),total=analyze.stats(data['rows']),causes=analyze.causes(data['rows'],notes))
