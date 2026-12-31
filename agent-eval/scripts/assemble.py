"""Phase 3: assemble a review draft from a verified case pool, without model calls."""
import argparse
from collections import Counter
from copy import deepcopy
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import unicodedata

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.files import digest, dump, index, load, require
from core.sheets import run_sheet_builder
from pool import read_library
from quota import choose, CoverageGap
import sourcing


def words(value):
    return isinstance(value, str) and bool(value.strip())


def normalized(cv):
    return tuple(re.sub(r'[\W_]+', '', unicodedata.normalize('NFKC', m['text']).casefold())
                 or m['text'].strip() for m in cv)


def dialogue(lines, key):
    require(isinstance(lines, list) and len(lines) % 2 and all(words(s) for s in lines),
            key + ' 需要按用户、助手交替填写非空原话，以用户结束')
    return [{'role': 'assistant' if i % 2 else 'user', 'text': s} for i, s in enumerate(lines)]


def candidates(root, plan, groups, library=None):
    pool, probes, views = library or read_library(root)
    reserved = load(root / '05_预留/预留清单.json')
    blocked = {x['input_hash'] for x in reserved}
    occupied = {normalized(x['conversation']) for x in pool.values()}
    sources = index(load(root / '01_来源与候选/来源清单.json'), lambda r: r['code'])
    for tag, g in groups.items():
        if 'view' in g:
            require(g['view'] in views, tag + ' 未知专项视图')
    changes = plan.get('edits', {})
    require(changes.keys() <= pool.keys(), '修改对象必须是已入池 ID')
    for key, edit in changes.items():
        require(edit.keys() <= {'tag', 'expected', 'lines'} and words(edit.get('expected'))
                and edit.get('tag') in groups, key + ' 修改需指定本次考点标签和逐题预期')
        if 'lines' in edit:
            cv = dialogue(edit['lines'], key)
            require(digest(cv) not in blocked and normalized(cv) not in occupied,
                    key + ' 修改内容与预留或原池重复')
            occupied.add(normalized(cv))
            pool[key] = dict(pool[key], conversation=cv, turns=(len(cv)+1)//2,
                             origin=pool[key]['origin'] + ' · 本次改写', parent_hash=pool[key]['input_hash'])
        probes[key] = {'extra': {edit['tag']: edit['expected']}, 'primary': probes[key].get('primary')}
    # New, task-local originals only. External material must use the library's source checks.
    sources['DRAFT'] = {'code': 'DRAFT', 'name': 'AI 定向编写', 'note': '本次新编，未入通用池。'}
    sources['SPECIAL'] = {'code':'SPECIAL','name':'历史专项候选','note':'本轮重新复筛，不是已冻结基准。'}
    for row in plan.get('add', []):
        key = row['id']
        require(re.fullmatch(r'AI-[A-Za-z0-9_-]+', key) and key not in pool
                and key not in {x['id'] for x in reserved}, '新编 ID 无效或重复：' + key)
        require(set(row) == {'id', 'lines', 'story', 'scene', 'tag', 'expected'}
                and row['tag'] in groups and all(words(row[x]) for x in ('story', 'scene', 'expected')),
                key + ' 新编题须有故事族、场景、考点和预期，仅限 AI 原创')
        cv = dialogue(row['lines'], key)
        require(digest(cv) not in blocked and normalized(cv) not in occupied, key + ' 与预留或原池重复')
        occupied.add(normalized(cv))
        pool[key] = dict(id=key, source='DRAFT', origin='AI 定向编写', locator=key, scene=row['scene'],
                         story=row['story'], turns=(len(cv)+1)//2, conversation=cv)
        probes[key] = {'extra': {row['tag']: row['expected']}}
    return pool, probes, views, sources


def expectation(probe, tag):
    if 'extra' in probe:
        return probe['extra'].get(tag)
    if tag == '共情':
        return '；'.join(probe.get('empathy', {}).values())
    if tag == '自然口语化':
        return probe.get('natural')
    return None


def screen(root, plan, pool, card_path=None):
    """Codex reads the card and assesses fit. Only verify the recorded evidence here."""
    if 'card' not in plan:
        require('checks' not in plan, '复筛记录须绑定能力定义卡')
        return None
    name = plan['card']
    require(words(name) and re.fullmatch(r'[\w-]+', name), '能力卡名无效')
    path = card_path or root.parent.parent / '能力定义卡' / (name + '.md')
    require(path.is_file(), '找不到能力定义卡：' + name)
    checks = plan.get('checks')
    require(isinstance(checks, dict) and checks and checks.keys() <= pool.keys(),
            '能力卡组卷须提供逐题复筛记录，且编号必须存在')
    for key, check in checks.items():
        require(set(check) == {'cue', 'miss', 'level'} and words(check['cue']) and words(check['miss'])
                and check['level'] in ('基础', '进阶', '挑战'), key + ' 缺少题面证据、典型错误或预估难度')
        require(any(check['cue'] in m['text'] for m in pool[key]['conversation']),
                key + ' 复筛证据不在对话中，请重新核对')
    content = path.read_text(encoding='utf-8-sig')
    require(content.startswith('# ' + name + '\n'), '能力定义卡与标题不匹配')
    return dict(name=name, hash=digest(content), reviewed=len(checks))


def revision_order(rows, prior):
    """Fill vacated slots, not a fresh alphabetical sort of the whole paper."""
    current = {c['case_id']:c for c in rows}
    new = iter(c for c in rows if c['case_id'] not in prior)
    ordered = [current[k] if k in current else next(new, None) for k in prior]
    return [c for c in ordered if c is not None] + list(new)


def build(root, plan, previous=None, *, card_path=None, record=None, frozen=None):
    require(set(plan) <= {'title', 'scope', 'total', 'min_turns', 'groups', 'keep', 'exclude',
                          'add', 'edits', 'notes', 'card', 'checks'}, '组卷草稿存在未知字段')
    require(words(plan['title']) and words(plan['scope']), '缺少标题或测试范围')
    groups = index(plan['groups'], lambda g: g['tag'])
    for tag, g in groups.items():
        require(g.keys() <= {'dimension', 'tag', 'focus', 'count', 'view', 'scene', 'multi', 'probe', 'primary'}
                and words(g['dimension']) and words(g['focus']) and type(g['count']) is int
                and g['count'] > 0, tag + ' 检查子维度、考点及题量')
        if 'multi' in g:
            require(type(g['multi']) is int and 0 <= g['multi'] <= g['count'], tag + ' 多轮配额越界')
        if 'primary' in g:
            require(g['primary'] in ('A','B','C','D') and g.get('probe', tag) == '自然口语化',
                    tag + ' 口语主考点须为 A/B/C/D')
    require(groups and type(plan['total']) is int and sum(g['count'] for g in groups.values()) == plan['total'],
            '配额与总题量不符')
    minimum = plan.get('min_turns', 1)
    require(type(minimum) is int and minimum > 0, '最低轮次须为正整数')
    ability = plan.get('card',plan['title'])
    terms = record['terms'] if record is not None else list(groups)
    library = read_library(root)
    # A pinned pool paper still goes through the library, quota and evidence checks.
    if frozen is not None:
        require(record is None and not plan.get('add'), '固定复用不允许混入补缺记录或新编题')
        sourcing.restore_specials(root,library,frozen,plan.get('edits',{}))
    search = None if frozen is not None else sourcing.recall(root,ability,terms,library=library)
    pool, probes, views, sources = candidates(root, plan, groups,library)
    for name in reversed(search[0]['direct'] if search else []):
        for k in search[0]['special'][name]:
            probes[k]['priority'] = sourcing.specialty_priority(name)
    card = screen(root, plan, pool, card_path)
    library_hash = digest(load(root / '文件指纹.json'))
    prior = {}
    if previous is not None:
        if previous.get('card'):
            require(card and previous['card']['hash'] == card['hash'], '上版能力卡已变化，请重新复筛、另起新卷')
        require(previous['library_hash'] == library_hash and digest(previous['cases']) == previous['cases_hash'],
                '上版快照不一致或题单已改动，请核对原版')
        prior = index(previous['cases'], lambda c: c['case_id'])
    keep, exclude = [set(plan.get(f, [])) for f in ('keep', 'exclude')]
    require((keep | exclude) <= (pool.keys() | prior.keys()) and not keep & exclude, '保留或排除 ID 不存在或冲突')
    if previous is not None:
        # A local edit is explicit in the per-ID plan. Quota pressure is not permission to swap.
        survivors = prior.keys()-exclude
        if card:
            survivors &= plan['checks'].keys()  # Revoking screening also withdraws that ID.
        def inputs(p):
            return {**p.get('edits', {}), **{r['id']:r for r in p.get('add', [])}}
        old, new = inputs(previous['plan']), inputs(plan)
        keep.update(k for k in survivors if old.get(k)==new.get(k) and
                    previous['plan'].get('checks', {}).get(k)==plan.get('checks', {}).get(k))
    require(keep <= pool.keys(), '保留题已从草稿移除')
    buckets = {t: [] for t in groups}
    for key, x in pool.items():
        if key in exclude or x['turns'] < minimum or (card and key not in plan['checks']):
            continue
        for tag, g in groups.items():
            if 'view' in g and key not in views[g['view']]['ids']:
                continue
            if 'scene' in g and x['scene'] != g['scene']:
                continue
            if 'primary' in g and probes[key].get('primary') != g['primary']:
                continue
            probe = tag if key in plan.get('edits', {}) or x['source'] == 'DRAFT' else g.get('probe', tag)
            expected = expectation(probes[key], probe)
            if not words(expected):
                continue
            body = {'conversation': x['conversation'], 'lang': 'zh-Hans', 'timezone': 'Asia/Shanghai'}
            ref = {n: x[n] for n in ('source', 'locator', 'origin', 'source_hash', 'parent_hash') if n in x}
            if key in plan.get('edits', {}):
                ref['probe'] = '本次修订'
            review = dict(dimension=g['dimension'], tag=tag, focus=g['focus'], expected=expected,
                          **plan.get('checks', {}).get(key, {}))
            buckets[tag].append(dict(case_id=key, scene=x['scene'], story=x['story'], turns=x['turns'],
                                     provenance=ref, request_body=body, review=review))
    legacy = minimum > 1 and not card and all('multi' not in g for g in groups.values())
    # Solve once without originals. A preferred/locked AI ID must not create its own shortage.
    ai = {r['id'] for r in plan.get('add',[])}
    deficit = Counter()
    if ai:
        local = {tag:[c for c in bucket if c['case_id'] not in ai] for tag,bucket in buckets.items()}
        try:
            choose(groups,local,keep-ai,prior,probes,normalized,legacy_multi=legacy)
        except CoverageGap as gap:
            deficit.update({(g['tag'],g['turn']):g['missing'] for g in gap.missing})
    selected, stats = choose(groups,buckets,keep,prior,probes,normalized,legacy_multi=legacy)
    for k in ai & selected.keys():
        c = selected[k]
        tag = c['review']['tag']
        turn = ('多轮' if c['turns']>1 else '单轮') if 'multi' in groups[tag] else '不限'
        require(deficit[tag,turn]>0,tag+' '+turn+' 不缺题，不能用 AI 挤占已复筛库题名额')
        deficit[tag,turn] -= 1
    order = {tag: n for n, tag in enumerate(groups)}
    rows = sorted(selected.values(), key=lambda c: (order[c['review']['tag']], c['case_id']))
    if previous is not None:
        require(survivors <= selected.keys(), '修订会意外换题；请核对配额或明确排除原题')
        rows = revision_order(rows, prior)
    counts = Counter(c['provenance']['source'] for c in rows)
    result = dict(schema='agent-eval.review.v1', status='待 PM 审核，未运行', library=views['dual']['version'],
                  library_hash=library_hash, plan=deepcopy(plan), coverage=stats, sources=[sources[s] for s in sorted(counts)],
                  count=len(rows), cases_hash=digest(rows), cases=rows)
    result['sourcing'] = (sourcing.audit(search,rows,record) if search else
                          sourcing.fixed(frozen,rows,library_hash))
    if card:
        result['card'] = card
    if previous is not None:
        if result['cases_hash'] != previous['cases_hash'] and plan.get('notes') == previous['plan'].get('notes'):
            result['plan']['notes'] = ''
        result['revision'] = dict(previous=previous['cases_hash'], removed=sorted(prior.keys()-selected.keys()),
                                  added=sorted(selected.keys()-prior.keys()),
                                  changed=sorted(k for k in selected.keys() & prior.keys() if selected[k] != prior[k]))
    return result


def describe(pack):
    plan, rows = pack['plan'], pack['cases']
    lines = ['# ' + plan['title'], '', f"**{pack['count']} 条独立对话 · {pack['status']}**", '',
             plan['scope'], '', '## 题量分配', '',
             '|子维度|观察点|考点|候选故事|计划|入选|多轮（实选/计划）|', '|---|---|---|---:|---:|---:|---:|']
    for g in plan['groups']:
        s = pack['coverage'][g['tag']]
        lines.append(f"|{g['dimension']}|{g['tag']}|{g['focus']}|{s['stories']}|{s['target']}|{s['selected']}|{s['multi']}/{s.get('multi_target','不限')}|")
    lines += ['', '候选按组内独立故事计数，入选后跨组去重。配额用于覆盖不同能力，不代表线上频率。', '']
    if 'sourcing' in pack:
        lines += [sourcing.describe(pack['sourcing']),'']
    if 'card' in pack:
        levels = Counter(c['review']['level'] for c in rows)
        lines += [f"- 能力定义卡：{pack['card']['name']}。记录了 {pack['card']['reviewed']} 条候选的题面证据和典型错误。",
                  '- 预估难度（未经试测）：' + '、'.join(f'{k} {levels[k]} 条' for k in ('基础','进阶','挑战'))]
    for label, values in (('子维度', [c['review']['dimension'] for c in rows]),
                          ('轮次', [str(n) + '轮' for n in sorted(c['turns'] for c in rows)]),
                          ('场景', [c['scene'] for c in rows])):
        lines.append('- ' + label + '：' + '、'.join(f'{k} {n} 条' for k, n in Counter(values).items()))
    lines += ['', '## 质量检查', '',
              f"- 脚本校验：资产库 {pack['library']} 指纹、预留隔离、配额、编号、对话顺序和非空考点。"
              f"入选 {len(rows)} 个不同故事族，规范化后的完整对话无重复。",
              '- 语义复核：' + (plan.get('notes') or '待核对题意、历史依赖、相近情境和预期行为。脚本只检查结构。'),
              '- 所有预期均为审核草案，允许不同措辞。历史助手发言是题面，不是本轮实测回复。']
    if 'revision' in pack:
        rev = pack['revision']
        lines += ['', '## 相对上版的变化', '']
        for key, label in [('removed', '移除'), ('added', '新增'), ('changed', '调整')]:
            lines.append(f"- {label} {len(rev[key])} 条：" + ('、'.join(rev[key]) or '无'))
    lines += ['', '## 来源与使用限制', '']
    counts = Counter(c['provenance']['source'] for c in rows)
    for s in pack['sources']:
        lines.append(f"- **{s['name']}（{counts[s['code']]} 条）** " +
                     ' '.join(s[k] for k in ('credit', 'url', 'rights', 'note') if s.get(k)))
    lines += ['', '题目用于本地审核，外发前复核授权。公开改编题不能当作原榜成绩或真实用户日志。逐题定位见 JSON 的 provenance。', '',
              '## 如何审核', '',
              '1. 在《测试集审核表》按子维度筛选，先读题面，再对照预期。判断是否真的测到该能力，预期是否有对话依据。',
              '2. 把要保留、修改、替换的编号和理由直接告诉 Codex。表内意见仅供记录，不会自动读取。新版另存，旧版保留。',
              '3. 确认后再设计评分标准和裁判提示词。《专项测试集》是下一阶段输入，不能直接导入 Cortex Eval。答题端只接收每题的 request_body。', '']
    return '\n'.join(lines)


def workbook(folder):
    with TemporaryDirectory() as tmp:
        run_sheet_builder(Path(tmp), Path(__file__).with_name('review.mjs'), work=folder.resolve())


def publish(pack, out):
    require(not out.exists(), '目标已存在，请另选新版本目录')
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent) as tmp:
        folder = Path(tmp) / 'draft'
        folder.mkdir()
        dump(folder / '专项测试集.json', pack)
        (folder / '测试集设计方案.md').write_text(describe(pack), encoding='utf-8')
        workbook(folder)
        folder.rename(out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('plan', type=Path)
    parser.add_argument('out', type=Path, nargs='?')
    parser.add_argument('--previous', type=Path)
    parser.add_argument('--sourcing', type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    require(args.check or args.out, '请指定新输出目录，或用 --check 仅预检')
    if args.out:
        require(not args.out.resolve().is_relative_to(args.root.resolve()), '不可写入资产快照')
    pack = build(args.root, load(args.plan), load(args.previous) if args.previous else None,
                 record=load(args.sourcing) if args.sourcing else None)
    for tag, s in pack['coverage'].items():
        print(f"{tag}：匹配 {s['available']} 条 / {s['stories']} 个故事，入选 {s['selected']}/{s['target']}，多轮 {s['multi']}")
    print(f"共 {pack['count']} 条，题单指纹 {pack['cases_hash']}")
    if not args.check:
        publish(pack, args.out)
        print('待审核：', args.out)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, TypeError, KeyError, AttributeError, OSError, subprocess.CalledProcessError) as e:
        sys.exit('停止：' + str(e))
