"""Offline case and workbook check, with optional loopback-only Eval checks. No generation."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json, os, sys, subprocess, shutil, argparse, socket
home=Path(__file__).resolve().parent
scripts=home/'agent-eval'/'scripts'
env={**os.environ,'PYTHONUTF8':'1'}
def run(tool,*args):
    p=subprocess.run([sys.executable,'-B',scripts/tool,*map(str,args)],cwd=home,env=env,capture_output=True,encoding='utf8',errors='replace',timeout=120)
    if p.returncode:
        print('未通过',tool, (p.stderr or p.stdout)[-650:] if tool!='execute.py' else '请检查本机 Cortex Eval 端口及服务状态。')
        raise SystemExit(1)
    # Excel 校验会先打印回读日志，最后一段才是命令的 JSON 回执。
    result=p.stdout.strip()
    if tool=='prepare.py':
        result=result[result.rfind('\n{')+1:]
    try:
        return json.loads(result)
    except json.JSONDecodeError:
        sys.exit(f'{tool} 已退出，无法解析末尾的 JSON 回执，请检查版本与输出。')
def check_port(port):
    try:
        with socket.create_connection(('127.0.0.1',port),timeout=1):return True
    except OSError:return False
ap=argparse.ArgumentParser(description=__doc__)
ap.add_argument('--local',action='store_true',help='增加本机 Eval 配置只读检查及 Main 端口检查')
ap.add_argument('--port',type=int,default=4310)
ap.add_argument('--synthetic',action='store_true')
args=ap.parse_args()
if sys.version_info<(3,11):sys.exit('请改用 Python 3.11 以上版本，优先选用 Codex 自带的 Python。')
from importlib.util import find_spec
for dep in ('PIL','openpyxl'):
    if not find_spec(dep):sys.exit('缺少 '+dep+'，请使用当前解释器执行 python -m pip install -r requirements.txt')
asset=home/'评测资产库/版本/v1.1'
synthetic=args.synthetic
if not synthetic and not (asset/'文件指纹.json').is_file():
    sys.exit('未找到授权题库 v1.1 的文件指纹。仅验证演示环境时请显式添加 --synthetic。')
if synthetic:
    from toolkit import library
    space=TemporaryDirectory(prefix='synthetic-check-')
    asset=Path(space.name)/'demo'/'v1'
    library(asset)
    print('未加载授权项目题库，使用合成数据。')
d=run('pool.py',asset,'audit')
print('题库校验通过',d['count'],'条，',d['families'],'个故事')
print('飞书 CLI', '可用，未验证账号权限' if shutil.which('lark-cli') else '未找到，不影响本地评分')
repo=home.parent/'cortex-eval'
if not (repo/'packages/contracts/src/resource-api-contracts.ts').is_file():
    sys.exit('请将 agent-eval-toolkit 文件夹和完整的 cortex-eval 源码目录并排放置。')
with TemporaryDirectory(prefix='agent-eval-check-') as temp:
    td=Path(temp)
    cfg=dict(project='Loona',ability='自然口语化',author='offline-example',channel='text-final',context='draft',
        principle='用户可以结束本轮对话。',goal='看明确收尾时的接话节奏。',rule='让对方自然离开。',exclude='实体动作与语音。',
        total=1,smoke=None,mode='standard',human='planned',allow_synthetic=False,
        groups=[dict(tag='接话节奏',focus='及时收尾',good='好，路上小心！',bad='再聊五分钟吧。',count=1,multi=0)])
    (td/'design.json').write_text(json.dumps(cfg,ensure_ascii=False),encoding='utf8')
    row=['SIM-2-0-0' if synthetic else 'CHAT-ZH-034','接话节奏','基础','','','','先这样','简短道别让用户赶车','虽道别却额外给长串叮嘱','继续要求用户聊天']
    (td/'test.tsv').write_text('\t'.join('id tag level scene story dialogue cue high mid low'.split())+'\n'+'\t'.join(row)+'\n',encoding='utf8')
    r=run('prepare.py','--library',asset,'--root',td/'tasks','draft','offline-example',td/'design.json',td/'test.tsv','--sheet')
    if r['stage']!='review_pending' or not list((td/'tasks').rglob('*.xlsx')):sys.exit('离线验证未生成预期审核材料。')
    print('离线组卷、评分标准、Cortex 导入格式解析和 Excel 审核表生成通过。')
if args.local:
    cfg=run('execute.py','--port',args.port,'configs')
    print('Eval 配置可读，取答端点',sum(c.get('kind')=='ENDPOINT' for c in cfg),'个，裁判',sum(c.get('kind')=='LLM' for c in cfg),'个。')
    print('本地 router-v1 适配端点', '已找到' if any(c.get('adapter')=='router-v1' for c in cfg) else '未找到，另核对是否使用直连。')
    main_ready=check_port(8080)
    db_ready=(repo/'.cortex-eval/db/cortex-eval.sqlite3').is_file()
    print('Main 默认端口 8080', '有监听' if main_ready else '未发现监听，请确认实际服务。')
    print('Eval 默认数据库', '存在' if db_ready else '未发现，请核实实际数据库路径。')
    if not all(any(c.get('kind')==kind for c in cfg) for kind in ('LLM','ENDPOINT')) or not main_ready or not db_ready:
        sys.exit('默认本机环境缺项，请核对上方配置、端口和数据库。')
print('未发送任何测试题，未调用模型，未写入 Eval 或飞书。实际部署、模型连通性与权限需另核。')
