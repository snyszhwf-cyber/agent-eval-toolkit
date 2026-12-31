"""Local specialty sidecars. Never publish, overwrite a baseline or persist model replies."""
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from .files import digest, dump, load, require
from .tasks import reference, checked

HOME = Path(__file__).resolve().parents[2]
ASSETS = HOME/'评测资产库'
DATABASE = HOME.parent/'cortex-eval/.cortex-eval/db/cortex-eval.sqlite3'


def ability_key(name):
    s = re.sub(r'^(?:loona\s*|\d+[_、. -]+)', '', name.strip().casefold())
    s = re.sub(r'[-_ ]+v\d+(?:\.\d+)*$', '', s)
    return re.sub(r'(专项|能力|基准|评测|测试)+$', '', s).strip()


def catalog(assets, stamp, skipped):
    """Sidecars are references, not an alternative writable copy of the general pool."""
    dest = assets/'专项沉淀'
    records = []
    disputed = set()
    for path in sorted(dest.glob('*.json')):
        try:
            entry = load(path)
            require(digest(entry)==path.stem and entry['schema']=='specialty.v1'
                    and entry['library_hash']==stamp and entry['project'].casefold()=='loona','记录或版本不符')
            if entry['status'] not in ('候选','部分候选'):
                continue
            for field in ('report','anchors','prompt','form'):
                if field in entry:
                    checked(dest,entry[field])
            for ref in entry.get('forms',[]):
                checked(dest,ref)
            source = load(checked(dest,entry['source']))
            require(source['library_hash']==stamp and digest(source['cases'])==source['cases_hash'],'原卷变动')
            identity = (entry['ability'],entry['run'],entry['version'])
            disputed.update((identity,k) for k in entry['review'])
            records.append((identity,entry,source,path.stem))
        except (ValueError,TypeError,KeyError,OSError,AttributeError):
            skipped.append(path.name)
    for identity,entry,source,key in records:
        ids = set(entry['items'])
        cases = [c for c in source['cases'] if c['case_id'] in ids and (identity,c['case_id']) not in disputed]
        if cases:
            yield entry['ability'],key,cases,set(entry.get('validated',[])),entry['status']


