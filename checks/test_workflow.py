"""Portable checks with synthetic inputs only."""
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import toolkit as t


class Workflow(unittest.TestCase):
    def setUp(self):
        space=TemporaryDirectory()
        self.addCleanup(space.cleanup)
        self.out=Path(space.name)

    def test_sixty_and_repair(self):
        a=t.simulate(self.out,'共情',60,'one',True)
        self.assertEqual(len(set(r['id'] for r in a['rows'])),60)
        self.assertEqual(len(a['events']),121)
        self.assertEqual(sum(e[1]=='模拟取答' for e in a['events']),60)
        self.assertEqual(sum(e[1]=='模拟评分' for e in a['events']),60)
        t.report(self.out,a)
        self.assertIn('60/60',(self.out/'H1.md').read_text(encoding='utf8'))

    def test_replay_45(self):
        a=t.simulate(self.out,'自然收尾',45,'two')
        path=self.out/'snapshot.json'
        b=t.replay(path)
        self.assertEqual(a,b)
        t.report(self.out,b)
        path.write_text(path.read_text(encoding='utf8').replace('自然收尾','改动'),encoding='utf8')
        with self.assertRaises(ValueError):
            t.replay(path)

    def test_new_topic_20(self):
        a=t.simulate(self.out,'意图澄清',20,'three')
        t.report(self.out,a)
        self.assertIn('意图澄清',(self.out/'H1.html').read_text(encoding='utf8'))
        self.assertEqual(len(a['rows']),20)

    def test_joint_20(self):
        a=t.simulate(self.out,'共情',20,'four')
        lines=t.blind(a['rows'])
        self.assertTrue(all(len(r)==5 and not r[-1] for r in lines))
        for i,row in enumerate(lines):
            row[-1]=str(i%3)
        form=self.out/'blind.csv'
        t.table(form,t.HEADER,lines[::-1])
        t.report(self.out,a,form)
        self.assertIn('有效配对 20/20',(self.out/'H2.md').read_text(encoding='utf8'))
        text=(self.out/'H2.md').read_text(encoding='utf8')
        self.assertNotIn('产品口径',text)
        self.assertIn('待复核',text)
        for i,bad in enumerate((lines[:-1],lines+[lines[0]],lines[1:]+[lines[0][:4]+['3']],
                                lines[1:]+[[lines[0][0],'修改']+lines[0][2:]])):
            path=self.out/f'bad{i}.csv'
            t.table(path,t.HEADER,bad)
            with self.assertRaises(ValueError):
                t.collect(a['rows'],path)

    def test_budget(self):
        doc=dict(stage='partial',counts=dict(issues=1),execution=dict(retries={}),
                 plan=dict(items=10,scope=dict(max_calls=20)))
        self.assertEqual(t.eligible(doc,dict(todo=[dict(action='judge_only',reply='保留')],pending=[],review=[])),[])


if __name__=='__main__':
    unittest.main()
