"""Phase 5.1: prepare a reviewed Feishu DocxXML draft locally. Never publishes or shares it."""
import argparse
from pathlib import Path
import sqlite3
import subprocess
import sys
from xml.etree import ElementTree as ET

from analyze import collect, load, names_for, ratio, require, validate_notes, workbook_inputs, word
from feishu_chart import comparison
from feishu_layout import block, line, table


def matrix(doc, total, records):
    n = total['paired']
    if not n:
        block(doc, 'p', '没有有效配对，无法判断人机一致性。单方评分不代表双方共识。')
        return

    def cell(key, h, j):
        count = total[key]
        if not count or len(records) > 20:
            return count
        codes = [r['code'] for r in records if None not in (r['human'],r['judge'])
                 and (r['human']==2)==h and (r['judge']==2)==j]
        require(len(codes)==count, '题号与判定矩阵不符')
        return (f'{count} 条', ' · '.join(codes))

    table(doc, ['判定结果','机评达标','机评未达标'], [150,317,317],
          [['人工达标', cell('both_pass',True,True), cell('human_only',True,False)],
           ['人工未达标', cell('judge_only',False,True), cell('both_fail',False,False)]],
          center=(1,2), highlights=[ij for ij,key in [((1,2),'human_only'),((2,1),'judge_only')] if total[key]])
    fail = total['both_fail']
    base = fail + total['judge_only']
    recognition = ('未达标识别率为 '+ratio(fail,base,True)+'。' if base else
                   '没有人工未达标样本，无法验证裁判的识别能力。')
    line(doc, '以人工盲评为参照，', recognition +
         f"等级分歧 {total['disagreements']} 条，0 分与 2 分直接冲突 {total['severe']} 条。")
    if not total['human_dist'][0] and not total['judge_dist'][0]:
        block(doc, 'p', '两侧都没有 0 分样本，无法判断裁判能否识别明显错误。')


def examples(doc, records):
    chosen = [r for r in records if r['analysis']]
    disputes = [r for r in chosen if r['kind']=='评分分歧']
    other = [r for r in chosen if r['kind']!='评分分歧']

    def grade(r):
        return ' / '.join('—' if v is None else str(v) for v in (r['human'],r['judge']))

    if other:
        block(doc,'h1','典型回复复核',seq='auto')
    for r in other:
        a = r['analysis']
        line(doc, r['code']+'  '+a['title'], '  ·  '+r['kind'])
        block(doc,'p',f"{r['name']} / {r['scale']['子维度']}　人工 / 机评：{grade(r)}")
        if 'question' in a:
            turn = r['conversation'][-1]
            require(turn['role']=='user' and word(a['question']) and a['question'] in turn['text'],
                    '问题摘录必须是用户末轮连续原文')
            line(doc,'用户：',a['question'])
        line(doc, '回复摘录：', a['quote'])
        line(doc, '分析：', a['why'])
        line(doc, '建议：', a['fix'])

    if disputes:
        block(doc, 'h1', '评分分歧复核', seq='auto')
        table(doc,['题号与考点','人工 / 机评','场景与回复摘录','判断分歧'],[126,114,273,271],
              [[(r['code'],r['scale']['子维度']),grade(r),(a['title'],'“'+a['quote']+'”'),a['why']]
               for r in disputes for a in [r['analysis']]],center=(1,))


def follow_up(doc, records, actions):
    block(doc,'h1','下一步与问题跟进',seq='auto')
    for a in actions:
        block(doc,'checkbox',a,done='false')
    queue = [r for r in records if r['kind'] not in ('正常对照','未配对')]
    queue.sort(key=lambda r:(r['kind']!='产品问题候选',-abs((r['human'] or 0)-(r['judge'] or 0))
                             if r['kind']=='评分分歧' else 0))
    if not queue:
        return
    block(doc,'p',f'共 {len(queue)} 条待复核。下表是本批初始建议，优先级和负责人由团队确认，不与 Excel 自动同步。')
    entries = []
    for r in queue:
        a = r['analysis']
        entries.append([r['code'],a.get('target') or '待讨论',a.get('fix') or '回查原题及双方判据。',
                        '待定','待定','待复核'])
    for offset in range(0,len(entries),25):
        table(doc,['题号','建议调整项','建议如何验证或修改','优先级','负责人','状态'],
              [78,123,320,86,87,90], entries[offset:offset+25],center=(0,3,4,5))


