"""Opt-in, one batch, loopback only. Never retries or returns verbose model payloads."""
from contextlib import contextmanager
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
from threading import Lock, Thread

from core.files import digest, require

MODE = 'router-v1'
PORT = 18741
PATH = '/toolkit/router-v1'
URL = f'http://127.0.0.1:{PORT}{PATH}'
REASONS = {'extra_control':'额外控制行','missing_control':'缺少控制行',
           'leading_question':'句首提问标记及额外空控制行',
           'misplaced_reason':'说明行前置，末行为空控制对象','replay':'原回复回放补评'}
LIMIT = 2**20


def _object(pairs):
    result = dict(pairs)
    require(len(result)==len(pairs), '重复字段')
    return result


def recover(raw, *, stopped=False):
    """Extract the visible CHAT body only. Never interpret control values as text."""
    require(isinstance(raw,str) and len(raw)<=16384, '缺少原文或超长')
    lines = raw.splitlines()
    require(len(lines) in (2,4) and lines[0]=='[CHAT]', '非可恢复协议')
    why = 'missing_control'
    if len(lines)==4:
        first,tail = (json.loads(line,object_pairs_hook=_object) for line in lines[2:])
        if first=={}:
            require(isinstance(tail,dict) and set(tail)<={'reason','domain','selected'}
                    and tail.get('selected',[])==[]
                    and tail.get('domain','other')=='other' and isinstance(tail.get('reason',''),str),
                    '未知或有业务含义的控制字段')
            why = 'extra_control'
        else:
            require(stopped and tail=={} and isinstance(first,dict) and set(first)=={'reason'}
                    and isinstance(first['reason'],str), '控制冲突')
            why = 'misplaced_reason'
    # Project only known presentation markup to the text-only judge.
    if lines[1].startswith('<<fear,'):
        require(stopped,'无法确定回复是否生成完整')
    body = re.sub(r'^<<(?:sad|happy|neutral|fear),[012]>>','',lines[1])
    # Cortex persona_expression marks a question at the START of a sentence.
    if body.startswith('<q>'):
        require(stopped and why=='extra_control' and body.endswith(('？','?'))
                and body.count('<q>')==1 and body[3:]==body[3:].strip(), '句首提问不完整')
        body = body[3:]
        why = 'leading_question'
    body = re.sub(r'<<ref>>([^<>\r\n]+)<</ref>>',r'\1',body)
    require(all(part.strip() for part in body.split('<q>')), '空回复片段')
    body = body.replace('<q>','').strip()
    # Unpunctuated acknowledgements must be complete, explicitly delimited utterances.
    short = (stopped and len(lines)==4 and lines[1]=='<<ref>>'+body+'<</ref>>'
             and body in ('好','好的','嗯','行','收到','知道了','明白了'))
    require(re.search(r'\w',body) and not re.search(r'[<>{}\[\]\x00-\x1f]',body)
            and (short or body.endswith(tuple('。！？!?'))), '正文不完整或有未知标记')
    return dict(llm_intent='CHAT',text=body,reply_frames=[dict(text=body)],toolkit_recovery=why)


def failed(reason):
    return dict(ok=False,err_msg='Toolkit Router: '+reason)


