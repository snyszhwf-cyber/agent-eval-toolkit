"""Counts from frozen sources and read-only Cortex receipts. Unknown is not zero."""
from contextlib import closing
from datetime import datetime
import json
import sqlite3

from core.tasks import unique_json


def measure(data,sources,db,docs,turns=None):
    sources_used = [unique_json(s['source']).get('sourcing',{}) for s in sources.values()]
    rows = data['rows']
    runs = {rid for doc in docs for entry in doc['progress'].values() for rid in entry['runs']}
    extra = {v['supplement'] for v in data['runs'].values() if v.get('supplement')}
    extra.update(rid for v in data['runs'].values() for rid in v.get('supplements',{}).values())
    runs |= extra
    result = dict(items=len(rows),run_count=len(runs),supplement_runs=len(extra),
        preflight_resumes=sum('preflight_resume' in doc.get('execution',{}) for doc in docs),
        supplement_valid=sum(bool(r.get('supplement')) for r in rows),
        format_recovered=sum(bool(r.get('recovery')) and not r.get('supplement') for r in rows),
        unresolved=sum(r['judge'] is None for r in rows),pm_turns=turns,
        reused=None,adapted=None,judge_tokens=None,judge_rows=None,usage_rows=None,
        answer_tokens=None,codex_tokens=None,run_window_s=None)
    if sources_used and all(type(s.get('reused')) is int and type(s.get('synthetic')) is int for s in sources_used):
        if sum(s['reused']+s['synthetic'] for s in sources_used)==len(rows):
            result.update(reused=sum(s['reused'] for s in sources_used),
                          adapted=sum(s.get('adapted',0) for s in sources_used))
    starts, ends, tokens = [], [], []
    count = 0
    try:
        with closing(sqlite3.connect(db.resolve().as_uri()+'?mode=ro',uri=True)) as conn:
            for rid in sorted(runs):
                start,end = conn.execute('SELECT started_at,completed_at FROM run_log WHERE id=?',(rid,)).fetchone()
                if start and end:
                    starts.append(datetime.fromisoformat(start))
                    ends.append(datetime.fromisoformat(end))
                for usage, in conn.execute('SELECT token_usage_json FROM eval_result WHERE run_id=?',(rid,)):
                    count += 1
                    value = (json.loads(usage or 'null') or {}).get('totalTokens')
                    if type(value) is int and value>=0:
                        tokens.append(value)
        if len(starts)==len(runs) and starts:
            result['run_window_s'] = round((max(ends)-min(starts)).total_seconds(),3)
        result.update(judge_tokens=sum(tokens) if tokens else None,usage_rows=len(tokens),judge_rows=count)
    except (ValueError,TypeError,AttributeError,sqlite3.Error,OSError):
        result['usage_warning'] = '原记录不可完整读取，不估算'
    return result


def summary(m):
    def shown(k):
        return str(m[k]) if m[k] is not None else '未记录'
    reuse = '未记录' if m['reused'] is None else f"{m['reused']}/{m['items']}（含改编 {m['adapted']}）"
    return (f"题库复用 {reuse}；平台执行窗口（秒）{shown('run_window_s')}；"
            f"评分预检恢复 {m.get('preflight_resumes',0)} 次，格式恢复 {m['format_recovered']}，补测有效 {m['supplement_valid']}/{m['supplement_runs']}；"
            f"未计分 {m['unresolved']}；人工交互轮次 {shown('pm_turns')}。"
            f"裁判已记录 Token {shown('judge_tokens')}（覆盖 {shown('usage_rows')}/{shown('judge_rows')} 条评分记录）。"
            "不含取答及 Codex；执行窗口不含前期设计、后续分析和交付。")
