"""Inspect Phase 4 evidence, then publish a reviewed report and a filterable Excel workbook."""
import argparse
from collections import Counter, defaultdict
from html import escape
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'phase4'))
from rubric import digest, load, prepare, require, word
from calibration import excel, blind_rows, from_run, observations
from core.sheets import run_sheet_builder
from core.files import dump, file_hash
from core import specialties

BOOK = '评测结果与问题分析.xlsx'
CAUSES = ('题目','评分标准','人工判分','裁判判分','产品口径','待复核')


def collect(manifest, db, mode):
    """Keys are local aliases. All relative input paths are relative to the working directory."""
    require(isinstance(manifest, dict) and manifest, '需要至少一个 Phase 4 专项')
    runs, rows, seen, titles = {}, [], set(), set()
    for alias, spec in manifest.items():
        run, sample, form = spec['run'], spec.get('pilot'), spec['form']
        require(word(alias) and word(run) and run not in seen, '缺少专项名称或 Run 重复')
        require(mode == 'pilot' or sample is None, '试评抽样不能作为正式评测')
        require(word(form) or (mode == 'formal' and form is None), '请明确提供回收表；仅正式机评可显式填 null')
        bundle = prepare(load(spec['source']), Path(spec['anchors']), sample)
        require(spec.get('version', bundle['version']) == bundle['version'], alias+' 评分版本与清单不同')
        require(bundle['title'] not in titles, '同名专项请分开复盘，不合并重跑或多个版本')
        seen.add(run)
        titles.add(bundle['title'])
        info = dict(run=run, title=bundle['title'], version='P4-'+bundle['version'][:12])
        replies, invalid, grades = from_run(bundle, db, run, compare=True, metadata=info)
        strict = spec.get('strict', False)
        if form and replies:
            with TemporaryDirectory() as td:
                result = excel(Path(td), blind_rows(bundle['cases'], replies), Path(form),
                               title=bundle['title'], scope=bundle['scope'], version=info['version'], strict=strict)
            marks = result['marks']
            strict = strict or result['strict']
        else:
            marks = [dict(id=k) for k in replies]
        info['review'] = ('严格' if strict else '轻量') if form else '无人评'
        runs[alias] = info
        for r in observations(bundle, replies, invalid, grades, marks, strict=strict, recovered=info.get('recovered'), review=True):
            rows.append(dict(group=alias, **r))
    require(len({v['judge'] for v in runs.values()}) == 1 and
            len({m for v in runs.values() for m in v['models']}) <= 1, '模型不一致，请分开出报告')
    return dict(mode=mode, runs=runs, rows=rows)


def stats(rows):
    h = [r['human'] for r in rows if r['human'] is not None]
    j = [r['judge'] for r in rows if r['judge'] is not None]
    pairs = [(r['human'], r['judge']) for r in rows if None not in (r['human'], r['judge'])]
    agree = sum(a == b for a,b in pairs)
    both_pass = pairs.count((2,2))
    both_fail = sum(a < 2 and b < 2 for a,b in pairs)
    matrix = [[pairs.count((a,b)) for b in range(3)] for a in range(3)]
    return dict(planned=len(rows), replies=sum(bool(r['reply']) for r in rows),
                human=len(h), human_pass=h.count(2), judge=len(j), judge_pass=j.count(2),
                human_dist=[h.count(n) for n in range(3)], judge_dist=[j.count(n) for n in range(3)],
                paired=len(pairs), agree=agree, disagreements=len(pairs)-agree, binary=both_pass+both_fail,
                matrix=matrix, stricter=sum(b<a for a,b in pairs), lenient=sum(b>a for a,b in pairs),
                both_pass=both_pass, both_fail=both_fail, severe=sum(abs(a-b)==2 for a,b in pairs),
                human_only=sum(a==2 and b<2 for a,b in pairs), judge_only=sum(a<2 and b==2 for a,b in pairs),
                feedback=sum(bool(r['feedback']) for r in rows))


def grouped(rows, key):
    groups = defaultdict(list)
    for r in rows:
        groups[key(r)].append(r)
    return {k:stats(g) for k,g in groups.items()}


