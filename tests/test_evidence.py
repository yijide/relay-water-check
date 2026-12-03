"""Public evidence contract: a usage anomaly, invalid sample and route marker are distinct."""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import relay_probe as rp
import mcp_server
from _fakes import FakeHttp, FakeAdapter, openai_body
from rp_evidence import input_count, id_relation


class TestEvidence(unittest.TestCase):
    def scan(self, rows):
        p = rp.Probe(FakeHttp(), [], 1, False)
        p.models = ['gpt-a']
        seq = iter(rows)
        p.a = FakeAdapter(lambda *args: next(seq))
        with patch('rp_probe_leak.time.sleep'):
            p.s4_leaks(len(rows))
        return p.assessment(), {f['code'] for f in p.findings}

    def test_mixture_counts_once_and_excludes_failures(self):
        # Same response hits both model ID and structural path; prose in controls does not count.
        ok = dict(openai_body(12, content='Gemini and thought_signature'), model='gpt-a')
        marked = dict(openai_body(12), model='gpt-a-mini')
        ok['choices'][0]['message']['extra_content'] = {'trace_id':'fixture'}
        marked['choices'][0]['message']['extra_content'] = {'google':{'thought_signature':'fixture'}}
        a, codes = self.scan([(200, ok), (200, marked), (200, ok), (403, {}), (200, b'not JSON')])
        row = a['identity']['gpt-a']
        self.assertEqual((row['valid'],row['invalid'],row['marked'],row['id_mismatches']), (3,2,1,1))
        self.assertEqual(row['marker_fraction'], 1/3)
        self.assertEqual(codes & {'STRUCT_LEAK','VENDOR_LEAK','RETURNED_MODEL_MISMATCH'}, {'STRUCT_LEAK','RETURNED_MODEL_MISMATCH'})
        self.assertEqual(a['verdict'], 'suspect')

    def test_arithmetic_error_does_not_vote_on_identity(self):
        a,_ = self.scan([(200,dict(openai_body(12, total=99), model='gpt-a'))])
        self.assertEqual(a['verdict'], 'clean')
        self.assertEqual(a['metering']['status'], 'anomaly')
        self.assertFalse(a['metering']['invoice_verified'])
        self.assertEqual(a['identity']['gpt-a']['marked'],0)

    def test_missing_model_is_not_a_match(self):
        a,_ = self.scan([(200,openai_body(5))])
        self.assertEqual(a['verdict'],'unavailable')
        self.assertIsNone(a['identity']['gpt-a']['id_mismatch_fraction'])
        self.assertIsNone(a['production_ready'])

    def test_empty_and_partial_samples(self):
        a,_ = self.scan([(200, {'error':{},'model':'gpt-a'}), (200,{'choices':[]})])
        self.assertIsNone(a['identity']['gpt-a']['marker_fraction'])
        self.assertEqual(a['metering']['status'],'unknown')
        a,_ = self.scan([(200, dict(openai_body(5),model='gpt-a')), (403,{})])
        self.assertEqual(a['verdict'],'unavailable')

    def test_snapshot_and_tier(self):
        self.assertEqual(id_relation('gpt-a','gpt-a-2026-02-01'),'snapshot_syntax')
        self.assertEqual(id_relation('gpt-a','gpt-a-mini-2026-02-01'),'unexplained')

    def test_cache_math(self):
        self.assertEqual(input_count({'input_tokens':3,'cache_creation_input_tokens':100,'cache_read_input_tokens':400}),503)
        self.assertEqual(input_count({'prompt_tokens':100, 'prompt_tokens_details':{'cached_tokens':50}}),100)
        self.assertEqual(input_count({'prompt_tokens':0}),0)
        for invalid in [True,-1,None,'4',2.5]:
            self.assertIsNone(input_count({'input_tokens':invalid}))
            self.assertIs(rp.usage_math({'prompt_tokens':invalid})[0],False)
        self.assertFalse(rp.usage_math({'completion_tokens':3,'completion_tokens_details':{'reasoning_tokens':4}})[0])

    def test_local_key_is_bound_before_network(self):
        with patch.dict(os.environ, {'RELAY_KEY':'fixture', 'RELAY_BASE_URL':'https://a.test'},clear=True):
            self.assertEqual(mcp_server.resolve_key({'base_url':'https://a.test:443/v1'})[0], 'fixture')
            for url in ['http://a.test','https://a.test:444','https://b.test','https://a.test@b.test']:
                with self.assertRaises(ValueError):
                    mcp_server.resolve_key({'base_url':url})
            with self.assertRaises(ValueError):
                mcp_server.resolve_key({'base_url':'https://a.test','api_key':'other'})

    def test_relay_catalog_units_and_free_tier(self):
        from rp_compare import _price_of
        row = {'id':'gpt-a', 'pricing':{'prompt':0, 'completion':'5'}}
        table = {'data':[row]}
        self.assertIsNone(_price_of(table,'gpt-a')['in_per_1m'])
        row['pricing'].update(unit='per_1k', currency='USD')
        r = _price_of(table,'gpt-a')
        self.assertEqual((r['in_per_1m'],r['out_per_1m'],r['currency']), (0,5000,'USD'))

    def test_large_fixed_overhead_is_not_constant_meter(self):
        p = rp.Probe(FakeHttp(), [], 1, False)
        p.models = ['gpt-a']
        p.a = FakeAdapter(lambda model, text, *args: (200,openai_body(100000 + len(text)//4)))
        with patch('rp_probe_meter.time.sleep'):
            p.s3_meter()
        codes = {f['code'] for f in p.findings}
        self.assertNotIn('METER_FAKE',codes)
        self.assertIn('METER_SLOW_GROWTH',codes)
        self.assertEqual(p.assessment()['metering']['status'],'review')

    def test_meter_only_reports_arithmetic_denominator(self):
        p = rp.Probe(FakeHttp(), [], 1, False)
        p.models = ['gpt-a']
        p.a = FakeAdapter(lambda model,text,*args: (200, openai_body(max(1,len(text)//4), total=99999)))
        with patch('rp_probe_meter.time.sleep'):
            p.s3_meter(sizes=(400,1600))
        r = p.assessment()
        self.assertEqual((r['verdict'], r['metering']['status']),('unavailable','anomaly'))
        self.assertEqual(r['metering']['by_model']['gpt-a']['arithmetic_failed'],2)

    def test_concurrent_retry_budget_is_reserved_per_attempt(self):
        from concurrent.futures import ThreadPoolExecutor
        h = rp.Http('http://localhost','fixture',max_requests=3,retries=2,backoff=0)
        def request(_):
            try: h.get('/v1/models')
            except rp.RelayDown: pass
        with patch.object(h,'_once',return_value={'status':None,'body':b'', '_retryable':True}) as issued, patch('rp_core.time.sleep'):
            with ThreadPoolExecutor(max_workers=6) as workers:
                list(workers.map(request,range(12)))
        self.assertEqual(issued.call_count,3)
        self.assertEqual(h.stats['requests'],3)

    def test_credentialed_redirect_never_reaches_second_site(self):
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        calls = []
        class Endpoint(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def do_GET(self):
                calls.append(self.server.server_port)
                target = getattr(self.server,'target',None)
                self.send_response(302 if target else 200)
                if target: self.send_header('Location',target)
                self.end_headers()
        with ThreadingHTTPServer(('127.0.0.1',0),Endpoint) as a, ThreadingHTTPServer(('127.0.0.1',0),Endpoint) as b:
            a.target = f'http://127.0.0.1:{b.server_port}/v1/models'
            threads = [threading.Thread(target=s.serve_forever,daemon=True) for s in (a,b)]
            for t in threads: t.start()
            try:
                result = rp.Http(f'http://127.0.0.1:{a.server_port}', 'fixture',retries=0).get('/v1/models')
                self.assertEqual((result['status'],calls),(302,[a.server_port]))
            finally:
                a.shutdown(); b.shutdown()
                for t in threads: t.join()
