"""One personal Feishu document per automation batch. No Drive sharing or raw attachments."""
import json
import re
import shutil
import subprocess
from xml.etree import ElementTree as ET

from core import tasks
from core.files import digest, dump, require
from phase5.feishu_check import audit


def cli(folder,*args):
    tool = shutil.which('lark-cli')
    require(tool,'缺少飞书 CLI')
    p = subprocess.run([tool,*args],cwd=folder,capture_output=True,encoding='utf8',timeout=120)
    require(p.returncode==0,'飞书命令失败，请检查登录、权限及网络')
    return json.loads(p.stdout)


def account(folder):
    # Bind the local identity without a network call. Creation/fetch require server-side user auth.
    status = cli(folder,'auth','status','--json')
    user = status.get('identities',{}).get('user',{})
    require(user.get('openId') and status.get('appId'),'飞书个人用户身份未核实')
    return digest([status['appId'],user['openId']])


def inspect(folder):
    manifest = tasks.unique_json(folder/'交付清单.json')
    refs = {r['path']:r for r in manifest['files']}
    state = tasks.unique_json(tasks.checked(folder,refs['飞书草稿状态.json']))
    rel = state['draft']
    require(state['status']=='passed' and not state.get('diagnostics')
            and re.fullmatch(r'draft_[\w-]+_folder/draft\.xml',rel),'飞书本地预检未通过')
    path = tasks.checked(folder,refs[rel])
    require(path.parent.parent==folder.resolve(),'草稿越界')
    xml = path.read_text(encoding='utf8')
    doc = ET.fromstring('<doc>'+xml+'</doc>')
    for node in doc.iter():
        require(node.tag in ('doc','title','h1','h2','p','b','img','checkbox','callout','table','colgroup',
                            'col','thead','tbody','tr','td','th') and not {'href','src','url','token'}&node.attrib.keys(),
                '存在未核准的云端资源')
        if node.tag=='img':
            image = rel.rsplit('/',1)[0]+'/rates.png'
            require(node.get('path')=='@./'+image and tasks.checked(folder,refs[image])==path.parent/'rates.png',
                    '仅可附带本报告的达标率图')
        else:
            require('path' not in node.attrib,'额外资源无法发布')
    text = ''.join(doc.itertext())
    require(not re.search(r'(?i)(?:https?://|[a-z]:[/\\]|/users/|/home/|(?:bearer\s+|sk-)[\w.-]{8,}|'
                          r'[\w.+-]+@[\w.-]+\.\w+|(?<!\d)1[3-9]\d{9}(?!\d)|\b[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}\b)',text),
            '疑似含敏感内容，先脱敏，仅交付本地版')
    return manifest,rel,xml


def publish(folder,ledger,identity):
    manifest,rel,xml = inspect(folder)
    require(not manifest['sandbox'] and identity and account(folder)==identity,'隔离交付或飞书身份不符')
    token = digest([identity,manifest['notes'],xml])
    receipt = ledger/'飞书创建回执.json'
    marker = ledger/'飞书提交占位.json'
    if not receipt.exists():
        require(not marker.exists(),'创建状态未知，核查个人空间，不重复新建')
        args = ('docs','+create','--as','user','--doc-format','xml','--content','@./'+rel)
        dry = cli(folder,*args,'--dry-run')
        require(dry.get('ok') and dry.get('dry_run') and dry.get('identity')=='user','飞书创建预演失败')
        dump(marker,dict(key=token,at=tasks.now()))
        created = cli(folder,*args)
        require(created.get('ok') and created.get('identity')=='user','创建状态待核实')
        d = created['data']['document']
        dump(receipt,dict(key=token,id=d['document_id'],url=d['url'],revision=d.get('revision_id'),
                          warning=bool(created['data'].get('warnings') or created['data'].get('tips'))))
    saved = tasks.unique_json(receipt)
    url = saved['url']
    require(saved['key']==token and re.fullmatch(r'https://[\w.-]+\.feishu\.cn/docx/[a-zA-Z0-9]+',url)
            and url.endswith('/'+saved['id']),'已创建另一版本，禁止重复创建')
    fetched = cli(folder,'docs','+fetch','--as','user','--doc',url,'--doc-format','xml','--detail','full')
    require(fetched.get('ok') and fetched.get('identity')=='user','文档已创建，待回读')
    remote = fetched['data']['document']
    require(remote['document_id']==saved['id'],'回读文档不符')
    checked = audit(xml,remote['content'],url)
    return dict(published=True,verified=True,url=url,revision=remote['revision_id'],**checked,
                warning=saved['warning'] or bool(fetched['data'].get('warnings')))
