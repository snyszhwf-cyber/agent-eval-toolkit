"""Select distinct stories with hard turn quotas and deterministic soft tie-breaks."""
from collections import Counter
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.files import require


class CoverageGap(ValueError):
    """Keep exact post-deduplication shortages, never return a partial paper."""
    def __init__(self, needs):
        self.missing = [{'tag':tag, 'turn':{True:'多轮', False:'单轮', None:'不限'}[turn], 'missing':n}
                        for (tag,turn),n in needs.items() if n]
        gaps = [g['tag'] + (' '+g['turn'] if g['turn']!='不限' else '') + f" 缺 {g['missing']} 条"
                for g in self.missing]
        super().__init__('；'.join(gaps) + '。请复核考点、补题或调整配额，未输出残卷。')


def choose(groups, buckets, keep, prior, probes, normalize, legacy_multi=False):
    # A split group is two independent buckets, including an explicit zero if requested.
    needs, options, stats = {}, {}, {}
    for tag, rows in buckets.items():
        g = groups[tag]
        n, m = g['count'], g.get('multi')
        stats[tag] = dict(target=n, available=len(rows), selected=0,
                          stories=len({c['story'] for c in rows}), multi=0)
        if m is not None:
            stats[tag]['multi_target'] = m
        for turn, size in ([(None, n)] if m is None else [(True, m), (False, n-m)]):
            slot = tag, turn
            needs[slot] = size
            options[slot] = [c for c in rows if turn is None or (c['turns'] > 1) == turn]

    owner, signatures, freq = {}, {}, Counter()
    def features(c):
        tag = c['review']['tag']
        return [('scene', c['scene']), ('turn', tag, c['turns'] > 1),
                ('primary', tag, probes[c['case_id']].get('primary')),
                ('source', c['provenance']['source']), ('level', c['review'].get('level'))]

    def rank(c):
        scene, turn, primary, source, level = (freq[f] for f in features(c))
        key = c['case_id']
        # Leave historical multi-only draws reproducible.
        priority = 4 if c['provenance']['source']=='DRAFT' else probes[key].get('priority',3)
        if legacy_multi:
            return (priority, scene, key)
        return (priority, turn, primary, scene, source, level, key)

    def assign(slot, c, sign=1):
        story = c['story']
        signature = normalize(c['request_body']['conversation'])
        if sign == 1:
            if needs[slot] <= 0 or story in owner or signature in signatures:
                return False
            owner[story] = (slot, c)
            signatures[signature] = story
        else:
            del owner[story], signatures[signature]
        needs[slot] -= sign
        for f in features(c):
            freq[f] += sign
        return True

    # Locks take priority. A previous version is preferred but can yield an unlocked
    # story if another group would otherwise be short of its required turn type.
    for priority in ('keep', 'same', 'revised'):
        for slot, rows in options.items():
            for c in rows:
                key = c['case_id']
                if priority == 'keep':
                    eligible = key in keep and (key not in prior or c == prior[key])
                elif priority == 'same':
                    eligible = c == prior.get(key)
                else:
                    eligible = key in prior
                if eligible:
                    assign(slot, c)
        if priority == 'keep':
            missing = keep - {c['case_id'] for _, c in owner.values()}
            require(not missing, '锁定题被修改、冲突、超额或不满足条件：' + ', '.join(sorted(missing)))

    def fill(slot, visited):
        if slot in visited:
            return False
        visited.add(slot)
        rows = sorted(options[slot], key=rank)
        if any(assign(slot, c) for c in rows):
            return True
        # Example: a single-turn variant was taken but this story has the only
        # multi-turn variant available. Try to rehome that earlier selection.
        for c in rows:
            if c['story'] not in owner:
                continue
            other, old = owner[c['story']]
            if other in visited or old['case_id'] in keep:
                continue
            assign(other, old, -1)
            if assign(slot, c):
                if fill(other, visited):
                    return True
                assign(slot, c, -1)
            assign(other, old)
        return False

    for slot in sorted(needs, key=lambda s: len(options[s])-needs[s]):
        while needs[slot] and fill(slot, set()):
            pass
    if any(needs.values()):
        raise CoverageGap(needs)
    selected = {}
    for (tag, _), c in owner.values():
        selected[c['case_id']] = c
        stats[tag]['selected'] += 1
        stats[tag]['multi'] += int(c['turns'] > 1)
    return selected, stats
