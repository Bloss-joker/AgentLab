import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import engine
from http_adapter import _mapped,validate_mapping


class ExternalTests(unittest.TestCase):
    def setUp(self):
        self.config = {'suite':'http','name':'接入测试','v1':'http://127.0.0.1:8999/chat',
                       'field':'message','path':'data.answer','token':'token-for-test',
                       'mapping':{'tools_used':'data.tools','intent':'data.intent'},
                       'cases':[{'prompt':'查询订单','expected_intent':'logistics','expected_tools':['get_order']}]}

    def test_mapping(self):
        data={'data':{'tools':['get_order'],'intent':'logistics','untrusted':True}}
        self.assertEqual(_mapped(data,self.config),{'tools_used':['get_order'],'intent':'logistics'})
        self.assertEqual(len(_mapped({'data':{'tools':None}},self.config)['warnings']),2)
        for invalid in [{'intent':'bad..path'}, {'state':'state'}, {'tools_used':42}]:
            with self.assertRaises(ValueError):
                validate_mapping(invalid)

    def test_missing_mapping_does_not_invent_evidence(self):
        with patch('engine.invoke',return_value={'reply':'好','state':{'ok':True}}):
            report=engine.report(engine.run(engine.prepare(self.config)))
        self.assertEqual(report['gate'],'unknown')
        self.assertIsNone(report['metrics']['v1']['intent']['rate'])
        self.assertNotIn('state',report['rows'][0]['results']['v1']['observation'])

    def test_dmp_measurements(self):
        config={**self.config,'suite':'dmp'}
        config['cases']*=3
        obs={'reply':'好','intent':'logistics','tools_used':['get_order'],'input_tokens':31,'output_tokens':10,
             'elapsed_ms':20,'spans':[{'name':'model'}]}
        with patch('dmp_adapter.invoke',side_effect=[dict(obs),ValueError('未响应'),
                                                    {'reply':'好','tools_used':[],'elapsed_ms':35}]):
            raw=engine.run(engine.prepare(config))
        report=engine.report(raw)
        m=report['metrics']['v1']
        self.assertEqual((m['responses'],m['response_rate'],m['p95_ms']),(2,66.7,35))
        self.assertEqual((m['intent']['known'],m['intent']['rate']),(1,100))
        self.assertEqual((m['tools']['known'],m['tools']['rate']),(2,50))
        self.assertEqual((m['token_samples'],m['input_tokens']),(1,31))
        self.assertEqual(report['stats']['v1']['unknown'],1)
        self.assertEqual(engine.report(raw,'reply')['stats']['v1']['unknown'],3)
        with self.assertRaises(ValueError):
            engine.report(raw,'state')
        self.assertNotIn('token-for-test',json.dumps(raw))

    def test_settings_are_local_and_sanitized(self):
        with TemporaryDirectory() as d:
            history=engine.History(Path(d)/'db')
            cfg=dict(self.config)
            cfg['password']='must-be-ignored'
            key=history.save_profile(cfg)
            self.assertEqual(history.save_profile(cfg),key)
            data=history.profiles()
            self.assertEqual(len(data),1)
            self.assertNotIn('token-for-test',json.dumps(data))
            self.assertNotIn('must-be-ignored',json.dumps(data))
            history.forget(key)
            self.assertEqual(history.profiles(),[])
            with self.assertRaises(ValueError):
                history.save_profile(cfg,8999)