def build(data, notes, project, image_path):
    validate_notes(data,notes)
    view = workbook_inputs(data,notes,project)
    t, records, groups = view['total'], view['records'], view['groups']
    pilot = view['mode']=='pilot'
    doc = ET.Element('doc')
    title = '专项试评' if pilot else '专项评测'
    subject = '人机校准' if t['paired'] else '结果分析'
    block(doc,'title',f"{project} {title}｜{t['planned']} 条样本的{subject}")
    box = block(doc,'callout', emoji='💡', **{'background-color':'light-blue','border-color':'blue'})
    block(block(box,'p'),'b',notes['decision'])
    if notes.get('scope'):
        block(doc, 'p', notes['scope'])
    table(doc,['人工达标','机评达标','等级一致','达标判定一致'],[196]*4,
          [[ratio(t[a],t[b],True) for a,b in [('human_pass','human'),('judge_pass','judge'),
                                               ('agree','paired'),('binary','paired')]]],center=range(4))
    block(doc,'p',f"计划 {t['planned']} 条，取得 {t['replies']} 条有效回复，配对 {t['paired']} 条。"
          '仅 2 分达标，达标率按各侧有效数计算，一致率只看配对。缺失记为「—」，不按 0 分处理。')

    block(doc,'h1','各专项表现',seq='auto')
    chart = comparison(groups)
    if chart is not None:
        block(doc,'img',path='@./'+image_path.as_posix(),width='780',height=str(chart.height//2),
              name='各专项达标率与等级一致情况')
    else:
        table(doc,['专项','人工达标','机评达标','等级一致'],[184,200,200,200],
              [[g['name'],ratio(g['human_pass'],g['human']),ratio(g['judge_pass'],g['judge']),
                ratio(g['agree'],g['paired'])] for g in groups],center=(1,2,3))
    for key,name in names_for(data['runs'],project).items():
        line(doc,name+'：',notes['findings'][key])

    block(doc,'h1','人机判定对照',seq='auto')
    matrix(doc,t,records)
    if notes.get('calibration'):
        block(doc,'p',notes['calibration'])
    examples(doc,records)
    follow_up(doc,records,notes['actions'])
    block(doc,'hr')
    line(doc,'评测范围：','固定上下文，末轮直跑，每题一轮机评。'+
         ('小样仅用于校准，不代表整体产品能力。' if pilot else '结论仅适用于所测场景。'))
    line(doc,'模型：',f"回复 {view['model']}　·　裁判 {view['judge']}")
    line(doc,'复核索引：',f"批次 {notes['snapshot'][:12]}。Q 编号对应同批 Excel 的「逐题明细」；"
         f"独立评测反馈 {t['feedback']} 条。仅展示选中案例，未附原始盲评表、整批对话和内部配置。")
    xml = '\n'.join(ET.tostring(child,encoding='unicode') for child in doc)+'\n'
    ET.fromstring('<doc>'+xml+'</doc>')  # reject invalid control characters before writing
    return xml,chart


def draft(data,notes,project,path,*,manifest=None,depth='auto'):
    folder = path.resolve().parent
    require(folder.is_relative_to(Path.cwd()) and path.name=='draft.xml'
            and (folder/'.presentation-decision.json').is_file(), '请使用本次 init-draft 返回的新路径')
    dest = folder.relative_to(Path.cwd())
    require(not any((folder/f).exists() for f in ('draft.xml','comparison.png','pairs.png','created.json')),
            '不可覆盖已有飞书草稿或图表')
    if depth=='detail' or (depth=='auto' and 'review' in notes):
        from feishu_review import detailed
        xml, images = detailed(data,notes,project,dest,manifest)
    else:
        xml,chart = build(data,notes,project,dest/'comparison.png')
        images = {'comparison.png':chart} if chart is not None else {}
    for name, chart in images.items():
        with (dest/name).open('xb') as out:
            chart.save(out,format='PNG')
    with path.open('x',encoding='utf-8') as out:
        out.write(xml)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('manifest',type=Path)
    cli.add_argument('--db',required=True,type=Path)
    cli.add_argument('--mode',choices=('pilot','formal'),default='pilot')
    cli.add_argument('--project',required=True)
    cli.add_argument('--notes',required=True,type=Path)
    cli.add_argument('--draft',required=True,type=Path)
    cli.add_argument('--depth',choices=('auto','detail','brief'),default='auto',
                     help='有 review 分析时自动生成详版；detail 强制要求深度分析，brief 仅生成摘要')
    args = cli.parse_args()
    manifest = load(args.manifest)
    data = collect(manifest,args.db,args.mode)
    draft(data,load(args.notes),args.project,args.draft,manifest=manifest,depth=args.depth)
    print('已生成本地飞书草稿，尚未发布：',args.draft)


if __name__=='__main__':
    try:
        main()
    except (ValueError, TypeError, KeyError, AttributeError, IndexError, OSError,
            ET.ParseError, sqlite3.Error, subprocess.CalledProcessError) as e:
        sys.exit('停止：'+str(e))
