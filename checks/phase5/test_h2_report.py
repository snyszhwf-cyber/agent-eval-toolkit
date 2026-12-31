"""Offline H2 regression checks using synthetic rows only."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest
from xml.etree import ElementTree as ET

HOME = Path(__file__).resolve().parents[2]/'agent-eval'
sys.path[:0] = [str(HOME),str(HOME/'phase4')]
from phase5 import analyze, delivery, finish, h2


class H2Report(unittest.TestCase):
    def fixture(self, pairs):
        rows = []
        for i,(human,judge) in enumerate(pairs):
            rows.append(dict(id=str(i),group='专项',judge=judge,human=human,
                             scale={'子维度':'子项','2分':'回答所问'},reply='前缀<原答>后缀',
                             conversation=[dict(role='user',text='仅本地的用户原话')],reason='机评理由',
                             human_issue='人工不可评' if human is None else '',reply_issue='',
                             judge_issue='机评无效' if judge is None else '',warning='',
                             feedback='仅本地的意见' if i==0 else ''))
        runs={'专项':dict(title='专项',models=['model'],judge='judge',review='轻量',run='run',version='v')}
        data=dict(mode='formal',review='joint',rows=rows,runs=runs)
        notes=finish.packet(data)['notes_template']
        notes.update(decision='观察',findings={'专项':'具体表现'},actions=['验证产品策略'],
                     calibration='分歧解释',calibration_actions=['改进判据'],review_summary='逐题复核')
        for a in notes['cases']:
            a.update(title='示例',quote='<原答>',target='正常对照',why='表现',fix='建议')
            if 'audit' in a:
                a.update(target='待复核',audit='原判依据',ideal='示例回复',retest='复测方案')
            if 'cause' in a:
                a.update(cause='产品口径')
        finish.validate(data,notes)
        return data,notes

    def test_independent_denominators_and_two_definitions_of_agreement(self):
        data,notes=self.fixture([(None,2),(0,1),(2,2),(1,None)])
        view=analyze.workbook_inputs(data,notes,'模拟')
        report=analyze.render(data,notes,'模拟')
        self.assertIn('有效机评 3/4（75.0%）',report)
        self.assertIn('有效总分 5/6',report)
        self.assertIn('| 子项 | 3/4 | 0 / 1 / 2 | 1.67 | 2/3（66.7%）',report)
        self.assertIn('人工达标 1/3（33.3%）',report)
        self.assertIn('等级一致 1/2（50.0%）',report)
        self.assertIn('达标一致 2/2（100.0%）',report)
        self.assertIn('均未达标 1 条',report)
        self.assertIn('人工不可评',report)
        self.assertEqual([r['judge'] for r in view['records']],[2,1,2,None])
        self.assertEqual(report.count('### Q002｜'),1)
        self.assertIn('Q002 · 人工 0 / 机评 1 · 产品口径',report)

    def test_all_views_product_first_private_fields_stay_local(self):
        data,notes=self.fixture([(2,2),(2,1)])
        snapshot=deepcopy(data)
        view=analyze.workbook_inputs(data,notes,'模拟')
        doc=ET.Element('doc')
        h2.feishu(doc,view['h2'])
        remote=''.join(doc.itertext())
        for local in ('仅本地的用户原话','仅本地的意见','前缀','后缀'):
            self.assertNotIn(local,remote)
        self.assertIn('<原答>',remote)
        dashboard=delivery.dashboard(view,notes,delivery.overview_text(data))
        self.assertNotIn('<原答>',dashboard)
        self.assertIn('&lt;原答&gt;',dashboard)
        self.assertEqual(dashboard.count('<details '),2)
        for text in (analyze.render(data,notes,'模拟'),dashboard,remote,str(view['h2'])):
            self.assertLess(text.index('值得保留的表现'),text.index('人机一致性与分歧'))
            self.assertLess(text.index('验证产品策略'),text.index('改进判据'))
            for marker in ('子项','机评均分','1.50','示例回复','复测方案','原判依据','无法计算'):
                self.assertIn(marker,text)
            self.assertNotIn('未做人评',text)
        self.assertEqual(data,snapshot)

    def test_no_pairs_and_no_machine_scores(self):
        for pairs in ([(None,2),(None,0)],[(1,None)],[(None,None)]):
            data,notes=self.fixture(pairs)
            report=analyze.render(data,notes,'模拟')
            self.assertIn('无有效配对',report)
            self.assertNotIn('0/0',report)
            self.assertNotIn('机评偏严',report)
            if pairs[0][1] is None:
                self.assertIn('平均分 —',report)

    def test_legacy_notes_and_other_modes(self):
        data,notes=self.fixture([(2,2)])
        del notes['calibration_actions']
        self.assertIn('校准与综合建议',analyze.render(data,notes,'模拟'))
        for mode in ('machine','pilot'):
            self.assertFalse(h2.enabled(dict(data,mode=mode)))
        self.assertFalse(h2.enabled(dict(data,review='calibration')))
        with self.assertRaisesRegex(ValueError,'评测体系优化'):
            analyze.render(data,dict(notes,calibration_actions='不是数组'),'模拟')


if __name__=='__main__':
    unittest.main(verbosity=2)