def kind(r):
    a, b = r['human'], r['judge']
    if r.get('machine_only'):
        if r['reply_issue']=='本轮不执行':
            return '本轮不执行'
        if r['reply_issue']=='未执行或未核回':
            return '待核回'
        return '执行异常' if b is None else ('正常对照' if b==2 else '机评未达标')
    if None in (a,b):
        return '单方未达标' if a in (0,1) or b in (0,1) else '未配对'
    if a != b:
        return '评分分歧'
    return '产品问题候选' if a < 2 else '正常对照'


def inspect(data, show_all=False):
    """Only send case evidence to the local operator, not to any model API."""
    rows, runs = data['rows'], data['runs']
    controls, evidence = set(), []
    for r in rows:
        group, label = r['group'], kind(r)
        if label in ('待核回','本轮不执行') and not show_all:
            continue
        if label == '正常对照':
            if group in controls and not (show_all or r['feedback'] or r['warning']):
                continue
            controls.add(group)
        evidence.append(dict(kind=label, **{k:v for k,v in r.items() if v != ''}))
    return dict(snapshot=digest(data), mode=data['mode'], runs=runs, total=stats(rows),
                groups=grouped(rows, lambda r:r['group']),
                dimensions={g:grouped([r for r in rows if r['group']==g], lambda r:r['scale']['子维度'])
                            for g in runs}, evidence=evidence)


def clean(text):
    """Treat source text, including workbook feedback, as inert Markdown data."""
    s = escape(' '.join(str(text).splitlines()), quote=False)
    return re.sub(r'([\\|*\x60\[\]~]|(?<!\w)_|_(?!\w))', r'\\\1', s)


def ratio(a, b, percent=False):
    if not b:
        return '—'
    return f'{a}/{b}' + (f'（{a/b:.1%}）' if percent else '')


def table_line(name, s):
    def frac(a,b):
        return ratio(s[a],s[b])
    return '| '+' | '.join([clean(name),frac('paired','planned'),frac('human_pass','human'),
                            frac('judge_pass','judge'),frac('agree','paired'),frac('binary','paired'),
                            str(s['human_only']) if s['paired'] else '—',
                            str(s['judge_only']) if s['paired'] else '—'])+' |'


def cases(rows, notes):
    lookup = {(r['group'],r['id']):r for r in rows}
    seen, lines = set(), []
    for item in notes:
        key = item['group'], item['id']
        require(key in lookup and key not in seen, '未知或重复案例：'+str(key))
        seen.add(key)
        r = lookup[key]
        label = kind(r)
        if 'cause' in item:
            require(label=='评分分歧' and item['cause'] in CAUSES,'仅评分分歧可填写约定的归因类别')
        require(label not in ('未配对','执行异常','待核回','本轮不执行') and word(item['quote']) and item['quote'] in r['reply'],
                r['id']+' 无可用判分或引文不是连续回复原文')
        require(all(word(item[k]) for k in ('title','why','fix')), '案例需要表现、分析和建议')
        grades = ' / '.join('—' if n is None else str(n) for n in (r['human'],r['judge']))
        if r.get('machine_only'):
            require(item.get('target') in ('产品','题目','评分规则','裁判争议','待复核')
                    or (item.get('target')=='正常对照' and r['judge']==2), '请注明案例归因对象')
            if r['judge']==2 and item['target'] in ('题目','评分规则','待复核','裁判争议'):
                label='满分待复核'
            heading = f"{item['target']} · 机评 {r['judge']} 分"
        else:
            heading = '人 / 机：'+grades
            if label=='正常对照' and item.get('target') not in (None,'正常对照'):
                label = '满分待复核'
            if item.get('target'):
                heading += ' · 问题归因：'+clean(item['target'])
            if label=='评分分歧':
                heading += ' · 分歧原因：'+item.get('cause','待复核')
        lines += [f"**{label}｜{clean(item['title'])}**　{heading}", '',
                  f"> {clean(item['quote'])}", '',
                  f"{clean(item['why'])} **建议**：{clean(item['fix'])}",
                  f"（{clean(r['group'])} · {clean(r['scale']['子维度'])} · {clean(r['id'])}）", '']
        for key, label in [('audit','原判复核'),('ideal','参考回复（非原答）'),('retest','复测')]:
            if item.get(key):
                lines += [f"**{label}**：{clean(item[key])}",'']
    needed = {kind(r) for r in rows} & {'评分分歧','产品问题候选','单方未达标','机评未达标'}
    require(needed <= {kind(lookup[k]) for k in seen}, '请为每种未达标或分歧类型至少选一个案例')
    return lines


