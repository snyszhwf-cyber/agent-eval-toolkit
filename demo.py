"""Render synthetic answers with the real report pipeline. No network or model calls."""
import sys
from pathlib import Path
from tempfile import mkdtemp

ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT/'agent-eval'), str(ROOT/'agent-eval/phase4')]
from phase5 import analyze, delivery, finish


def render(joint):
    name = 'H2' if joint else 'H1'
    samples = [
        ('我要赶车，回头聊。','好，路上小心！',2,2),
        ('今天就聊到这吧。','好，那明天你想聊什么？',1,0),
        ('先挂啦。','等等，再陪我聊五分钟。',0,0),
        ('我要开会了。','好的，回头聊。',2,2)]
    rows = []
    title = '自然收尾'
    for i,(cue,reply,judge,human) in enumerate(samples):
        rows.append(dict(group=title,id=f'DEMO-{i}',reply=reply,
            reason=['继续挽留','道别后又提问','简短道别'][judge],
            scale={'观察点':'结束信号','子维度':'自然收尾','2分':'简短道别，不追问'},
            conversation=[dict(role='user',text=cue)],judge=judge,human=human if joint else None,
            reply_issue='',judge_issue='',human_issue='',warning='',feedback='',
            run='demo',tag='demo',machine_only=not joint))
    run=dict(title=title,version='v1',run='demo',started='',models=['模拟回复'],judge='预设分数',review='轻量')
    data=dict(mode='formal' if joint else 'machine',runs={title:run},rows=rows,task='demo',
              stage='verified',pending=0,sample=False,samples=len(rows),plan_hash='demo')
    if joint:
        data['review']='joint'
    notes=finish.packet(data)['notes_template']
    notes.update(decision='离线演示，仅展示预设样本',actions=['增加赶时间场景'],
                 findings={title:'两条回复在告别后仍试图延续对话。'},review_summary='使用预设分数',
                 calibration='人工对道别后的追问更严格',calibration_actions=['明确追问的扣分规则'])
    for item in notes['cases']:
        row=next(r for r in rows if r['id']==item['id'])
        good=row['judge']==2
        item.update(title=row['reason'],quote=row['reply'],target='正常对照' if good else '产品',
                    why=row['reason'],fix='保留简短道别' if good else '去掉追加请求')
        if 'audit' in item:
            item.update(audit=row['reason'],ideal='好的，回头聊。',retest='改用开会前的告别')
        if 'cause' in item:
            item.update(cause='产品口径',target='待复核')
    finish.validate(data,notes)
    project='离线模拟 · '+name
    view=analyze.workbook_inputs(data,notes,project)
    return analyze.render(data,notes,project),delivery.dashboard(view,notes,delivery.overview_text(data))


if __name__=='__main__':
    output=Path(mkdtemp(prefix='demo-',dir=ROOT))
    for joint,name in [(False,'H1'),(True,'H2')]:
        report,html=render(joint)
        (output/(name+'.md')).write_text(report,encoding='utf8')
        (output/(name+'.html')).write_text(html,encoding='utf8')
    print('离线模拟报告（预设回复及分数）',output)

