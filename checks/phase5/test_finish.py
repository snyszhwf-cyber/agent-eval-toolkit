"""No models, platform, or shared library required."""
import sys
from copy import deepcopy
from pathlib import Path
import unittest
from unittest.mock import patch
from tempfile import TemporaryDirectory

HOME=Path(__file__).resolve().parents[2]/'agent-eval'
sys.path[:0]=[str(HOME),str(HOME/'phase4')]
from phase5 import finish,machine,delivery
from core.files import load


class Finish(unittest.TestCase):
    def setUp(self):
        rows=[dict(group='闲聊',id=str(i),reply='答复 <script>',reason='R=1｜答复｜理由',
                   scale={'观察点':'转折','子维度':'续聊','2分':'接话'},conversation=[dict(role='user',text='继续')],
                   judge=n,human=None,reply_issue='',judge_issue='',human_issue='',warning='',feedback='',
                   run='test',tag='run',machine_only=True) for i,n in enumerate([1,1,2,2])]
        self.data=dict(mode='machine',runs={'闲聊':dict(title='闲聊',version='v1',run='test',
                       started='',models=['mock'],judge='mock')},rows=rows,task='test',stage='verified',
                       pending=0,sample=False,samples=4,plan_hash='test')
        self.notes=finish.packet(self.data)['notes_template']
        self.notes.update(decision='核对',actions=['变式'],findings={'闲聊':'对照'})
        for a in self.notes['cases']:
            a.update(title='复核',why='判断',fix='说明',target='正常对照' if a['id']=='2' else '产品')
            if 'audit' in a:
                a.update(audit='判据',ideal='参考',retest='变式')

    def test_complete_and_control(self):
        self.assertEqual(finish.validate(self.data,self.notes),{'产品':2})
        self.assertEqual(len(machine.automatic_notes(self.data)['cases']),2)
        for i in (0,1,2):
            n=deepcopy(self.notes)
            n['cases'].pop(i)
            with self.assertRaises(ValueError):finish.validate(self.data,n)

    def test_no_shallow_or_stale(self):
        with self.assertRaises(ValueError):finish.validate(self.data,machine.automatic_notes(self.data))
        for k in ['quote','audit','ideal','retest']:
            n=deepcopy(self.notes)
            n['cases'][1][k]=''
            with self.assertRaises(ValueError):finish.validate(self.data,n)
        self.data['rows'][1]['reply']='新回复'
        with self.assertRaises(ValueError):finish.validate(self.data,self.notes)

    def test_joint_both_directions(self):
        self.data['mode']='formal'
        for row,h in zip(self.data['rows'],[2,1,1,2]):
            row.update(human=h,machine_only=False)
        n=finish.packet(self.data)['notes_template']
        n.update(decision='测试',actions=['测试'],findings={'闲聊':'测试'})
        for a in n['cases']:
            a.update(title='测试',why='判据',fix='说明',target='正常对照')
            if 'audit' in a:
                a.update(audit='复核',ideal='参考',retest='变式',target='产品')
            if 'cause' in a:
                a.update(target='评分规则',cause='评分标准')
        self.assertEqual(finish.validate(self.data,n),{'评分规则':2,'产品':1})
        for field,value in [('audit',''),('target','产品'),('cause',None)]:
            bad=deepcopy(n)
            a=next(a for a in bad['cases'] if a['id']=='2')
            if value is None:
                del a[field]
            else:
                a[field]=value
            with self.assertRaises(ValueError):finish.validate(self.data,bad)

    def test_local_fallback(self):
        with TemporaryDirectory() as td,patch.object(delivery.shutil,'which',return_value=None):
            folder=Path(td)
            delivery.views(folder,self.data,dict(self.notes,review_summary='保留原分'),'项目')
            state=load(folder/'飞书草稿状态.json')
            self.assertFalse(state['published'])
            self.assertNotEqual(state['status'],'passed')
            html=(folder/'评测看板.html').read_text(encoding='utf8')
            self.assertEqual(html.count('<details id='),4)
            self.assertIn('答复 &lt;script&gt;',html)
            self.assertNotIn('答复 <script>',html)


if __name__=='__main__':
    unittest.main()