def adapt(response, model):
    if (not isinstance(response,dict) or response.get('ok') is not True or response.get('task_name')!='router'
            or 'parsed_output' not in response or response.get('err_msg')):
        return failed('upstream_failure')
    cfg = response.get('resolved_config')
    if not isinstance(cfg,dict) or cfg.get('model')!=model:
        return failed('model_mismatch')
    parsed = response.get('parsed_output')
    if parsed is None:
        result = response.get('llm_result')
        if (not isinstance(result,dict) or result.get('ok') is not True or result.get('tool_calls')!=[]
                or result.get('model',model)!=model or result.get('function_call')
                or result.get('error_code') or result.get('error_msg')
                or result.get('finish_reason') not in (None,'stop')
                or result.get('provider_finish_reason') not in (None,'stop')):
            return failed('invalid_result')
        raw = result.get('raw_output')
        stopped = 'stop' in (result.get('finish_reason'),result.get('provider_finish_reason'))
        if isinstance(raw,dict) and 'choices' in raw:
            choices = raw['choices']
            if (not isinstance(choices,list) or len(choices)!=1 or not isinstance(choices[0],dict)
                    or choices[0].get('finish_reason')!='stop'):
                return failed('incomplete_result')
            message = choices[0].get('message',{})
            if not isinstance(message,dict) or message.get('tool_calls') or message.get('function_call'):
                return failed('invalid_result')
            stopped = True
        try:
            parsed = recover(result.get('text'),stopped=stopped)
        except (ValueError,RecursionError):
            return failed('unrecoverable_chat')
    elif (not isinstance(parsed,dict) or parsed.get('llm_intent')!='CHAT'
          or 'toolkit_recovery' in parsed or not isinstance(parsed.get('reply_frames'),list)
          or not any(isinstance(f,dict) and isinstance(f.get('text'),str) and f['text'].strip()
                     for f in parsed['reply_frames'])):
        return failed('invalid_chat')
    return dict(ok=True,task_name='router',resolved_config=cfg,parsed_output=parsed)


def call_main(body):
    conn = HTTPConnection('127.0.0.1',8080,timeout=60)
    try:
        conn.request('POST','/run_llm_task/router', json.dumps(dict(body,verbose=1)).encode(),
                     {'Content-Type':'application/json'})
        res = conn.getresponse()
        require(res.status==200,'Main HTTP')
        raw = res.read(LIMIT+1)
        require(len(raw)<=LIMIT,'响应过大')
        return json.loads(raw,object_pairs_hook=_object)
    finally:
        conn.close()


@contextmanager
def serve(bodies, model, *, port=PORT, replay=None):
    """Forward only frozen inputs of the approved batch, at most once per input."""
    require(all(isinstance(b,dict) and 'conversation' in b and set(b)<={'conversation','lang','timezone'}
                for b in bodies), '仅支持标准文字对话请求体')
    allowed = {digest(b) for b in bodies}
    require(allowed and len(allowed)==len(bodies), '适配批次空或输入重复')
    if replay is not None:
        require(len(bodies)==1 and isinstance(replay,str) and replay.strip(), '只允许回放一条已核对的回复')
    lock = Lock()

    class Handler(BaseHTTPRequestHandler):
        timeout = 10
        def log_message(self,*args):
            pass

        def do_POST(self):
            try:
                length = int(self.headers.get('Content-Length','0'))
                require(self.path==PATH and self.headers.get('Host')==f'127.0.0.1:{self.server.server_port}'
                        and 0<length<=LIMIT and not self.headers.get('Transfer-Encoding')
                        and self.headers.get_content_type()=='application/json','非法请求')
                body = json.loads(self.rfile.read(length),object_pairs_hook=_object)
                require(isinstance(body,dict), '请求体不是对象')
                with lock:
                    allowed.remove(digest(body))
                if replay is None:
                    output = adapt(call_main(body),model)
                else:
                    output = dict(ok=True,task_name='router',resolved_config=dict(model=model),
                                  parsed_output=dict(llm_intent='CHAT',text=replay,
                                      reply_frames=[dict(text=replay)],toolkit_recovery='replay'))
            except (ValueError,KeyError,TypeError,OSError,HTTPException,RecursionError):
                output = failed('request_rejected_or_unavailable')
            data = json.dumps(output).encode()
            self.send_response(200)
            self.send_header('Content-Type','application/json')
            self.send_header('Content-Length',str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    with ThreadingHTTPServer(('127.0.0.1',port),Handler) as server:
        worker = Thread(target=server.serve_forever,args=(0.05,),daemon=True)
        worker.start()
        try:
            yield server.server_port
        finally:
            with lock:
                allowed.clear()
            server.shutdown()
            worker.join()
