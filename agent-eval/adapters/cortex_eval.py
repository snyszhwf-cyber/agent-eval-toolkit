"""Thin loopback client. Execution goes through Cortex; the frozen Run is checked by task_io."""
from contextlib import ExitStack
from http.client import HTTPConnection, HTTPException
import json
import time
from urllib.parse import quote, urlsplit
from uuid import uuid4

from adapters import router
from core import tasks
from core.checks import can_advance, judge_pair, label, layout, pending, reconcile, scope
from core.files import digest, require
from task_io import preflight_receipt, verify


class Cortex:
    def __init__(self, port=4310):
        require(0 < port <= 65535, '本地端口无效')
        self.port = port

    def request(self, path, data=None, *, upload=False):
        # No proxy, redirects, persisted credentials or raw error-body logging.
        conn = HTTPConnection('127.0.0.1', self.port, timeout=30)
        body, headers = None, {}
        if data is not None:
            body = json.dumps(data, ensure_ascii=False).encode()
            headers['Content-Type'] = 'application/json'
            if upload:
                boundary = uuid4().hex
                headers['Content-Type'] = 'multipart/form-data; boundary='+boundary
                body = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="cases.json"\r\n'
                        'Content-Type: application/json\r\n\r\n').encode()+body+f'\r\n--{boundary}--\r\n'.encode()
        try:
            conn.request('GET' if data is None else 'POST', '/api/v1/'+path, body, headers)
            res = conn.getresponse()
            require(res.status in (200,201,202), f'Cortex {path.split("?")[0]}：HTTP {res.status}，先核查，不重发')
            return json.loads(res.read())
        except (HTTPException, OSError, json.JSONDecodeError) as exc:
            raise ValueError(f'Cortex 请求未确认：{path.split("?")[0]}，请查原任务，不重发') from exc
        finally:
            conn.close()

    def items(self, path):
        seen, cursor = set(), ''
        while cursor not in seen:
            seen.add(cursor)
            page = self.request(path+'?limit=50'+('&cursor='+quote(cursor,safe='') if cursor else ''))
            yield from page['items']
            cursor = page.get('nextCursor')
            if not cursor:
                return
        raise ValueError('平台分页游标重复')

    def configs(self):
        # Never return the URL, auth object, headers or raw config to the CLI.
        for path, key in [('endpoint-configs','urlTemplate'),('llm-configs','baseUrl')]:
            for item in self.items(path):
                cfg = self.request(path+'/'+label(item['id']))
                definition = cfg['definition']
                url = urlsplit(definition.get(key,''))
                host = url.hostname if url.scheme in ('http','https') else None
                # Cortex's native Gemini client uses the GenAI developer API, not an OpenAI baseUrl.
                if (cfg['kind']=='LLM' and definition.get('providerType')=='GOOGLE_GEMINI'
                        and 'baseUrl' not in definition and 'apiKey' in definition):
                    host = 'generativelanguage.googleapis.com'
                info = dict(id=item['id'], kind=cfg['kind'], name=cfg['name'], hash=cfg['semanticHash'],
                            host=host, judge=definition.get('model'))
                if (definition.get('urlTemplate')==router.URL and definition.get('method')=='POST'
                        and definition.get('bodySelector')=='/request_body'):
                    info['adapter'] = router.MODE
                yield info

    def selection(self, limits):
        configs = list(self.configs())
        def one(kind, fingerprint):
            found = [c for c in configs if c['kind']==kind and c['hash']==fingerprint]
            require(len(found)==1, kind+' 配置缺失、变化或不唯一')
            dest = found[0]['host']
            allowed = limits['destinations']
            require(dest and (dest in allowed or ('local' in allowed and dest in ('localhost','127.0.0.1','::1'))),
                    kind+' 数据去向不明或不在授权内，需核实主机名')
            return found[0]
        endpoint = one('ENDPOINT',limits['endpoint_hash'])
        require(endpoint.get('adapter')==limits.get('adapter'), '适配端点与确认范围不符')
        evaluator = one('LLM',limits['evaluator_hash'])
        require(evaluator['judge']==limits['judge'], '裁判模型变化')
        return dict(endpointConfigId=endpoint['id'], evaluatorConfigId=evaluator['id'])

    def ensure_prompt(self, prompt):
        path = 'llm-rubric-prompts'
        for item in self.items(path):
            actual = self.request(path+'/'+label(item['id']))['definition']
            if actual['promptKey']==prompt['definition']['promptKey']:
                require(actual==prompt['definition'], '已注册同 Key 的不同裁判 Prompt，禁止覆盖')
                return
        self.request(path,prompt)

    def new_suite(self, name, cases):
        suite = self.request('test-suites',dict(name=name,description='Agent Eval · 独立专项卷'))
        require(suite['caseCount']==0 and suite['revision']==0, '不能替换已有卷')
        sid = label(suite['id'])
        path = 'test-suites/'+sid+'/import?expectedRevision=0'
        for dry in (True,False):
            result = self.request(path+('&dryRun=true' if dry else ''),cases,upload=True)
            require(result['count']==len(cases) and result['suite']['id']==sid
                    and result['suite']['caseCount']==(0 if dry else len(cases)), '平台导入数量或卷不符')
        return sid