def causes(rows, notes):
    by_id = {(c['group'],c['id']):c.get('cause','待复核') for c in notes['cases']}
    return Counter(by_id.get((r['group'],r['id']),'待复核') for r in rows if kind(r)=='评分分歧')


def calibration_lines(s, counts):
    n = s['paired']
    matrix = s['matrix']
    dist = list(map(sum,matrix))
    pos,neg = dist[2],sum(dist[:2])
    lines = ['', '| 人评 / 机评 | 0 分 | 1 分 | 2 分 | 合计 |','|---|---:|---:|---:|---:|']
    for i,row in enumerate(matrix):
        lines.append('| '+str(i)+' 分 | '+' | '.join(map(str,[*row,dist[i]]))+' |')
    lines += ['| 合计 | '+' | '.join(map(str,[*map(sum,zip(*matrix)),n]))+' |','',
              '机评偏严（低于人工）'+ratio(s['stricter'],n,True)+'，偏松（高于人工）'+ratio(s['lenient'],n,True)+'。方向不等于责任。','',
              '以人工为参照：人工达标被误判未达标 '+ratio(s['human_only'],pos,True)
              +'；人工未达标被漏判 '+ratio(s['judge_only'],neg,True)+'。','',
              f'配对中人工未达标 {neg} 条。']
    if not dist[0]:
        lines.append('配对中人工无 0 分，无法验证明显错误的识别能力。')
    if max(dist)>n/2:
        lines.append(f'样本偏向人工 {dist.index(max(dist))} 分。始终猜该档的一致率为 '+ratio(max(dist),n,True)
                     +'，仅作本批分布参照，不据此推断裁判泛化能力。')
    if counts:
        lines += ['', '**分歧归因假设（非仲裁，不改原分）**：'+'；'.join(f'{k} {counts[k]} 条' for k in CAUSES if counts[k])+'。']
    return lines


def names_for(runs, project):
    names = {g:v['title'].removeprefix(project+' ').removesuffix('专项') or v['title'] for g,v in runs.items()}
    if len({name.casefold() for name in names.values()}) != len(names):
        names = {g:v['title'] for g,v in runs.items()}
    require(len({name.casefold() for name in names.values()})==len(names), '专项名仅大小写不同，须分开分析')
    return names


def validate_notes(data, notes):
    """Shared publication gate, including every example's exact supporting quote."""
    require(notes['snapshot']==digest(data), '数据或模式已变化，重新检查后再写分析')
    require(word(notes['decision']) and isinstance(notes['actions'],list) and notes['actions']
            and all(map(word,notes['actions'])), '请提供核心结论和下一步计划')
    require(set(notes['findings'])==set(data['runs']) and all(map(word,notes['findings'].values())), '请逐专项写明发现或局限')
    if 'calibration_actions' in notes:
        require(isinstance(notes['calibration_actions'],list) and all(map(word,notes['calibration_actions'])),
                '评测体系优化请填写行动数组')
    return cases(data['rows'],notes['cases'])