def retain(data, sources, report, project, notes, assets):
    """Called after validated report generation. One immutable local record per specialty."""
    incomplete = data.get('stage') in ('blocked','partial','confirmed','awaiting_remaining') and data['mode']=='machine'
    if project.casefold()!='loona' or (not incomplete and (data.get('stage','verified')!='verified' or data.get('pending'))):
        return []
    from rubric import prepare, scale
    dest = assets/'专项沉淀'
    cases = {(x['group'],x['id']):x for x in notes.get('cases',[])}
    results = []
    for name,info in data['runs'].items():
        partial = incomplete and name not in data.get('complete_groups',[])
        rows = [r for r in data['rows'] if r['group']==name]
        spec = sources[name]
        has_form = bool(spec.get('form') or spec.get('forms'))
        pack = load(spec['source'])
        if not rows or not info.get('run'):
            continue
        if partial:
            if info.get('retention') not in ('试评观察','部分候选') or (
                    data.get('pending') and info['retention']!='试评观察'):
                continue
        elif any(r['judge'] is None or r['reply_issue'] for r in rows):
            continue
        pilot = spec.get('pilot')
        trial = bool(data['mode']=='pilot' or pilot or data.get('sample') or info.get('retention')=='试评观察')
        bundle = prepare(pack,Path(spec['anchors']),pilot)
        original = {c['case_id']:c for c in pack['cases']}
        rules = {c['metadata']['case_id']:scale(c) for c in bundle['cases']}
        require(len(rows)==len(rules) and {r['id'] for r in rows}==rules.keys(),'专项沉淀题单不完整')
        require(info['version']=='P4-'+bundle['version'][:12],'专项沉淀量表版本不符')
        ability = ability_key((pack.get('card') or {}).get('name') or pack['plan']['title'])
        require(ability,'专项名称为空')
        items, review, regression, validated = [],[],[],[]
        missing, invalid = [], []
        human = 0
        for r in rows:
            k = r['id']
            c = original[k]
            require(r['conversation']==c['request_body']['conversation'] and r['scale']==rules[k],
                    '专项沉淀与题面或判据不符：'+k)
            human += int(r['human'] is not None)
            if r['judge'] is None or r['reply_issue']:
                (invalid if r.get('run') else missing).append(k)
                continue
            case = cases.get((name,k),{})
            # A low score alone never establishes a regression case.
            unresolved = r['judge']<2 and (
                case.get('target')!='产品' or not all(isinstance(case.get(f),str) and case[f].strip()
                    for f in ('audit','ideal','retest')))
            if (unresolved or r['human'] not in (None,r['judge']) or r['warning'] or r['feedback'] or r.get('recovery') or r.get('citation')
                or (has_form and r['human'] is None)
                or case.get('target') in ('题目','评分规则','裁判争议','待复核')):
                review.append(k)
                continue
            if not trial and r['judge']<2:
                regression.append(k)
            if not trial and has_form and r['human']==r['judge']:
                validated.append(k)
            items.append(k)
        # References retain the frozen input/rubric without copying a second conversational dataset.
        status = '试评观察' if trial else '部分候选' if partial else '候选'
        entry = dict(schema='specialty.v1',ability=ability,project=project,status=status,
                     library_hash=pack['library_hash'],scope=bundle['scope'],version=bundle['version'],
                     run=info['run'],models=info.get('models',[]),judge=info.get('judge'),
                     planned=len(rows),paired=human,items=items,review=review,regression=regression,
                     validated=validated,
                     source=reference(dest,spec['source']),anchors=reference(dest,spec['anchors']),
                     report=reference(dest,report),prompt_hash=digest(bundle['prompt']['definition']))
        if partial:
            repaired = [r['id'] for r in rows if r.get('supplement')]
            if info.get('judge_gaps'):
                require(not trial and not missing and len(info['judge_gaps'])==2
                        and sorted(invalid+repaired)==info['judge_gaps'],'双题补评与原始缺口不符')
                entry.update(supplements=info.get('supplements',{}),repaired=repaired)
            else:
                require(len(invalid)+len(repaired)==1 and (trial or not missing),'部分专项缺口与完成批次不符')
            if info.get('supplement'):
                entry.update(supplement=info['supplement'],repaired=repaired)
            entry.update(invalid=invalid,pending=missing)
        if spec.get('prompt'):
            require(load(spec['prompt'])==bundle['prompt'],'专项裁判提示词版本不符')
            entry['prompt']=reference(dest,spec['prompt'])
        else:
            entry['prompt_definition']=bundle['prompt']['definition']
        if spec.get('form'):
            entry['form']=reference(dest,spec['form'])
        if spec.get('forms'):
            entry['forms']=[reference(dest,p) for p in spec['forms']]
        dest.mkdir(exist_ok=True,parents=True)
        file = dest/(digest(entry)+'.json')
        if not file.exists():
            with TemporaryDirectory(dir=dest) as tmp:
                stage = Path(tmp)/file.name
                dump(stage,entry)
                try:
                    stage.rename(file)
                except FileExistsError:
                    pass
        require(load(file)==entry,'专项记录冲突')
        results.append(dict(ability=ability,status=status,candidates=0 if trial else len(items),
                            validated=len(validated),review=len(review),regression=len(regression),invalid=len(invalid),
                            pending=len(missing),file=str(file)))
    return results


def after_report(data,sources,report,project,notes,db):
    """Do not mix isolated tests or other projects into the local library."""
    if not db or Path(db).resolve()!=DATABASE.resolve():
        return []
    try:
        return retain(data,sources,report,project,notes,ASSETS)
    except (KeyError,ValueError,TypeError,AttributeError,OSError) as exc:
        return [{'error':'报告已保留；专项沉淀未完成：'+str(exc)}]
