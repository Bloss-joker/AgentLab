import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import engine


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.raw = engine.run(engine.prepare({'suite':'calendar'}))

    def test_paired_regression(self):
        result=engine.report(self.raw)
        self.assertEqual(result['changes']['fixed'],2)
        self.assertEqual(result['changes']['regressed'],1)
        self.assertEqual(result['stats']['v2']['passed'],5)
        self.assertEqual(result['gate'],'fail')

    def test_views_do_not_mutate_evidence(self):
        before=json.dumps(self.raw)
        for level in engine.LEVELS:
            info=engine.report(self.raw,level)
            obs=info['rows'][0]['results']['v1']['observation']
            self.assertEqual('trace' in obs,level!='reply')
            self.assertEqual('state' in obs,level=='state')
        self.assertEqual(json.dumps(self.raw),before)
        self.assertEqual(engine.report(self.raw,'reply')['stats']['v2']['passed'],0)

    def test_persistence(self):
        with tempfile.TemporaryDirectory() as tmp:
            file=Path(tmp)/'tmp.db'
            history=engine.History(file)
            history.save(self.raw)
            reopened=engine.History(file)
            self.assertEqual(reopened.recent()[0]['id'],self.raw['id'])
            self.assertEqual(reopened.load(self.raw['id']),self.raw)

    def test_http_black_box_never_uses_self_reported_state(self):
        with patch('engine.invoke',return_value={'reply':'收到','state':{'made':True}}):
            test=engine.prepare({'suite':'http','v1':'http://localhost:8999/chat','token':'NoStoreSecret',
                                 'cases':[{'prompt':'请求一','contains':['收到']},{'prompt':'请求二'}]})
            raw=engine.run(test)
        public=engine.report(raw)
        self.assertNotIn('NoStoreSecret',json.dumps(raw))
        self.assertNotIn('made',json.dumps(raw))
        self.assertEqual(public['stats']['v1']['coverage'],50)
        self.assertEqual(public['gate'],'unknown')
        with self.assertRaises(ValueError):
            engine.report(raw,'state')

    def test_http_failure_is_inconclusive(self):
        with patch('engine.invoke',side_effect=ValueError('接口无响应')):
            test=engine.prepare({'suite':'http','v1':'http://localhost:8999/chat',
                                 'cases':[{'prompt':'请求','contains':['确认']}]})
            self.assertEqual(engine.report(engine.run(test))['gate'],'unknown')

    def test_reject_own_port(self):
        with self.assertRaises(ValueError):
            engine.prepare({'suite':'http','v1':'http://localhost:8765/chat','cases':[{'prompt':'test'}]},8765)

    def test_validation(self):
        for data in ([],[{}],[{'id':'XX','prompt':'a'},{'id':'XX','prompt':'b'}],[{'prompt':'a','rules':['no_write']}]):
            with self.assertRaises(ValueError):
                engine.parse_cases(data)