def render(data, notes, project, detail_link='', *, workbook=False):
    examples = validate_notes(data, notes)
    if data['mode']=='machine':
        from phase5.machine import render_machine
        return render_machine(data,notes,project,examples,workbook)
    from phase5 import h2
    if h2.enabled(data):
        return h2.markdown(workbook_inputs(data,notes,project),data['runs'],detail_link,workbook)
    runs, rows = data['runs'], data['rows']
    total = stats(rows)
    paired = total['paired']
    pilot = data['mode']=='pilot'
    title = '专项试评报告' if pilot else '专项评测报告'
    models = sorted({m for v in runs.values() for m in v['models']})
    judge = next(iter(runs.values()))['judge']
    lines = [f'# {clean(project)}｜{title}', '', '## 01　核心结论', '', '**'+clean(notes['decision'])+'**', '',
             '人工达标 '+ratio(total['human_pass'],total['human'],True)+' · 机评达标 '+ratio(total['judge_pass'],total['judge'],True)
             +' · 等级一致 '+ratio(total['agree'],paired,True)+' · 达标判定一致 '+ratio(total['binary'],paired,True)+'。', '',
             '## 02　评测概况', '',
             f"计划 {total['planned']} 条，取得有效回复 {total['replies']} 条。有效人评 {total['human']} 条、机评 {total['judge']} 条，同文配对 {paired} 条。",
             f"回复模型：{clean('、'.join(models) or '未记录')}；裁判：{clean(judge)}。固定对话，末轮直跑，每题一轮机评。", '']
    if notes.get('scope'):
        lines += [clean(notes['scope']), '']
    lines += ['仅 2 分达标。两侧通过率各用本侧有效数，一致率只看有效配对；— 表示无有效样本。',
              '本轮用于校准，不代表整体产品能力。' if pilot else '本轮只反映所测场景，未设验收线时不作放行判断。', '']
    if detail_link:
        lines += ['[查看第四阶段逐题原文与判分依据]('+detail_link+')', '']
    if workbook:
        lines += ['[打开 Excel 查看评测概览、逐题明细与问题管理]('+quote(BOOK)+')', '']
    issues = [f"{clean(r['group'])} · {clean(r['id'])}：{'；'.join(map(clean,problems))}"
              for r in rows if (problems:=[r[k] for k in ('reply_issue','human_issue','judge_issue','warning')
                                           if r[k] and not (k=='human_issue' and runs[r['group']]['review']=='无人评')])]
    if issues:
        lines += [f"**排除或提醒（{len(issues)} 条）**：选填证据不符只提醒，缺失和不可评不按 0 分处理。", '']
        lines += ['- '+v for v in issues[:5]] + (['- 其余按对应 Run 核对。'] if len(issues)>5 else []) + ['']
    lines += ['## 03　各维度表现', '',
              '| 专项 | 配对 / 计划 | 人工达标 | 机评达标 | 等级一致 | 达标一致 | 仅人工达标 | 仅机评达标 |',
              '|---|---:|---:|---:|---:|---:|---:|---:|']
    names = names_for(runs,project)
    for key,s in grouped(rows, lambda r:r['group']).items():
        lines.append(table_line(names[key],s))
    if len(runs)>1:
        lines.append(table_line('合计',total))
    lines += [''] + ['- **'+clean(names[g])+'**：'+clean(notes['findings'][g]) for g in runs]
    lines += ['', '## 04　人机一致性分析', '']
    if paired:
        fail, missed = total['both_fail'],total['judge_only']
        lines += [f"双方均达标 {total['both_pass']} 条，均未达标 {fail} 条。等级分歧 {total['disagreements']} 条，其中 0 ↔ 2 冲突 {total['severe']} 条。", '',
                  '以本次人工盲评为参照，未达标识别率为 '+ratio(fail,fail+missed,True)+'。'
                  if fail+missed else '配对中没有人工未达标样本，无法验证裁判能否识别问题。']
        lines += calibration_lines(total,causes(rows,notes))
    else:
        lines.append('无有效配对，无法评估人机一致性。单侧判分不是双方共识。')
    if notes.get('calibration'):
        lines += ['',clean(notes['calibration'])]
    lines += ['', '## 05　典型案例与评测反馈', '']
    if notes.get('review_summary'):
        lines += [clean(notes['review_summary']),'']
    lines += examples or ['没有可展示的典型案例。','']
    feedback = [r for r in rows if r['feedback']]
    if feedback:
        lines += [f"**人工反馈（{len(feedback)} 条，独立于评分）**", '']
        lines += [f"- {clean(r['group'])} · {clean(r['id'])}：{clean(r['feedback'])}" for r in feedback[:5]]
        if len(feedback)>5:
            lines.append('其余反馈见原表。')
        lines.append('')
    else:
        lines += ['未收到独立填写的评测反馈；评分理由不计作反馈。','']
    lines += ['## 06　优化建议与下一步计划','']
    lines += [f'{i}. '+clean(v) for i,v in enumerate(notes['actions'],1)]
    lines += ['', '---', '', '**复核索引**（专项 · 人评模式 · 评分版本 · Run）', '']
    lines += [f"- {clean(g)} · {v['review']} · {v['version']} · {clean(v['run'])}" for g,v in runs.items()]
    return '\n'.join(lines)+'\n'