def retry_allowed(run, limits, execution, size, items):
    return (run['status']=='FAILED' and run['errorCode']=='EVALUATION_STAGE_FAILED'
            and run['canRetryEvaluation'] is True and run['rest']['succeeded']==size
            and len(execution['retries']) < limits['max_retries']
            and 2*items+sum(execution['retries'].values())+size <= limits['max_calls'])


def preflight_only(run, size):
    """The platform emits this diagnostic before claiming Evaluation, never during grading."""
    return (run.get('status')=='FAILED' and run.get('stage')=='DONE'
            and run.get('errorCode')=='EVALUATION_STAGE_FAILED'
            and isinstance(run.get('errorMessage'),str)
            and run['errorMessage'].endswith('（EVALUATION_PREFLIGHT_PROMPTFOO）')
            and run.get('canRetryEvaluation') is True and run.get('cancelRequestedAt') is None
            and run.get('rest')==dict(total=size,completed=size,succeeded=size,error=0)
            and run.get('evaluation')==dict(total=size,completed=0,passed=0,failed=0,error=0,notEvaluated=0))


def bind(folder, doc, tag, rid, db):
    doc['progress'][tag]['runs'] = [label(rid)]
    verify(doc,folder,dbpath=db)
    tasks.save(folder,doc)


def execute(api, folder, doc, db, *, wait=600, smoke_only=False, auto=False):
    """One foreground pass. No scheduler. Reserve every mutation before crossing the HTTP boundary."""
    with ExitStack() as listeners:
        return _execute(api,folder,doc,db,wait,smoke_only,listeners,auto)


