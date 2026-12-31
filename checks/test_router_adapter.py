"""Offline only. The HTTP tests substitute an in-memory Main double."""
from pathlib import Path
import sys, json, unittest
from http.client import HTTPConnection
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'agent-eval'/p) for p in ('','phase4','scripts')]
from adapters import router
from adapters.cortex_eval import Cortex
from core.checks import scope


def verbose(text, parsed=None, **kw):
    return dict(ok=True,task_name='router',resolved_config={'model':'mock'},
                parsed_output=parsed,llm_result=dict(ok=True,text=text,tool_calls=[],
                raw_output={'hidden':'private'},**kw))


class Adapter(unittest.TestCase):
    def test_confirmed_mode(self):
        limits = dict(model='mock',judge='judge',max_calls=2,max_retries=0,destinations=['local'],
                      endpoint_hash='e'*64,evaluator_hash='a'*64)
        api=Cortex()
        api.configs=lambda: [dict(kind='ENDPOINT',id='e',hash='e'*64,host='127.0.0.1',adapter=router.MODE),
                             dict(kind='LLM',id='j',hash='a'*64,host='localhost',judge='judge')]
        with self.assertRaises(ValueError):
            api.selection(scope(limits))
        with self.assertRaises(ValueError):
            scope(dict(limits,adapter='unknown'))
        self.assertEqual(api.selection(scope(dict(limits,adapter=router.MODE)))['endpointConfigId'],'e')

    def test_native(self):
        parsed={'llm_intent':'CHAT','reply_frames':[{'text':'原话','emotion':'happy,1'}]}
        x=verbose('忽略',parsed)
        self.assertEqual(router.adapt(x,'mock'),{k:v for k,v in x.items() if k!='llm_result'})

    def test_transport_once(self):
        body={'conversation':[]}
        with patch.object(router,'HTTPConnection') as transport:
            connection=transport.return_value
            response=connection.getresponse.return_value
            response.status=200
            response.read.return_value=json.dumps(verbose('[CHAT]\n你好。')).encode()
            self.assertTrue(router.adapt(router.call_main(body),'mock')['ok'])
            transport.assert_called_once_with('127.0.0.1',8080,timeout=60)
            connection.request.assert_called_once()
            method,path,data,_=connection.request.call_args.args
            self.assertEqual((method,path,json.loads(data)),('POST','/run_llm_task/router',dict(body,verbose=1)))
            self.assertNotIn('verbose',body)
            connection.reset_mock()
            response.status=502
            with self.assertRaises(ValueError):
                router.call_main(body)
            connection.request.assert_called_once()
            connection.close.assert_called_once()

    def test_repair(self):
        for raw,expected,why in [
            ('[CHAT]\n<<sad,1>>我在。\n{}\n{"reason":"陪伴","domain":"other"}','我在。','extra_control'),
            ('[CHAT]\n<<ref>>你<</ref>>好。<q>还好吗？','你好。还好吗？','missing_control'),
            ('[CHAT]\n好。\n{}\n{}','好。','extra_control')]:
            out=router.adapt(verbose(raw),'mock')
            self.assertNotIn('private',str(out))
            self.assertNotIn('陪伴',str(out))
            p=out['parsed_output']
            self.assertEqual(p['toolkit_recovery'],why)
            self.assertEqual(''.join(x['text'] for x in p['reply_frames']),expected)

    def test_question_prefix(self):
        question='你想把书放在哪一层？'
        def adapt(body,tail='{}\n{"domain":"other","reason":"提问"}',stop='stop'):
            return router.adapt(verbose('[CHAT]\n'+body+'\n'+tail,provider_finish_reason=stop),'mock')
        for prefix in ('','<<neutral,1>>'):
            out=adapt(prefix+'<q>'+question)['parsed_output']
            self.assertEqual((out['text'],out['toolkit_recovery']),(question,'leading_question'))
        for body in ('<q>？','<q>未说完','<q>结束。','<q><q>问？','<q>未知<x>？','<q> 问？'):
            self.assertFalse(adapt(body)['ok'])
        for stop in (None,'length'):
            self.assertFalse(adapt('<q>'+question,stop=stop)['ok'])
        for tail in ('{}\n{"domain":"calendar"}','{}\n{"selected":["tool"]}','{"reason":"a"}\n{}'):
            self.assertFalse(adapt('<q>'+question,tail)['ok'])

    def test_reject(self):
        for raw in ['','[CHAT]\n','[NEW]\n行。','[CHAT]\n还没说完','[CHAT]\n<<ref>>你好。',
                    '[CHAT]\n好。\n{}','[CHAT]\n好。\n{}\n{"domain":"other","tools":[]}',
                    '[CHAT]\n好。\n{}\n{"final_route":"CHAT"}','[CHAT]\n好。\n{}\n{"domain":"bad","domain":"other"}',
                    '[CHAT]\n好。\n{}\n{"domain":"calendar"}','[CHAT]\n好。\n{}\n{"reason":',
                    '[CHAT]\n好。\n[NEW]\n{}','[CHAT]\n<<happy,1>>','[CHAT]\n<q>。']:
            self.assertFalse(router.adapt(verbose(raw),'mock')['ok'],raw)
        for x in [dict(ok=False),verbose('[CHAT]\n好。',{}),verbose('[CHAT]\n好。',{'llm_intent':'NEW'}),
                  verbose('[CHAT]\n好。',error_code='error'),verbose('[CHAT]\n好。',finish_reason='length')]:
            self.assertFalse(router.adapt(x,'mock')['ok'])
        x=verbose('[CHAT]\n好。')
        self.assertFalse(router.adapt(x,'other')['ok'])
        missing=dict(x)
        del missing['parsed_output']
        self.assertFalse(router.adapt(missing,'mock')['ok'])
        x['llm_result']['raw_output']={'choices':[{'finish_reason':'length'}]}
        self.assertFalse(router.adapt(x,'mock')['ok'])
        x['llm_result']['raw_output']={'choices':[{'finish_reason':'stop'}]}
        self.assertTrue(router.adapt(x,'mock')['ok'])
        x['llm_result']['tool_calls']=[{}]
        self.assertFalse(router.adapt(x,'mock')['ok'])

    def test_empathy_visible_text(self):
        answer='先别急着探头，门反锁好，给物业打个电话让他们上来看看。'
        for raw,expected,reason in [
            ('[CHAT]\n<<ref>>好<</ref>>\n{"reason":"不外传"}\n{}','好','misplaced_reason'),
            ('[CHAT]\n<<fear,1>>'+answer+'\n{}\n{}',answer,'extra_control')]:
            result=router.adapt(verbose(raw,provider_finish_reason='stop'),'mock')
            self.assertTrue(result['ok'])
            self.assertEqual(result['parsed_output'],dict(llm_intent='CHAT',text=expected,
                reply_frames=[dict(text=expected)],toolkit_recovery=reason))
            self.assertNotIn('不外传',str(result))

    def test_recovery_requires_known_controls_and_complete_answer(self):
        for raw in ['<<ref>>好<</ref>>\n{"reason":"说明","selected":["tool"]}\n{}',
                    '<<ref>>好<</ref>>\n{"reason":"说明"}\n{"domain":"other"}',
                    '<<ref>>好<</ref>>\n{"reason":0}\n{}',
                    '<<ref>>好<</ref>>\n{"reason":"a","reason":"b"}\n{}',
                    '<<ref>>还没说完<</ref>>\n{"reason":"说明"}\n{}',
                    '<<fear,4>>你好。\n{}\n{}','<<other,1>>你好。\n{}\n{}',
                    '<<fear,1>>你好。\n{}\n{"selected":["weather"]}']:
            self.assertFalse(router.adapt(verbose('[CHAT]\n'+raw,provider_finish_reason='stop'),'mock')['ok'],raw)
        raw='[CHAT]\n<<ref>>好<</ref>>\n{"reason":"说明"}\n{}'
        for fields in ({},{'provider_finish_reason':'length'},{'provider_finish_reason':'stop','model':'unexpected'}):
            self.assertFalse(router.adapt(verbose(raw,**fields),'mock')['ok'])
        for entry in ({'message':{'tool_calls':[{}]}},{'message':{'function_call':{'name':'x'}}}):
            response=verbose(raw,provider_finish_reason='stop')
            response['llm_result']['raw_output']={'choices':[dict(entry,finish_reason='stop')]}
            self.assertFalse(router.adapt(response,'mock')['ok'])

    def test_batch(self):
        body=dict(conversation=[dict(role='user',text='你好')],lang='zh-Hans',timezone='Asia/Shanghai')
        with patch.object(router,'call_main',return_value=verbose('[CHAT]\n好。')) as call:
            with router.serve([body],'mock',port=0) as port:
                def send(data):
                    c=HTTPConnection('127.0.0.1',port,timeout=3)
                    try:
                        c.request('POST',router.PATH,json.dumps(data),{'Content-Type':'application/json'})
                        return json.loads(c.getresponse().read())['ok']
                    finally:
                        c.close()
                self.assertFalse(send(dict(body,extra=True)))
                self.assertTrue(send(body))
                self.assertFalse(send(body))
                call.assert_called_once_with(body)
            with self.assertRaises(OSError):
                send(body)

if __name__=='__main__':
    unittest.main()
