"""Offline detailed report, evidence and round-trip link checks. No external writes."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest
import xml.etree.ElementTree as ET

from test_feishu import fixture
from analyze import digest
from feishu import draft
from feishu_review import detailed
from feishu_check import audit

URL='https://example.feishu.cn/docx/TestDocument'


class DetailedReport(unittest.TestCase):
    def setUp(self):
        for obj in [patch('feishu_review.validate'),patch('feishu_review.load')]:
            self.loader=obj.start()
            self.addCleanup(obj.stop)

    def sample(self,pairs,mode='pilot'):
        d,n=fixture(pairs)
        d['mode']=mode
        for r in d['rows']:
            r['scale'].update({'2分':'达标原文','1分':'部分完成','0分':'不符合'})
            if r['human'] is None:
                r['rationale']=''
        n['snapshot']=digest(d)
        n['review']=dict(lead='依据',objective='验证',sources={'X':'素材甲'},
                         insights=[dict(title='观察',codes=['Q001'],observation='说明',test='复测')])
        for a in n['cases']:
            a.update(test='检查',impact='影响',hypothesis='假设',question='本轮提问',show_bounds=True)
        cases=[dict(case_id=r['id'],request_body=dict(conversation=r['conversation']),
                    provenance={'source':'X'}) for r in d['rows']]
        cases.append(dict(case_id='not_chosen',provenance={'source':'Y'}))
        self.loader.return_value=dict(cases=cases,count=len(cases),plan={'title':'样例 对话专项'})
        self.man={'A':dict(run='RAW_RUN',source='local',pilot=len(pairs))}
        return d,n

    def build(self,d,n):
        return detailed(d,n,'样例',Path('tmp'),self.man)

    def test_real_denominators_sources_and_mobile_widths(self):
        d,n=self.sample([(2,2),(1,2),(2,1),(1,1),(0,1)])
        n['cases'].pop()
        x,images=self.build(d,n)
        root=ET.fromstring('<doc>'+x+'</doc>')
        self.assertIn('素材甲 5 条',x)
        self.assertNotIn('RAW_',x)
        self.assertNotIn('历史秘密',x)
        self.assertIn('达标原文',x)
        self.assertEqual(len(root.findall('h1')),8)
        for table in root.findall('table'):
            self.assertLessEqual(sum(int(i.get('width')) for i in table.findall('colgroup/col')),400)
        self.assertEqual(len(root.findall('table')[-1].findall('tbody/tr')),4)
        self.assertIn('3/5（60.0%）',x)
        self.assertIn('2/5',x)
        self.assertIn('2/3（66.7%）',x)
        self.assertEqual(len(images),len(root.findall('img')))

    def test_mismatched_evidence_is_blocked(self):
        for key in ('human_quote','judge_quote','question'):
            d,n=self.sample([(2,1)])
            n['cases'][0][key]='别的评审写的' if key!='question' else '历史秘密'
            with self.assertRaises(ValueError):
                self.build(d,n)
        d,n=self.sample([(1,1)])
        n['cases'][0].update(human_quote='REVIEW',judge_quote='REASON')
        x,_=self.build(d,n)
        self.assertIn('REVIEW',x)
        self.assertIn('REASON',x)
        self.assertNotIn('RAW_',x)

    def test_partial_and_judge_only(self):
        for pairs in [[(None,2),(None,1)],[(None,0),(1,None)],[(None,None)]]:
            d,n=self.sample(pairs,'formal')
            n['calibration']='不应显示历史校准结果'
            x,images=self.build(d,n)
            self.assertFalse(images)
            self.assertIn('没有有效配对',x)
            self.assertNotIn('不应显示历史校准结果',x)
            self.assertNotIn('0/0',x)
            self.assertNotIn('裁判判得更严',x)
            self.assertLess(x.index('产品体验：'),x.index('评分分布与证据缺口'))

    def test_snapshot_and_index_protection(self):
        d,n=self.sample([(1,1)])
        for obj in [dict(n,snapshot='old'),dict(n,review={}),
                    dict(n,review=dict(n['review'],labels={'Q002':'错位'})),
                    dict(n,review=dict(n['review'],sources={'Y':'未抽中'}))]:
            with self.assertRaises(ValueError):
                self.build(d,obj)
        self.man['A']['run']='different'
        with self.assertRaises(ValueError):
            self.build(d,n)

    def test_no_overwrite_and_fallback(self):
        d,n=self.sample([(1,2)])
        with TemporaryDirectory(dir=Path.cwd()) as td, patch('feishu_chart._fonts',return_value=None):
            dest=Path(td)/'draft.xml'
            (dest.parent/'.presentation-decision.json').write_text('{}')
            draft(d,n,'样例',dest,manifest=self.man)
            x=dest.read_text(encoding='utf8')
            self.assertNotIn('<img',x)
            self.assertIn('子维度',x)
            with self.assertRaises(ValueError):
                draft(d,n,'样例',dest,manifest=self.man)
            self.assertEqual(x,dest.read_text(encoding='utf8'))

    def test_navigation_checks_content_and_targets(self):
        x='<title>标题</title><p><b>案例索引　</b>Q002 · Q001</p><h2>Q002｜一</h2><h2>Q001｜二</h2>'
        live=x.replace('<p>','<p id="Index">').replace('<h2>Q002','<h2 id="first">Q002').replace('<h2>Q001','<h2 id="second">Q001')
        result=audit(x,live,URL)
        self.assertEqual(result['block_id'],'Index')
        self.assertIn(URL+'#first',result['navigation'])
        linked=live[:live.index('<p ')] + result['navigation'] + live[live.index('</p>')+4:]
        linked=linked.replace('<p>','<p id="NewIndex">')
        self.assertEqual(audit(x,linked,URL)['verified_links'],2)
        for bad in [linked.replace('#first','#second'),live.replace('标题','别人改了'),x]:
            with self.assertRaises(ValueError):
                audit(x,bad,URL)


if __name__=='__main__':
    unittest.main(verbosity=2)
