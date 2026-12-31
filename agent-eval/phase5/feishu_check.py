"""Read-only check against docs +fetch XML. Return at most one local navigation patch."""
import argparse
import json
from pathlib import Path
import re
from xml.etree import ElementTree as ET


def audit(draft, remote, url):
    if not re.fullmatch(r'https://[\w.-]+\.(?:feishu\.cn|larksuite\.com)/docx/[A-Za-z0-9]+',url):
        raise ValueError('请使用新文档的飞书基础 URL')
    local,live = (ET.fromstring('<doc>'+x+'</doc>') for x in (draft,remote))
    def text(x):
        return ''.join(''.join(x.itertext()).split())
    def signature(root):
        return [(e.tag,text(e),e.get('done')) for e in root.iter() if e.tag in
                ('title','h1','h2','p','th','td','table','img','callout','checkbox')]
    if signature(local)!=signature(live):
        raise ValueError('正文、数据或结构有差异，请人工检查，不自动替换')
    images = live.findall('img')
    if any(not (im.get('src') or im.get('token')) for im in images):
        raise ValueError('图片尚未绑定')
    result = dict(tables=len(live.findall('table')),images=len(images),tasks=len(live.findall('checkbox')))
    rows = [p for p in live.findall('p') if text(p).startswith('案例索引')]
    if not rows:
        return result
    items = [(text(h).split('｜')[0],h.get('id')) for h in live.findall('h2')
             if re.match(r'Q\d+｜',text(h))]
    codes = [k for k,_ in items]
    if len(rows)!=1 or not codes or len(codes)!=len(set(codes)) or text(rows[0])!='案例索引'+'·'.join(codes):
        raise ValueError('索引与案例标题不匹配')
    if not all(re.fullmatch(r'[A-Za-z0-9]+',i or '') for i in [rows[0].get('id'),*(v for _,v in items)]):
        raise ValueError('缺少真实区块 ID')
    targets = [(k,url+'#'+i) for k,i in items]
    links = [(text(e),e.get('href')) for e in rows[0].iter('a')]
    if links:
        if links!=targets:
            raise ValueError('链接未指向对应案例')
        result['verified_links'] = len(links)
    else:
        node = ET.Element('p')
        ET.SubElement(node,'b').text='案例索引　'
        for i,(key,target) in enumerate(targets):
            link = ET.SubElement(node,'a',href=target)
            link.text = key
            if i+1<len(targets):
                link.tail = ' · '
        result.update(block_id=rows[0].get('id'),navigation=ET.tostring(node,encoding='unicode'))
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('draft',type=Path)
    parser.add_argument('remote',type=Path,help='仅本次 docs +fetch --detail full 的 data.document.content')
    parser.add_argument('--url',required=True)
    args=parser.parse_args()
    try:
        print(json.dumps(audit(args.draft.read_text(encoding='utf-8-sig'),
                               args.remote.read_text(encoding='utf-8-sig'),args.url),ensure_ascii=False))
    except (ValueError,ET.ParseError,OSError) as exc:
        parser.exit(1,'停止：'+str(exc)+'\n')