def _execute(api, folder, doc, db, wait, smoke_only, listeners, auto):
    plan = doc['plan']
    require(not doc.get('closure'), '本轮已结项，不再执行')
    require(plan['protocol']=='phase4' and plan['kind'] in ('new','retest') and plan['human'] in ('none','planned'),
            '仅支持已确认的新取答任务；不重跑历史、不绕过盲评')
    approval = doc['approval']
    require(approval and approval['action'] in ('execute','smoke'), '缺少本次执行确认')
    limits, tags = scope(plan['scope']), layout(plan)
    require(not limits.get('adapter') or wait>0, '适配模式需前台等待取答，不能使用 --wait 0')
    if approval['action']=='smoke':
        require(smoke_only and approval['only_tag']==next(iter(tags)), '仅授权首批，须使用 --smoke-only')
        limits = dict(limits,max_retries=0)
    require(db.is_file() and wait>=0 and limits['max_calls']>=2*plan['items'], '核对本机库、等待时间和预算')
    before = digest(doc['progress'])
    verify(doc,folder,dbpath=db)
    if before!=digest(doc['progress']):
        tasks.save(folder,doc)
    if doc['stage'] in ('verified','partial','blocked') and all(
            e['state']=='verified' for e in doc['progress'].values()):
        return
    state = doc.setdefault('execution',dict(port=api.port,suites={},starts={},retries={}))
    require(state['port']==api.port, '不能切换执行实例')
    deadline = time.monotonic()+wait
    for tag,(name,keys) in tags.items():
        listeners.close()
        section = plan['sections'][name]
        run_name = 'AE-'+doc['plan_hash'][:20]+'-'+tag
        entry = doc['progress'].get(tag)
        if entry and entry['state']=='verified':
            if not can_advance(plan,entry,pair=judge_pair(doc)) or smoke_only:
                return
            continue
        if smoke_only and not tag.endswith('-smoke'):
            return
        if entry and not entry['runs']:
            # Ambiguous create: never create again. Only bind an exact unique match, then stop.
            sid = state['suites'].get(name)
            hits = [r for r in api.items('runs') if sid and r['suiteId']==sid and r['name']==run_name]
            require(len(hits)==1, '提交结果未知，未找到唯一匹配 Run；不重发')
            bind(folder,doc,tag,hits[0]['id'],db)
            return
        if not entry:
            require(doc['stage']=='confirmed' and doc['next_tag']==tag, '上批未核验通过，不启动余量')
            selection = api.selection(limits)
            suites = state['suites']
            if name not in suites:
                suites[name] = None
                tasks.save(folder,doc)
                api.ensure_prompt(tasks.unique_json(folder/section['prompt']['path']))
                suites[name] = api.new_suite(run_name,tasks.unique_json(folder/section['package']['path']))
                tasks.save(folder,doc)
            require(suites[name], '建卷或导入未确认，核对独立卷，不自动重复导入')
            selection.update(suiteId=suites[name])
            if len(section['batches'])>1:
                selection.update(capabilities=[tag])
            preview = api.request('runs/preflight',selection)
            require(preview['caseCount']==len(keys) and preview['rubricPromptKeys']==[section['prompt_key']]
                    and all(preview[k]==v for k,v in selection.items()), '预检题量、筛选或配置不符')
            pending(doc,tag)
            reconcile(doc)
            tasks.save(folder,doc)
            created = api.request('runs',dict(selection,runMode='PIPELINE',name=run_name))
            bind(folder,doc,tag,created['id'],db)
        entry = doc['progress'][tag]
        rid, actual = entry['runs'][0], entry['actual']
        path = 'runs/'+rid
        serving = False
        while True:
            run = api.request(path)
            require(run['id']==rid and run['name']==run_name and run['runMode']=='PIPELINE'
                    and run['suite']['id']==actual['suite']==state['suites'].get(name)
                    and run['suite']['hash']==actual['suiteHash'] and run['suite']['caseCount']==len(keys)
                    and run['endpoint']['configHash']==limits['endpoint_hash']
                    and run['evaluator']['configHash']==limits['evaluator_hash'], 'API 与已核验快照不匹配')
            status = run['status']
            if serving and run['stage']!='REST':
                listeners.close()
                serving = False
            if status in ('COMPLETED','COMPLETED_WITH_ERRORS','CANCELED','CANCELLED','INTERRUPTED','FAILED'):
                verify(doc,folder)
                tasks.save(folder,doc)
                if status!='FAILED':
                    break
                if tag not in state['starts'] or tag in state['retries'] or 'preflight_resume' in state:
                    return
                if (auto and limits.get('resume_preflight') and not smoke_only
                        and approval['action']=='execute' and doc.get('automation')
                        and approval['record']=='auto-'+doc['automation']['group']
                        and not state['retries'] and preflight_only(run,len(keys))):
                    require(api.selection(limits)==dict(endpointConfigId=actual['endpoint'],
                            evaluatorConfigId=actual['evaluator']),'预检恢复前配置已变化')
                    # Reserved with starts below, before the revision-guarded POST. No new REST stage.
                    state['preflight_resume'] = preflight_receipt(folder,doc,tag,run)
                elif retry_allowed(run,limits,state,len(keys),plan['items']):
                    # Legacy, separately budgeted retry of an already attempted evaluation.
                    for key in keys:
                        output = api.request(path+'/cases/'+quote(key,safe=''))['providerOutput']
                        require(output.get('ok') is True and output.get('resolved_config',{}).get('model')==limits['model'],
                                '原回复缺失或模型漂移，不能恢复评分')
                    state['retries'][tag] = len(keys)
                else:
                    return
            # PIPELINE briefly enters READY at each automatic handoff. Never start those stages.
            if status=='FAILED' or (status=='READY' and run['stage']=='REST'):
                revision = run['lockRevision']
                require(tag not in state['starts'] or (status=='FAILED' and state['starts'][tag]!=revision),
                        '启动结果未知，先核查原 Run，不重复启动')
                if status=='READY' and limits.get('adapter'):
                    require(api.selection(limits)['endpointConfigId']==actual['endpoint'], '适配配置已变化')
                    cases = tasks.unique_json(tasks.checked(folder,section['package'],internal=True))
                    bodies = [c['vars']['request_body'] for c in cases if c['metadata']['case_id'] in keys]
                    require(len(bodies)==len(keys),'适配批次输入不符')
                    listeners.enter_context(router.serve(bodies,limits['model']))
                    serving = True
                state['starts'][tag] = revision
                tasks.save(folder,doc)
                api.request(path+'/start',dict(expectedRevision=revision))
            # Do not terminate the endpoint mid-batch just because polling time expired.
            if serving:
                time.sleep(1)
                continue
            if time.monotonic()>=deadline:
                verify(doc,folder)
                tasks.save(folder,doc)
                return
            time.sleep(min(1,max(0,deadline-time.monotonic())))
        if doc['stage']!='confirmed' or smoke_only or time.monotonic()>=deadline:
            return
