"""No CLI, network, real transcripts, database or Phases 1–4 service dependencies."""
from copy import deepcopy
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'agent-eval/phase5'))
from analyze import digest, kind, workbook_inputs
from feishu import build, draft
from feishu_chart import comparison


def fixture(pairs):
    run = dict(title='样例 对话专项',version='P4-x',run='RAW_RUN',review='轻量',
               models=['reply-model'],judge='judge-model')
    rows = [dict(group='A',id=f'RAW_CASE_{i}',human=h,judge=j,
                 reply='已审摘录<source/> & 其他私有内容', feedback='RAW_FEEDBACK',
                 conversation=[dict(role='user',text='历史秘密'),dict(role='user',text='本轮提问')],
                 scale={'子维度':'具体性'},reason='RAW_REASON',rationale='RAW_REVIEW')
            for i,(h,j) in enumerate(pairs)]
    data = dict(mode='pilot',runs={'A':run},rows=rows)
    notes = dict(snapshot=digest(data),decision='复核',actions=['复测'],findings={'A':'待讨论'},
                 cases=[dict(group='A',id=r['id'],quote='已审摘录<source/> &',why='争议',fix='建议',
                             title='场景') for r in rows if kind(r) not in ('正常对照','未配对')])
    return data, notes


def parse(data, notes):
    xml,chart=build(data,notes,'样例',Path('chart.png'))
    return ET.fromstring('<doc>'+xml+'</doc>'),chart


class TestFeishu(unittest.TestCase):
    def test_matrix_and_queue_use_excel_codes(self):
        d,n=fixture([(2,2),(2,1),(0,2),(1,1),(0,1),(None,1)])
        n['cases'].pop(0)
        doc,chart=parse(d,n)
        self.assertIsNone(chart)
        tables=doc.findall('table')
        actual=[cell.find('p').text for cell in tables[0].findall('tbody/tr/td')]
        self.assertEqual(actual,['2/5（40.0%）','2/6（33.3%）','2/5（40.0%）','3/5（60.0%）'])
        matrix=tables[2].findall('tbody/tr')
        codes=lambda row,i: row.findall('td')[i].findall('p')[-1].text
        self.assertEqual([codes(m,i) for m in matrix for i in (1,2)],
                         ['Q001','Q002','Q003','Q004 · Q005'])
        detail=workbook_inputs(d,n,'样例')['records']
        ids=[tr.find('td/p').text for tr in tables[-1].findall('tbody/tr')]
        self.assertEqual(ids[0],'Q004')
        self.assertCountEqual(ids,[r['code'] for r in detail[1:]])
        self.assertEqual([t.get('done') for t in doc.findall('checkbox')],['false'])

    def test_source_text_is_not_active_content_or_a_dump(self):
        d,n=fixture([(1,1)])
        n['cases'][0]['question']='本轮提问'
        n['decision']='</p><img path="@./x"/><p>'
        with patch('feishu.comparison',return_value=None):
            doc,_=parse(d,n)
        text=''.join(doc.itertext())
        for needle in ('RAW_', '历史秘密','其他私有内容'):
            self.assertNotIn(needle,text)
        self.assertIn('已审摘录<source/> &',text)
        self.assertIn('本轮提问',text)
        self.assertFalse(doc.findall('.//source') or doc.findall('.//img'))

    def test_stale_or_unverified_excerpt_cannot_publish(self):
        d,n=fixture([(1,1)])
        for field,value in [('question','历史秘密'),('quote','编造')]:
            altered=deepcopy(n)
            altered['cases'][0][field]=value
            with self.assertRaises(ValueError):
                parse(d,altered)
        d['rows'][0]['human']=2
        with self.assertRaises(ValueError):
            parse(d,n)

    def test_empty_or_one_sided_does_not_invent_pairs(self):
        for pairs in [[(None,2),(None,0)],[(None,None)],[(2,None),(None,2)]]:
            d,n=fixture(pairs)
            d['mode']='formal'
            n['snapshot']=digest(d)
            doc,chart=parse(d,n)
            self.assertIsNone(chart)
            self.assertNotIn('0/0',''.join(doc.itertext()))
            self.assertNotIn('人机校准',doc.find('title').text)
            self.assertEqual([cell.text for cell in doc.findall('table')[0].findall('tbody/tr/td/p')][-2:],['—','—'])

    def test_normal_and_chart_fallback(self):
        d,n=fixture([(2,2)])
        with patch('feishu.comparison',return_value=None):
            doc,_=parse(d,n)
        self.assertEqual(len(doc.findall('table')),3)
        self.assertFalse(doc.findall('img'))
        self.assertEqual(doc.findall('table')[1].find('tbody/tr/td/p').text,'对话')
        self.assertNotIn('待复核',''.join(doc.itertext()))

    def test_chart_length_encodes_rate_not_number(self):
        d,n=fixture([(2,1),(2,2)])
        groups=workbook_inputs(d,n,'样例')['groups']
        image=comparison(groups)
        if image is None:
            self.skipTest('Pillow or CJK fonts missing; table fallback tested separately')
        self.assertEqual(image.getpixel((900,147)),image.getpixel((365,147)))
        self.assertNotEqual(image.getpixel((900,197)),image.getpixel((365,197)))
        self.assertEqual(parse(d,n)[0].find('img').get('path'),'@./chart.png')

    def test_new_draft_only(self):
        d,n=fixture([(None,2)])
        with TemporaryDirectory(dir=Path.cwd()) as td:
            root=Path(td)
            dest=root/'draft.xml'
            with self.assertRaises(ValueError):
                draft(d,n,'示例',dest)
            (root/'.presentation-decision.json').write_text('{}')
            draft(d,n,'示例',dest)
            before=dest.read_bytes()
            with self.assertRaises(ValueError):
                draft(d,n,'示例',dest)
            self.assertEqual(dest.read_bytes(),before)


if __name__=='__main__':
    unittest.main(verbosity=2)