def workbook_inputs(data, notes, project):
    """Keep the full queue, not just the examples chosen for the narrative."""
    by_case = {(c['group'],c['id']):c for c in notes['cases']}
    runs, rows = data['runs'], data['rows']
    names = names_for(runs,project)
    records = []
    for i,r in enumerate(rows,1):
        g = r['group']
        item = by_case.get((g,r['id']), {})
        records.append(dict(r, code=f'Q{i:03}', name=names[g], kind=kind(r),
                            version=runs[g]['version'], run=r.get('run',runs[g]['run']), analysis=item))
    groups = grouped(rows,lambda r:r['group'])
    view = dict(project=project, mode=data['mode'], decision=notes['decision'],
                groups=[dict(name=names[g], **s) for g,s in groups.items()],
                total=stats(rows), records=records, judge=next(iter(runs.values()))['judge'],
                causes=causes(rows,notes),
                model=next((m for v in runs.values() for m in v['models']), '未记录'),
                dates=sorted({v['started'][:10] for v in runs.values() if isinstance(v.get('started'),str)}))
    from phase5 import h2
    if h2.enabled(data):
        view['h2'] = h2.outline(view,notes)
    return view


def publish(data, notes, out, project, detail=None, *, workbook=True, quiet=False, final=False, frozen=None,metrics=None):
    require(not out.exists(), '请使用不存在的新版本目录')
    if detail:
        require(detail.is_file() and detail.suffix.lower()=='.md', '请提供已有的逐题明细 Markdown')
    link = quote(Path(os.path.relpath(detail.resolve(),out.resolve())).as_posix()) if detail else ''
    doc = render(data,notes,project,link,workbook=workbook)
    filename = '专项试评报告.md' if data['mode']=='pilot' else '专项评测报告.md'
    out.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=out.parent) as td:
        folder = Path(td)/'deliver'
        folder.mkdir()
        (folder/filename).write_text(doc, encoding='utf-8')
        if workbook:
            dump(Path(td)/'analysis.json',workbook_inputs(data,notes,project))
            staged = Path(td)/BOOK
            run_sheet_builder(Path(td),Path(__file__).with_name('workbook.mjs'),str(staged),
                              quiet=quiet or data['mode']=='machine')
            require(staged.is_file(), '未生成工作簿')
            staged.rename(folder/BOOK)
        if final:
            for name,(src,h) in (frozen or {}).items():
                dest = folder/name
                require(dest.parent==folder/'回收表','回收目录不符')
                dest.parent.mkdir(exist_ok=True)
                dest.write_bytes(src.read_bytes())
                require(file_hash(dest)==h,'回收表已变更，请重新核对')
            from phase5.delivery import views
            views(folder,data,notes,project,metrics)
        folder.rename(out)
    return out/filename


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('--db', type=Path, required=True)
    parser.add_argument('--mode', choices=('pilot','formal'), default='pilot')
    parser.add_argument('--all', action='store_true', help='查阅全部原文，默认只展示异常、待分析题和每专项一个正常对照')
    parser.add_argument('--notes', type=Path, help='Codex 根据本轮证据撰写的分析')
    parser.add_argument('--out', type=Path)
    parser.add_argument('--project', default='Agent')
    parser.add_argument('--detail', type=Path)
    parser.add_argument('--markdown-only',action='store_true',help='只交付 Markdown，不生成 Excel')
    args = parser.parse_args()
    require(bool(args.notes)==bool(args.out), '先查阅证据，再同时指定 --notes 与 --out')
    manifest = load(args.manifest)
    data = collect(manifest, args.db, args.mode)
    if args.out:
        notes = load(args.notes)
        report = publish(data,notes,args.out,args.project,args.detail,workbook=not args.markdown_only)
        print('已生成：',report)
        for result in specialties.after_report(data,manifest,report,args.project,notes,args.db):
            print('专项沉淀：',json.dumps(result,ensure_ascii=False))
        if not args.markdown_only:
            print('已生成：',args.out/BOOK)
    else:
        print(json.dumps(inspect(data,args.all),ensure_ascii=False))


if __name__=='__main__':
    try:
        main()
    except (ValueError, TypeError, KeyError, AttributeError, OSError, sqlite3.Error, subprocess.CalledProcessError) as e:
        sys.exit('停止：'+str(e))
