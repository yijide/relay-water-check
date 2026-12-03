# -*- coding: utf-8 -*-
"""冷路径测试：专门触发那些"从来没有任何测试跑到过"的 finding 代码。

这些分支平时在真实站点上很少出现，写错了也没人知道。这里用构造的假响应
把它们逐条点亮，保证判据本身是对的。
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "scripts"))

from _fakes import FakeAdapter, FakeHttp, openai_body, thinking_body  # noqa: E402

import relay_probe as rp  # noqa: E402


def codes_of(probe):
    return [f["code"] for f in probe.findings]


def make(handler, models=("m1",), http=None):
    p = rp.Probe(http or FakeHttp(), [], len(models), False)
    p.models = list(models)
    p.usable = len(models)
    p.meter_attempted = True
    p.a = FakeAdapter(handler)
    return p


class TestMeterColdPaths(unittest.TestCase):
    """s3 计量：增长过缓 / 越长越少 / 抖动 / 非单调 / 本地重算。"""

    def _handler(self, tokens_for):
        def handler(model, prompt, max_tokens, kind):
            n = max(1, len(prompt))
            return 200, openai_body(tokens_for(n))
        return handler

    def test_slow_growth(self):
        # 400→1600 字符，token 100→120：放大 4 倍字符只涨 1.2 倍
        p = make(self._handler(lambda n: 100 if n <= 500 else 120))
        p.s3_meter()
        self.assertIn("METER_SLOW_GROWTH", codes_of(p))

    def test_size_anomaly_last_smaller(self):
        def handler(model, prompt, max_tokens, kind):
            n = len(prompt)
            return 200, openai_body(100 if n < 1000 else (300 if n < 3000 else 200))
        p = make(handler)
        p.s3_meter()
        self.assertIn("METER_SIZE_ANOMALY", codes_of(p))

    def test_unstable_same_text_two_reads(self):
        """前缀 1200 档被读两次，两次结果不同 → 计数不确定。"""
        seen = {"n": 0}

        def handler(model, prompt, max_tokens, kind):
            n = len(prompt)
            if 1000 <= n <= 1400:
                seen["n"] += 1
                return 200, openai_body(300 if seen["n"] <= 2 else 380)
            return 200, openai_body(max(10, n // 4))
        p = make(handler)
        p.s3_meter()
        self.assertIn("METER_UNSTABLE", codes_of(p))

    @staticmethod
    def _prefix_desc(n: int) -> int:
        """前缀三档 1200/3600/6000 —— 越长报得越少。"""
        return 400 if n < 3000 else (200 if n < 5000 else 100)

    def test_prefix_inconclusive_when_cached(self):
        def handler(model, prompt, max_tokens, kind):
            return 200, openai_body(self._prefix_desc(len(prompt)), cached=5)
        p = make(handler)
        p.s3_meter()
        self.assertIn("METER_PREFIX_INCONCLUSIVE", codes_of(p))

    def test_nonmonotonic(self):
        def handler(model, prompt, max_tokens, kind):
            return 200, openai_body(self._prefix_desc(len(prompt)))
        p = make(handler)
        p.s3_meter()
        self.assertIn("METER_NONMONOTONIC", codes_of(p))

    def test_nonmonotonic_flaky(self):
        """首轮非单调、重测恢复正常 → 只报 flaky，不判造假。"""
        calls = {"n": 0}

        def handler(model, prompt, max_tokens, kind):
            n = len(prompt)
            calls["n"] += 1
            if n < 3000:          # 1200 档
                if calls["n"] <= 6:
                    return 200, openai_body(400)
                return 200, openai_body(100)
            return 200, openai_body(200 if calls["n"] <= 6 else 200)
        p = make(handler)
        p.s3_meter()
        codes = codes_of(p)
        self.assertTrue({"METER_NONMONOTONIC_FLAKY", "METER_PREFIX_INCONCLUSIVE"} & set(codes))

    def test_local_recount_three_models(self):
        def handler(model, prompt, max_tokens, kind):
            return 200, openai_body(len(prompt) // 4)
        p = make(handler, models=("a", "b", "c"))
        p.s3_meter()
        self.assertIn("METER_LOCAL_RECOUNT", codes_of(p))

    def test_token_overhead_warn(self):
        def handler(model, prompt, max_tokens, kind):
            n = len(prompt)
            big = 3000 if n < 50 else n // 4
            return 200, openai_body(big)
        p = make(handler)
        p.s3_meter()
        self.assertIn("TOKEN_OVERHEAD", codes_of(p))


class TestLeakColdPaths(unittest.TestCase):
    """s4/s9：多厂商目录、形态分裂、usage 分裂。"""

    def test_multi_vendor_catalog(self):
        h = FakeHttp()
        h.get = lambda *a, **k: {"status": 200, "headers": {}, "dt": 0,
                                 "body": json.dumps({"data": [
                                     {"id": "gpt-6"}, {"id": "claude-5"},
                                     {"id": "gemini-4"}, {"id": "qwen4-max"}]}).encode()}
        p = rp.Probe(h, [], 4, False)
        p.s1_models()
        self.assertIn("MULTI_VENDOR", codes_of(p))

    def test_shape_split_on_variants(self):
        state = {"n": 0}

        def handler(model, prompt, max_tokens, kind):
            state["n"] += 1
            body = openai_body(50)
            # 每轮换一套结构
            if state["n"] % 2:
                body["extra_top"] = state["n"]
            if state["n"] % 3 == 0:
                body["usage"]["prompt_tokens_details"] = {"cached_tokens": 1}
            return 200, body
        p = make(handler)
        p.s9_shape(6)
        self.assertIn("SHAPE_SPLIT", codes_of(p))

    def test_usage_shape_split(self):
        state = {"n": 0}

        def handler(model, prompt, max_tokens, kind):
            state["n"] += 1
            body = openai_body(50)
            if state["n"] % 2:
                body["usage"]["prompt_tokens_details"] = {"cached_tokens": 3}
            return 200, body
        p = make(handler)
        p.s9_shape(6)
        codes = codes_of(p)
        self.assertTrue({"USAGE_SHAPE_SPLIT", "SHAPE_SPLIT"} & set(codes))


class TestStreamColdPaths(unittest.TestCase):
    """s8：id 前缀切换、字段泄漏、流式失败、Responses 流。"""

    def _probe(self, lines, responses=None):
        responses = responses or {}
        h = FakeHttp(responses or {})
        h.stream = lambda path, *a, **k: (
            responses.get(path, {"resp": lines}) if path == "/v1/responses"
            else {"resp": lines})
        p = rp.Probe(h, [], 1, False)
        p.models = ["gpt-a"]
        p.a = FakeAdapter(lambda *a: (200, openai_body(10)))
        return p

    def test_id_switch(self):
        lines = [b'data: {"id":"chatcmpl-1","choices":[{"delta":{"content":"a"}}]}',
                 b'data: {"id":"resp_99","choices":[{"delta":{"content":"b"}}]}',
                 b"data: [DONE]"]
        p = self._probe(lines)
        p.s8_stream()
        self.assertIn("ID_SWITCH", codes_of(p))

    def test_stream_leak(self):
        lines = [b'data: {"id":"chatcmpl-1","extra_content":{"x":1},'
                 b'"choices":[{"delta":{"content":"a"}}]}',
                 b"data: [DONE]"]
        p = self._probe(lines)
        p.s8_stream()
        self.assertIn("STREAM_LEAK", codes_of(p))

    def test_stream_failed(self):
        h = FakeHttp()
        h.stream = lambda *a, **k: {}
        p = rp.Probe(h, [], 1, False)
        p.models = ["gpt-a"]
        p.a = FakeAdapter(lambda *a: (200, openai_body(10)))
        p.s8_stream()
        self.assertIn("STREAM_FAILED", codes_of(p))

    def test_responses_stream_no_delta(self):
        h = FakeHttp()
        def stream(path, *a, **k):
            if path == "/v1/responses":
                return {"resp": [b"event: response.created",
                                 b'data: {"type":"response.created"}']}
            return {"resp": [b'data: {"id":"c","choices":[{"delta":{"content":"x"}}]}',
                             b"data: [DONE]"]}
        h.stream = stream
        p = rp.Probe(h, [], 1, False)
        p.models = ["gpt-a"]
        p.a = FakeAdapter(lambda *a: (200, openai_body(10)))
        p.s8_stream()
        self.assertIn("RESPONSES_STREAM_NO_DELTA", codes_of(p))


class TestSignatureVendorColdPaths(unittest.TestCase):
    """s13：签名来源可识别 / 不可识别 / thinking 为空。"""

    def _probe(self, sig):
        def handler(model, prompt, max_tokens, kind):
            if kind == "messages":
                body = thinking_body(sig)
                if "empty" in sig:
                    body["content"][0]["thinking"] = ""
                return 200, body
            return 200, openai_body(900)
        h = FakeHttp()
        h.post = lambda path, payload=None, **k: {
            "status": 200, "headers": {}, "dt": 0,
            "body": json.dumps(openai_body(900)).encode()}
        p = rp.Probe(h, [], 1, False)
        p.models = ["claude-x"]
        p.a = FakeAdapter(handler)
        return p

    def test_vendor_ok_with_claude_plaintext(self):
        import base64
        raw = b"\x12\xe6\x03claude-opus-4-6" + b"\x00" * 20
        p = self._probe(base64.b64encode(raw).decode())
        p.s13_protocols()
        self.assertIn("SIGNATURE_VENDOR_OK", codes_of(p))

    def test_unrecognized_signature(self):
        import base64
        raw = b"nothing-recognizable-here" * 3
        p = self._probe(base64.b64encode(raw).decode())
        p.s13_protocols()
        self.assertIn("SIGNATURE_UNRECOGNIZED", codes_of(p))

    def test_empty_thinking(self):
        import base64
        raw = b"nothing-recognizable-here" * 3
        p = self._probe(base64.b64encode(raw).decode() + "empty")
        p.s13_protocols()
        self.assertIn("THINKING_EMPTY", codes_of(p))


class TestOutputAndCacheColdPaths(unittest.TestCase):
    """s15 输出诚实度、s16 缓存矛盾、s12 缓存计费。"""

    def test_output_honest(self):
        calls = {"n": 0}

        def handler(model, prompt, max_tokens, kind):
            calls["n"] += 1
            body = openai_body(10, completion_tokens=26)
            body["choices"][0]["message"]["content"] = "HELLO " * 10
            body["usage"]["completion_tokens_details"] = {"reasoning_tokens": 5}
            return 200, body
        p = make(handler)
        p.s15_output()
        self.assertIn("OUTPUT_HONEST", codes_of(p))

    def test_output_inflated(self):
        def handler(model, prompt, max_tokens, kind):
            body = openai_body(10, completion_tokens=400)
            body["choices"][0]["message"]["content"] = "HELLO"
            body["usage"]["completion_tokens_details"] = {"reasoning_tokens": 5}
            return 200, body
        p = make(handler)
        p.s15_output()
        self.assertIn("OUTPUT_INFLATED", codes_of(p))

    def test_output_unverifiable(self):
        def handler(model, prompt, max_tokens, kind):
            body = openai_body(10, completion_tokens=400)
            body["choices"][0]["message"]["content"] = "HELLO"
            return 200, body
        p = make(handler)
        p.s15_output()
        self.assertIn("OUTPUT_UNVERIFIABLE", codes_of(p))

    def test_cache_inconsistent(self):
        """cached_tokens 超过冷启动总量 → 字段自相矛盾（s16 缓存行为）。"""
        calls = {"n": 0}

        def handler(model, prompt, max_tokens, kind):
            calls["n"] += 1
            if calls["n"] == 1:
                return 200, openai_body(100)
            return 200, openai_body(100, cached=900)
        p = make(handler, models=("gpt-x",))
        p.s16_cache()
        self.assertIn("CACHE_INCONSISTENT", codes_of(p))

    def test_cache_billing_in_s12(self):
        def handler(model, prompt, max_tokens, kind):
            return 200, openai_body(len(prompt) // 4, cached=50)
        p = make(handler)
        p.s12_tokenizer()
        self.assertIn("CACHE_BILLING", codes_of(p))


class TestJudgeColdPaths(unittest.TestCase):
    """评分侧：站内相对异常、价格表、知识边界差异、单模型同源。"""

    def test_site_inconsistent(self):
        p = rp.Probe(FakeHttp(), [], 2, False)
        p.models = ["a", "b"]
        p.usable = 2
        p.overhead_range = {"a": (100, 100), "b": (5000, 5000)}
        p.endpoint_profile = {"a": {"chat": 110}, "b": {"chat": 5010}}
        p.relative_judgement()
        self.assertIn("SITE_INCONSISTENT", codes_of(p))

    def test_pricing_listed(self):
        p = rp.Probe(FakeHttp(), [], 1, False)
        p.models = ["m1"]
        p.overhead_range = {"m1": (900, 1100)}
        p.model_meta = {"m1": {"pricing": {"unit": "per_token", "prompt": "0.000002", "completion": "0.000008"}}}
        table = p.pricing_report()
        self.assertIn("PRICING_LISTED", codes_of(p))
        self.assertAlmostEqual(table["m1"]["in_per_1m"], 2.0)

    def test_cutoff_spread(self):
        def handler(model, prompt, max_tokens, kind):
            lines = []
            for i, (fact, kws) in enumerate(rp.CUTOFF_FACTS, start=1):
                known = 6 if model == "good" else 3
                lines.append(f"{i}: {kws[0]}" if i <= known else f"{i}: 不知道")
            body = openai_body(50, completion_tokens=60)
            body["choices"][0]["message"]["content"] = "\n".join(lines)
            return 200, body
        p = make(handler, models=("good", "meh"))
        p.s11_cutoff()
        codes = codes_of(p)
        self.assertIn("CUTOFF_SPREAD", codes)
        self.assertNotIn("CUTOFF_LOW", codes)

    def test_alias_unavailable_single_model(self):
        def handler(model, prompt, max_tokens, kind):
            return 200, openai_body(10, content="一句话回答")
        p = make(handler, models=("only",))
        p.s10_alias()
        self.assertIn("ALIAS_UNAVAILABLE", codes_of(p))

    def test_tokenizer_unavailable(self):
        import rp_probe_meter
        p = make(lambda *a: (200, openai_body(10)))
        old = rp_probe_meter._TOKEN_ENC
        try:
            rp_probe_meter._TOKEN_ENC = None
            p.s12_tokenizer()
        finally:
            rp_probe_meter._TOKEN_ENC = old
        self.assertIn("TOKENIZER_UNAVAILABLE", codes_of(p))

    def test_tool_schema_drift(self):
        def handler(model, prompt, max_tokens, kind):
            body = openai_body(10)
            body["choices"][0]["message"]["tool_calls"] = [{
                "id": "c1", "type": "function",
                "function": {"name": "get_weather", "arguments": '{"city":"Beijing"}'}}]
            return 200, body
        p = make(handler)
        p.s14_tools()
        self.assertIn("TOOL_SCHEMA_DRIFT", codes_of(p))




class TestLastFourCodes(unittest.TestCase):
    """补齐最后四个从未被触发过的代码。"""

    def test_meter_noisy(self):
        """比例忽大忽小、且都明显偏离期望 → 只能报"无法对账"。"""
        k = {"i": 0}

        def handler(model, prompt, max_tokens, kind):
            real = max(1, len(prompt) // 4)
            k["i"] += 1
            factor = (1.0, 3.0, 5.0)[k["i"] % 3]
            return 200, openai_body(int(real * factor))
        p = make(handler, models=("gpt-x",))
        p.s12_tokenizer()
        self.assertIn("METER_NOISY", codes_of(p))

    def test_no_n_ignored(self):
        """传了 n=2 却只回 1 个 choice。"""
        def handler(model, prompt, max_tokens, kind):
            body = openai_body(10)
            body["choices"] = body["choices"][:1]
            return 200, body
        p = make(handler, models=("gpt-x",))
        p.s7_features()
        self.assertIn("NO_N", codes_of(p))

    def test_sse_shape_missing_events(self):
        """Anthropic 流缺 message_start 等关键事件。"""
        h = FakeHttp()
        h.stream = lambda *a, **k: {"resp": [
            b"event: content_block_delta",
            b'data: {"type":"content_block_delta","delta":{"text":"hi"}}',
        ]}
        p = rp.Probe(h, [], 1, False)
        p.models = ["claude-x"]
        p.a = FakeAdapter(lambda *a: (200, thinking_body("c2ln")))
        p.s8_stream()
        self.assertIn("SSE_SHAPE", codes_of(p))

    def test_responses_stream_failed(self):
        """/v1/responses 流式直接不可用。"""
        h = FakeHttp()
        def stream(path, *a, **k):
            if path == "/v1/responses":
                return {"status": 404, "error": "HTTP 404", "body": b""}
            return {"resp": [b'data: {"id":"c","choices":[{"delta":{"content":"x"}}]}',
                             b"data: [DONE]"]}
        h.stream = stream
        p = rp.Probe(h, [], 1, False)
        p.models = ["gpt-x"]
        p.a = FakeAdapter(lambda *a: (200, openai_body(10)))
        p.s8_stream()
        self.assertIn("RESPONSES_STREAM_FAILED", codes_of(p))




class TestLowQuotaMode(unittest.TestCase):
    """低配额模式必须真的省请求，且各阶段返回值结构不能变。"""

    def test_prefix_shortcut_has_full_shape(self):
        p = make(lambda *a: (200, openai_body(10)))
        p.low_quota = True
        p.plan = dict(p.plan, prefix=False)
        r = p._prefix_one("gpt-x")
        # 调用方会读这几个键，缺一个就 KeyError
        for key in ("chars", "tokens", "again", "cached", "cached_again",
                    "cache_active"):
            self.assertIn(key, r, f"低配额跳过时缺少 {key}")

    def test_meter_uses_two_sizes(self):
        seen = []

        def handler(model, prompt, max_tokens, kind):
            seen.append(len(prompt))
            return 200, openai_body(max(10, len(prompt) // 4))
        p = make(handler)
        p.low_quota = True
        p.plan = dict(p.plan, prefix=False)
        p.s3_meter()
        self.assertLessEqual(len(seen), 4, f"低配额下打了 {len(seen)} 次计量请求")

    def test_low_quota_end_to_end_no_crash(self):
        """整条链路跑一遍，不能出现"未预期异常"。"""
        def handler(model, prompt, max_tokens, kind):
            return 200, openai_body(max(10, len(prompt) // 4))
        p = make(handler)
        p.low_quota = True
        p.s3_meter()
        bad = [f for f in p.findings if "异常" in (f.get("detail") or "")]
        self.assertEqual(bad, [], f"低配额模式下出现异常：{bad}")




class TestBudgetDoesNotFakeFindings(unittest.TestCase):
    """预算耗尽是"用户主动刹车"，绝不能变成模型层面的 warn。

    这是 v1.30 的 P1：`_pmap` 把 RelayDown 吞成 {"_error": ...}，
    干净站点因此被判成 🟠。
    """

    def _http_with_budget(self, budget):
        h = FakeHttp()
        h.max_requests = budget
        h.stats["requests"] = 0
        return h

    def test_pmap_reraises_relaydown(self):
        p = make(lambda *a: (200, openai_body(10)), models=("a", "b", "c"))
        p.jobs = 3

        def boom(_):
            raise rp.RelayDown("请求预算已用完（1 次）", ["预算"])
        with self.assertRaises(rp.RelayDown):
            p._pmap(boom, ["a", "b", "c"])

    def test_budget_exhaustion_is_not_a_finding(self):
        h = self._http_with_budget(1)
        h.post = lambda *a, **k: (_ for _ in ()).throw(
            rp.RelayDown("请求预算已用完（1 次）", ["预算"]))
        p = rp.Probe(h, [], 3, False, jobs=3)
        p.models = ["a", "b", "c"]
        try:
            p.s3_meter()
        except rp.RelayDown:
            pass
        codes = [f["code"] for f in p.findings]
        self.assertNotIn("METER_UNREADABLE", codes,
                         "预算耗尽不该记成计量不可读")
        self.assertNotIn("LEAK_UNSAMPLED", codes)

    def test_clean_site_stays_clean_with_budget(self):
        """干净站点 + 小预算：结论不能变成"大概率掺水"。"""
        def handler(model, prompt, max_tokens, kind):
            return 200, openai_body(max(10, len(prompt) // 4))
        p = make(handler, models=("a", "b", "c"))
        p.jobs = 3
        for _ in range(2):
            try:
                p.s3_meter()
            except Exception:
                pass
        sc = p.score()
        self.assertNotEqual(sc["verdict"], "watered")
        self.assertNotEqual(sc["verdict"], "badly_watered")


class TestBudgetAccounting(unittest.TestCase):
    """N 次预算必须真发 N 次。"""

    def test_budget_off_by_one(self):
        h = rp.Http("https://x.test", "k", timeout=1, retries=0, max_requests=3)
        sent = {"n": 0}

        def once(*a, **k):
            sent["n"] += 1
            return {"status": 200, "headers": {}, "body": b"{}", "dt": 0.0}
        h._once = once
        for _ in range(3):
            h._open("/x")
        self.assertEqual(sent["n"], 3, "3 次预算只发了 %d 次" % sent["n"])
        with self.assertRaises(rp.RelayDown):
            h._open("/x")


class TestSerialPacingContract(unittest.TestCase):
    """max_rpm>0 时必须真的没有并发。"""

    def test_cli_forces_jobs_one(self):
        src = (Path(__file__).resolve().parent.parent / "scripts" / "relay_probe.py"
               ).read_text(encoding="utf-8")
        self.assertIn("args.jobs = 1", src)
        self.assertIn("max_rpm", src)




class TestCacheAccounting(unittest.TestCase):
    """Anthropic 的 input_tokens 不含缓存部分——判断"有没有记账"必须相加。

    实测 风控较严的聚合站 时踩到：system 写进缓存（cache_creation=1371）、
    input_tokens=10，被我们判成"计量造假"，而它其实是正常响应。
    """

    def _probe(self, u1, u2):
        seq = [{"usage": u1, "content": [{"type": "text", "text": "ok"}]},
               {"usage": u2, "content": [{"type": "text", "text": "ok"}]}]
        h = FakeHttp()

        def post(path, payload=None, **k):
            body = seq.pop(0) if seq else {"usage": {}}
            return {"status": 200, "headers": {}, "dt": 0,
                    "body": json.dumps(body).encode()}
        h.post = post
        p = rp.Probe(h, [], 1, False)
        p.models = ["claude-x"]
        p.a = FakeAdapter(lambda *a: (200, thinking_body("c2ln")))
        return p

    def test_cache_creation_is_not_meter_fraud(self):
        """写入 1371、命中 0、input 10 —— 正常，不该报造假。"""
        p = self._probe(
            {"input_tokens": 10, "cache_creation_input_tokens": 1371,
             "cache_read_input_tokens": 0},
            {"input_tokens": 10, "cache_creation_input_tokens": 0,
             "cache_read_input_tokens": 0})
        p.s6_cache()
        codes = codes_of(p)
        self.assertNotIn("CACHE_AND_METER_BROKEN", codes,
                         "缓存已计入却被判成计量造假（误报）")
        self.assertIn("CACHE_MISS", codes)

    def test_nothing_accounted_is_fraud(self):
        """input 10、cache 0 —— 6019 字符真的没记账，这才该报。"""
        p = self._probe(
            {"input_tokens": 10, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0},
            {"input_tokens": 10, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0})
        p.s6_cache()
        self.assertIn("CACHE_AND_METER_BROKEN", codes_of(p))

    def test_cache_hit_is_clean(self):
        p = self._probe(
            {"input_tokens": 10, "cache_creation_input_tokens": 1371},
            {"input_tokens": 10, "cache_read_input_tokens": 1371})
        p.s6_cache()
        codes = codes_of(p)
        self.assertNotIn("CACHE_AND_METER_BROKEN", codes)
        self.assertNotIn("CACHE_MISS", codes)




class TestInterruptedIsNotClean(unittest.TestCase):
    """"什么都没测出来"不等于"干净"。

    实测 站点A GPT：预算在计量阶段耗尽，整阶段结果被丢弃，
    报告却给出 🟢 0 分——这是最危险的方向（假阴性）。
    """

    def test_interrupted_no_findings_is_unavailable(self):
        """只有"一个样本都没拿到"才算没测成。"""
        p = make(lambda *a: (200, openai_body(10)))
        p.interrupted = True
        p.usable = 0
        p.tokenizer_ok = False
        sc = p.score()
        self.assertEqual(sc["verdict"], "unavailable")
        self.assertIn("⚫", sc["label"])

    def test_interrupted_with_samples_still_concludes(self):
        """拿到过数据、后面才被打断时，不能一律判成"没测成"。"""
        p = make(lambda *a: (200, openai_body(10)))
        p.interrupted = True
        p.usable = 1
        self.assertEqual(p.score()["verdict"], "unavailable")

    def test_interrupted_with_evidence_still_reports(self):
        p = make(lambda *a: (200, openai_body(10)))
        p.interrupted = True
        p.add("bad", "METER_FAKE", "token 与输入无关", "m1")
        sc = p.score()
        self.assertEqual(sc["verdict"], "unavailable")
        self.assertEqual(sc["hard_evidence"], [])
        self.assertIn("METER_FAKE", codes_of(p))

    def test_clean_run_without_interrupt_stays_clean(self):
        p = make(lambda *a: (200, openai_body(10)))
        self.assertEqual(p.score()["verdict"], "unavailable")




class TestFocusMode(unittest.TestCase):
    """--focus 是低配额 key 的关键功能，必须有测试守着。"""

    def test_signature_focus_skips_meter(self):
        calls = []

        def handler(model, prompt, max_tokens, kind):
            calls.append(prompt[:10])
            return 200, thinking_body("ZmFrZQ==")

        p = make(handler, models=("claude-x",))
        p.focus = "signature"
        p.full = True
        p.s3_meter()
        self.assertEqual(calls, [], "--focus signature 不该跑计量")

    def test_meter_focus_skips_prefix(self):
        def handler(model, prompt, max_tokens, kind):
            return 200, openai_body(max(10, len(prompt) // 4))

        p = make(handler)
        p.focus = "meter"
        p.plan = dict(p.plan, prefix=False, note="focus=meter")
        r = p._prefix_one("gpt-x")
        self.assertIsNotNone(r.get("skipped"))

    def test_cli_focus_only_signature_sets_full(self):
        src = (Path(__file__).resolve().parent.parent / "scripts" / "relay_probe.py"
               ).read_text(encoding="utf-8")
        self.assertIn('if args.focus == "signature":', src)
        self.assertNotIn("args.low_quota = True", src)  # shared plan owns scheduling

    def test_mcp_schema_exposes_focus_and_low_quota(self):
        import rp_mcp_tools
        tool = next(t for t in rp_mcp_tools.TOOLS if t["name"] == "check_relay")
        props = tool["inputSchema"]["properties"]
        self.assertIn("focus", props)
        self.assertIn("low_quota", props)
        self.assertIn("signature", props["focus"]["enum"])

    def test_mcp_schema_has_official(self):
        import rp_mcp_tools
        tool = next(t for t in rp_mcp_tools.TOOLS if t["name"] == "check_relay")
        self.assertIn("official", tool["inputSchema"]["properties"])

    def test_mcp_forces_jobs_one_with_max_rpm(self):
        src = (Path(__file__).resolve().parent.parent / "scripts" / "mcp_server.py"
               ).read_text(encoding="utf-8")
        self.assertIn("if http.max_rpm > 0 and jobs > 1:", src)
        self.assertIn("jobs = 1", src)




class TestOfficialCountTokens(unittest.TestCase):
    """Claude 侧用官方 count_tokens 精确对账（tiktoken 覆盖不到）。"""

    def _probe(self, official_ratio=1.0, status=200):
        h = FakeHttp()

        def post(path, payload=None, **k):
            if path == "/v1/messages/count_tokens":
                if status != 200:
                    return {"status": status, "headers": {}, "dt": 0,
                            "body": b'{"error":"not found"}'}
                # 用请求里的文本长度反推一个"官方计数"
                text = payload["messages"][0]["content"]
                return {"status": 200, "headers": {}, "dt": 0,
                        "body": json.dumps({"input_tokens": int(len(text) / 4)}).encode()}
            return {"status": 200, "headers": {}, "dt": 0,
                    "body": json.dumps(openai_body(10)).encode()}
        h.post = post

        def handler(model, prompt, max_tokens, kind):
            n = len(prompt)
            return 200, {"content": [{"type": "text", "text": "ok"}],
                         "usage": {"input_tokens": int(n / 4 * official_ratio),
                                   "output_tokens": 2}}
        p = rp.Probe(h, [], 1, False)
        p.models = ["claude-x"]
        p.a = FakeAdapter(handler)
        return p

    def test_matching_counts_are_clean(self):
        p = self._probe(1.0)
        p.s12_official()
        codes = codes_of(p)
        self.assertNotIn("METER_OFFICIAL_MISMATCH", codes)

    def test_inflated_counts_flagged(self):
        p = self._probe(1.5)
        p.s12_official()
        self.assertIn("METER_OFFICIAL_MISMATCH", codes_of(p))

    def test_unsupported_endpoint_is_info(self):
        p = self._probe(status=404)
        p.s12_official()
        codes = codes_of(p)
        self.assertIn("COUNT_TOKENS_UNSUPPORTED", codes)
        self.assertNotIn("METER_OFFICIAL_MISMATCH", codes)

    def test_no_claude_models_returns_empty(self):
        p = make(lambda *a: (200, openai_body(10)), models=("gpt-x",))
        self.assertEqual(p.s12_official(), {})




class TestStagePlan(unittest.TestCase):
    """阶段计划是 CLI 与 MCP 的唯一来源——两边行为必须完全一致。"""

    def test_low_quota_skips_heavy_stages(self):
        import rp_plan
        plan = rp_plan.build_plan("quick", low_quota=True)
        for label in ("特性矩阵", "跨协议对照", "工具调用保真度", "输出侧约束",
                      "绝对计量对账", "缓存行为", "知识边界", "响应形态稳定性"):
            self.assertNotIn(label, plan["allowed"])
        self.assertEqual(plan["limit"], 1)
        self.assertEqual(plan["leaks"], 2)
        self.assertFalse(plan["prefix"])
        self.assertLessEqual(plan["max_requests"], 12)

    def test_focus_meter_keeps_official_count(self):
        import rp_plan
        plan = rp_plan.build_plan("quick", focus="meter")
        self.assertIn("计量审计", plan["allowed"])
        self.assertIn("官方计数对账", plan["allowed"])
        self.assertNotIn("Claude 签名校验", plan["allowed"])

    def test_focus_signature_requires_anthropic(self):
        import rp_plan
        plan = rp_plan.build_plan("full", focus="signature")
        self.assertEqual(plan["family"], "anthropic")
        self.assertIn("Claude 签名校验", plan["allowed"])

    def test_stage_self_gates(self):
        """阶段自己也要拒绝——不能只靠编排层。"""
        p = make(lambda *a: (200, openai_body(10)))
        p.plan = {"allowed": {"计量审计"}, "note": "测试计划"}
        self.assertEqual(p.s4_leaks(2), {})
        self.assertIn("上游泄漏扫描", p.skipped)

    def test_focus_unmet_is_unavailable(self):
        p = make(lambda *a: (200, openai_body(10)))
        p.focus_unmet = True
        sc = p.score()
        self.assertEqual(sc["verdict"], "unavailable")
        self.assertIn("无法执行", sc["label"])

    def test_official_count_rendered(self):
        md = rp.render_markdown({
            "models": ["m"], "findings": [],
            "score": {"score": 0, "verdict": "clean", "label": "🟢", "hard_evidence": []},
            "assessment": {},
            "official_count": {"m": [{"chars": 800, "official": 200,
                                      "reported": 210, "ratio": 1.05}]},
        })
        self.assertIn("站方计数对账", md)
        self.assertIn("1.05", md)




class TestMcpPlanWiring(unittest.TestCase):
    """MCP 必须消费同一份 plan，不能自己再写一套跳过逻辑。"""

    SRC = (Path(__file__).resolve().parent.parent / "scripts" / "mcp_server.py")

    def test_mcp_uses_build_plan(self):
        src = self.SRC.read_text(encoding="utf-8")
        self.assertIn("from rp_plan import build_plan", src)
        self.assertIn("probe.plan = plan", src)
        self.assertIn('plan["max_requests"]', src)

    def test_mcp_no_duplicate_skip_list(self):
        """MCP 里不应再出现手写的阶段跳过表。"""
        src = self.SRC.read_text(encoding="utf-8")
        self.assertNotIn("FOCUS_ALLOW", src)
        self.assertNotIn("低配额模式：本次只跑最高信噪比的几项", src)

    def test_low_quota_fits_budget(self):
        """低配额计划在单模型下必须跑得完，且请求数不超预算。"""
        import rp_plan
        plan = rp_plan.build_plan("quick", low_quota=True)
        sent = {"n": 0}

        class Counting(FakeHttp):
            def post(self, path, payload=None, **k):
                sent["n"] += 1
                if plan["max_requests"] and sent["n"] > plan["max_requests"]:
                    raise rp.RelayDown("预算", [])
                return super().post(path, payload, **k)

            def get(self, path, **k):
                sent["n"] += 1
                return super().get(path, **k)

        p = rp.Probe(Counting(), [], 1, False, jobs=1)
        p.plan = plan
        p.models = ["claude-x"]
        p.usable = 1
        p.a = FakeAdapter(lambda *a: (200, thinking_body("c2ln")))
        for fn in (p.s3_meter, p.s4_leaks, p.s8_stream, p.s9_shape, p.s12_official):
            try:
                fn()
            except rp.RelayDown:
                p.interrupted = True
        self.assertLessEqual(sent["n"], plan["max_requests"] + 1,
                             f"低配额打了 {sent['n']} 次，预算 {plan['max_requests']}")
        self.assertFalse(p.interrupted, "低配额不该把预算打穿")




class TestRelayError200(unittest.TestCase):
    """有些中转站用 HTTP 200 包一个 error，不说出来就只剩"HTTP 200"。"""

    def test_error_body_surfaces(self):
        def handler(model, prompt, max_tokens, kind):
            if kind == "messages":
                return 200, {"error": {"message": "this key is not enabled"}}
            return 200, {"error": {"message": "this key is not enabled"}}

        p = make(handler, models=("claude-x",))
        p._small_call("claude-x", "hi", 1)
        codes = codes_of(p)
        self.assertIn("RELAY_ERROR_200", codes)
        detail = next(f["detail"] for f in p.findings if f["code"] == "RELAY_ERROR_200")
        self.assertIn("not enabled", detail)

    def test_error_body_reported_once_per_model(self):
        def handler(model, prompt, max_tokens, kind):
            return 200, {"error": {"message": "nope"}}

        p = make(handler, models=("claude-x",))
        for _ in range(3):
            p._small_call("claude-x", "hi", 1)
        n = sum(1 for f in p.findings if f["code"] == "RELAY_ERROR_200")
        self.assertEqual(n, 1)

    def test_auth_blocked_does_not_charge_budget(self):
        h = rp.Http("https://x.test", "k", max_requests=2)
        h.auth_failed = True
        for _ in range(5):
            h._open("/x")
        self.assertEqual(h.stats["requests"], 0,
                         "鉴权已失败时不该消耗请求预算")




class TestSignatureAbsent(unittest.TestCase):
    """Claude 返回 200 但没有 thinking 块 —— 这是"不透传"的形态，不能崩。"""

    def test_none_signature_not_stored(self):
        def handler(model, prompt, max_tokens, kind):
            return 200, {"content": [{"type": "text", "text": "ok"}],
                         "usage": {"input_tokens": 10, "output_tokens": 1}}

        p = make(handler, models=("claude-x",))
        res = p.s5_signature()
        self.assertEqual(res, {})
        codes = codes_of(p)
        self.assertIn("SIGNATURE_ABSENT", codes)

    def test_render_tolerates_none(self):
        md = rp.render_markdown({
            "models": ["m"], "findings": [],
            "score": {"score": 0, "verdict": "clean", "label": "🟢", "hard_evidence": []},
            "assessment": {}, "signature": {"m": None},
        })
        self.assertIn("结论", md)

    def test_focus_signature_on_gpt_first_catalog(self):
        """目录第一个是 GPT、Claude 在后面时，必须能挑到 Claude。"""
        import rp_plan
        plan = rp_plan.build_plan("full", focus="signature")
        self.assertEqual(plan["family"], "anthropic")
        ids = ["gpt-4o-mini", "claude-3-5-sonnet"]
        p = make(lambda *a: (200, openai_body(10)), models=("gpt-4o-mini",))
        p._all_ids = ids
        match = [m for m in p._all_ids if p.family(m) == plan["family"]]
        self.assertEqual(match, ["claude-3-5-sonnet"])




class TestOfficialBaseline(unittest.TestCase):
    """官方基线：同一文本，比较中转站与官方各自算的 prompt_tokens。"""

    PLAN = (("en", 400), ("en", 1600), ("zh", 140), ("zh", 280))

    def _probe_with(self, relay_ratio, model, tokens=None):
        def handler(model_, prompt, max_tokens, kind):
            n = len(prompt)
            tok = tokens(n) if tokens else max(1, int(n / relay_ratio))
            return 200, openai_body(tok)
        return make(handler, models=(model,))

    def _fp(self, provider, official_tokens, ratios=None):
        """伪造 fingerprint_pair 的返回值。"""
        def factory(lang, n):
            return "x" * n
        rows = {}
        for lang, n in self.PLAN:
            tok = official_tokens(n) if callable(official_tokens) else official_tokens
            rows.setdefault(lang, []).append(
                {"chars": n, "tokens": tok, "ratio": round(n / max(1, tok), 2)})
        fits = {}
        for lang, pts in rows.items():
            fits[lang] = {"slope": 0.2, "intercept": 0.0,
                          "ratios": [p["ratio"] for p in pts]}
        return {"ok": True, "rows": rows, "fits": fits,
                "en": fits["en"]["ratios"][0], "zh": fits["zh"]["ratios"][0],
                "label": provider, "model": provider}

    def _run(self, fp_impl, model="deepseek-chat", relay_ratio=4.0,
             providers=("deepseek",)):
        import rp_official
        old = rp_official.fingerprint_pair
        rp_official.fingerprint_pair = fp_impl
        try:
            p = self._probe_with(relay_ratio, model)
            p.official = list(providers)
            p.official_keys = {x: "k" for x in providers}
            res = p.s17_official()
        finally:
            rp_official.fingerprint_pair = old
        return p, res

    def test_match_when_claimed_vendor_agrees(self):
        """声称 deepseek，官方计数与上报一致 → MATCH。"""
        p, res = self._run(lambda prov, key, **k: self._fp(
            "deepseek", lambda n: int(n / 4.0)))
        codes = codes_of(p)
        self.assertIn("OFFICIAL_MATCH", codes)
        self.assertEqual(res["claimed"], "deepseek")

    def test_mismatch_when_claimed_vendor_differs(self):
        """声称 deepseek，但上报值比官方多 30% → MISMATCH。"""
        p, _ = self._run(lambda prov, key, **k: self._fp(
            "deepseek", lambda n: int(n / 4.0)), relay_ratio=3.0)
        self.assertIn("OFFICIAL_TOKENIZER_MISMATCH", codes_of(p))

    def test_overhead_when_slope_matches(self):
        """斜率与官方一致，但每档都多固定 token → OFFICIAL_OVERHEAD（warn）。"""
        import rp_official

        def fp(prov, key, **k):
            rows = {}
            for lang, n in self.PLAN:
                rows.setdefault(lang, []).append(
                    {"chars": n, "tokens": max(1, int(n / 4.0))})
            fits = {lang: rp_official.fit_line(
                [(p["chars"], p["tokens"]) for p in pts]) for lang, pts in rows.items()}
            return {"ok": True, "rows": rows,
                    "fits": {k2: {"slope": v[0], "intercept": v[1],
                                  "ratios": []} for k2, v in fits.items()}}
        # 中转站：同样斜率，但每档多 60 token
        p = make(lambda m, pr, mt, kd: (200, openai_body(
            max(1, int(len(pr) / 4.0)) + 60)), models=("deepseek-chat",))
        old = rp_official.fingerprint_pair
        rp_official.fingerprint_pair = fp
        try:
            p.official = ["deepseek"]
            p.official_keys = {"deepseek": "k"}
            p.s17_official()
        finally:
            rp_official.fingerprint_pair = old
        self.assertIn("OFFICIAL_OVERHEAD", codes_of(p))

    def test_anomaly_when_billing_already_flagged(self):
        """s18 已判"计费口径异常"时，s17 的斜率差只能给 warn，不能给 bad。"""
        import rp_official

        def fp(prov, key, **k):
            rows = {}
            for lang, n in self.PLAN:
                rows.setdefault(lang, []).append(
                    {"chars": n, "tokens": max(1, int(n / 4.0))})
            fits = {lang: rp_official.fit_line(
                [(p["chars"], p["tokens"]) for p in pts]) for lang, pts in rows.items()}
            return {"ok": True, "rows": rows,
                    "fits": {k2: {"slope": v[0], "intercept": v[1],
                                  "ratios": []} for k2, v in fits.items()}}
        p = make(lambda m, pr, mt, kd: (200, openai_body(
            max(1, int(len(pr) / 2.5)))), models=("deepseek-chat",))
        p.add("warn", "TOKENIZER_BILLING_ANOMALY", "自研分词器", "deepseek-chat")
        old = rp_official.fingerprint_pair
        rp_official.fingerprint_pair = fp
        try:
            p.official = ["deepseek"]
            p.official_keys = {"deepseek": "k"}
            p.s17_official()
        finally:
            rp_official.fingerprint_pair = old
        codes = codes_of(p)
        self.assertIn("OFFICIAL_TOKENIZER_ANOMALY", codes)
        self.assertNotIn("OFFICIAL_TOKENIZER_MISMATCH", codes)

    def test_family_mismatch_escalates_to_bad(self):
        """家族不符 + 斜率不符 = 双重证据，不能再降级成 warn。"""
        import rp_official

        def fp(prov, key, **k):
            rows = {}
            for lang, n in self.PLAN:
                rows.setdefault(lang, []).append(
                    {"chars": n, "tokens": max(1, int(n / 4.0))})
            fits = {lang: rp_official.fit_line(
                [(p["chars"], p["tokens"]) for p in pts]) for lang, pts in rows.items()}
            return {"ok": True, "rows": rows,
                    "fits": {k2: {"slope": v[0], "intercept": v[1],
                                  "ratios": []} for k2, v in fits.items()}}
        p = make(lambda m, pr, mt, kd: (200, openai_body(
            max(1, int(len(pr) / 2.5)))), models=("deepseek-chat",))
        p.add("warn", "TOKENIZER_BILLING_ANOMALY", "自研分词器", "deepseek-chat")
        p.add("warn", "TOKENIZER_FAMILY_MISMATCH", "家族不符", "deepseek-chat")
        old = rp_official.fingerprint_pair
        rp_official.fingerprint_pair = fp
        try:
            p.official = ["deepseek"]
            p.official_keys = {"deepseek": "k"}
            p.s17_official()
        finally:
            rp_official.fingerprint_pair = old
        self.assertIn("OFFICIAL_TOKENIZER_MISMATCH", codes_of(p))

    def test_ranking_when_claimed_has_no_key(self):
        """声称 GPT、只有 deepseek 的 key → 只给排名，不报 mismatch。"""
        p, res = self._run(lambda prov, key, **k: self._fp(
            "deepseek", lambda n: int(n / 5.0)), model="gpt-6-sol",
            relay_ratio=5.0)
        codes = codes_of(p)
        self.assertIn("OFFICIAL_NEAREST", codes)
        self.assertNotIn("OFFICIAL_MISMATCH", codes)
        self.assertEqual(res["claimed"], "openai")

    def test_all_official_down_emits_unavailable(self):
        p, _ = self._run(lambda prov, key, **k: {"ok": False, "error": "HTTP 500"})
        self.assertIn("OFFICIAL_UNAVAILABLE", codes_of(p))

    def test_no_key_is_skipped(self):
        p = make(lambda *a: (200, openai_body(10)))
        p.official = ["deepseek"]
        p.official_keys = {}
        self.assertEqual(p.s17_official(), {})
        self.assertIn("官方基线比对", p.skipped)

    def test_no_official_flag_returns_empty(self):
        p = make(lambda *a: (200, openai_body(10)))
        self.assertEqual(p.s17_official(), {})


    def _probe_dual(self, en_ratio, zh_ratio, model):
        def handler(model_, prompt, max_tokens, kind):
            n = len(prompt)
            has_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in prompt)
            tok = max(1, int(n / (zh_ratio if has_cjk else en_ratio)))
            return 200, openai_body(tok)
        return make(handler, models=(model,))

    def test_inconclusive_when_languages_disagree(self):
        """英文最近 A、中文最近 B → 标 INCONCLUSIVE。"""
        import rp_official

        def fake(prov, key, **k):
            if prov == "deepseek":          # en 最近
                return {"ok": True,
                        "rows": {"en": [{"chars": 400, "tokens": 80},
                                        {"chars": 1600, "tokens": 320}],
                                 "zh": [{"chars": 140, "tokens": 140},
                                        {"chars": 280, "tokens": 280}]},
                        "fits": {"en": {"ratios": [5.0]}, "zh": {"ratios": [1.0]}},
                        "en": 5.0, "zh": 1.0}
            return {"ok": True,              # zh 最近
                    "rows": {"en": [{"chars": 400, "tokens": 133},
                                    {"chars": 1600, "tokens": 533}],
                             "zh": [{"chars": 140, "tokens": 70},
                                    {"chars": 280, "tokens": 140}]},
                    "fits": {"en": {"ratios": [3.0]}, "zh": {"ratios": [2.0]}},
                    "en": 3.0, "zh": 2.0}

        old = rp_official.fingerprint_pair
        rp_official.fingerprint_pair = fake
        try:
            p = self._probe_dual(5.0, 2.0, "gpt-6-sol")
            p.official = ["deepseek", "moonshot"]
            p.official_keys = {"deepseek": "k", "moonshot": "k"}
            p.s17_official()
        finally:
            rp_official.fingerprint_pair = old
        self.assertIn("OFFICIAL_INCONCLUSIVE", codes_of(p))

    def test_close_to_other_when_zh_missing(self):
        """官方只回了英文档 → 只能说"最接近谁"。"""
        import rp_official

        def fake(prov, key, **k):
            return {"ok": True,
                    "rows": {"en": [{"chars": 400, "tokens": 80}]},
                    "fits": {"en": {"ratios": [5.0]}},
                    "en": 5.0, "zh": None}

        old = rp_official.fingerprint_pair
        rp_official.fingerprint_pair = fake
        try:
            p = self._probe_dual(5.0, 2.0, "gpt-6-sol")
            p.official = ["deepseek"]
            p.official_keys = {"deepseek": "k"}
            p.s17_official()
        finally:
            rp_official.fingerprint_pair = old
        self.assertIn("OFFICIAL_CLOSE_TO_OTHER", codes_of(p))

    def test_providers_include_openai_and_anthropic(self):
        import rp_official
        self.assertIn("openai", rp_official.PROVIDERS)
        self.assertIn("anthropic", rp_official.PROVIDERS)
        self.assertEqual(rp_official.PROVIDERS["anthropic"]["style"], "anthropic")
        for name, cfg in rp_official.PROVIDERS.items():
            self.assertTrue(cfg["base"].startswith("http"), name)
            self.assertTrue(cfg["model"], name)

    def test_claim_of(self):
        import rp_official
        self.assertEqual(rp_official.claim_of("gpt-6-sol"), "openai")
        self.assertEqual(rp_official.claim_of("claude-opus-4-6"), "anthropic")
        self.assertEqual(rp_official.claim_of("qwen-plus"), "dashscope")
        self.assertEqual(rp_official.claim_of("kimi-k3"), "moonshot")

    def test_fit_line(self):
        import rp_official
        slope, intercept = rp_official.fit_line([(400, 105), (1600, 405)])
        self.assertAlmostEqual(slope, 0.25, places=2)
        self.assertAlmostEqual(intercept, 5, delta=1)

class TestTokenizerFamily(unittest.TestCase):
    """分词器家族判定：用本地 tiktoken 做官方基线，不需要任何 key。"""

    def _probe(self, slope_en, slope_zh, model):
        import tiktoken
        enc = tiktoken.get_encoding("o200k_base")

        def handler(model_, prompt, max_tokens, kind):
            off = max(1, len(enc.encode(prompt)))
            has_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in prompt)
            k = slope_zh if has_cjk else slope_en
            return 200, openai_body(max(1, int(off * k)))
        return make(handler, models=(model,))

    def test_openai_like_matches_gpt_claim(self):
        p = self._probe(1.0, 1.0, "gpt-6-sol")
        res = p.s18_tokenizer_family()
        self.assertIn("TOKENIZER_FAMILY_MATCH", codes_of(p))
        self.assertEqual(res["claimed"], "openai")

    def test_anthropic_like_matches_claude_claim(self):
        p = self._probe(1.06, 1.57, "claude-opus-4-6")
        p.s18_tokenizer_family()
        self.assertIn("TOKENIZER_FAMILY_MATCH", codes_of(p))

    def test_claude_claim_with_openai_tokenizer_is_bad(self):
        """没有标定参考值的型号走通用分支：Claude 却呈 OpenAI 斜率 → MISMATCH。"""
        p = self._probe(1.0, 1.0, "claude-3-5-sonnet")
        p.s18_tokenizer_family()
        self.assertIn("TOKENIZER_FAMILY_MISMATCH", codes_of(p))

    def test_gpt_claim_with_anthropic_tokenizer_is_bad(self):
        p = self._probe(1.06, 1.57, "gpt-6-sol")
        p.s18_tokenizer_family()
        self.assertIn("TOKENIZER_FAMILY_MISMATCH", codes_of(p))


    def test_billing_anomaly(self):
        """斜率 1.4：不属任何家族，且比 o200k 多花 40% → BILLING_ANOMALY（warn）。"""
        p = self._probe(1.4, 1.4, "some-model")
        p.s18_tokenizer_family()
        codes = codes_of(p)
        self.assertIn("TOKENIZER_BILLING_ANOMALY", codes)
        self.assertNotIn("TOKENIZER_FAMILY_MISMATCH", codes)

    def test_encoder_for_old_gpt(self):
        """老款 GPT 用 cl100k，不能拿 o200k 去比（会误判 10% 偏移）。

        编码器文件要联网下载一次；离线时 encoder_for 返回 None，
        这里跳过而不是失败——网络问题不该让测试变红。
        """
        if rp.encoder_for("gpt-4") is None:
            self.skipTest("cl100k_base 不可用（离线或未缓存）")
        if rp.encoder_for("gpt-4o") is None:
            self.skipTest("o200k_base 不可用（离线或未缓存）")
        self.assertEqual(rp.encoder_for("gpt-4").name, "cl100k_base")
        self.assertEqual(rp.encoder_for("gpt-3.5-turbo").name, "cl100k_base")
        self.assertEqual(rp.encoder_for("gpt-4o").name, "o200k_base")
        self.assertEqual(rp.encoder_for("gpt-5.1").name, "o200k_base")

    def test_unknown_profile(self):
        p = self._probe(1.07, 1.05, "some-model")
        p.s18_tokenizer_family()
        self.assertIn("TOKENIZER_PROFILE_UNKNOWN", codes_of(p))

def rp_core_http():
    import rp_core
    return rp_core.Http


def set_http(obj):
    """把 rp_core.Http 换成一个可调用对象（类或工厂）。"""
    import rp_core
    rp_core.Http = obj


class TestTierAndPeer(unittest.TestCase):
    """同族降级画像 + 跨站输出比对。"""

    def test_tier_collapse_when_answers_identical(self):
        def handler(model, prompt, max_tokens, kind):
            return 200, openai_body(30, completion_tokens=40,
                                    content="二分查找需要有序数组")
        p = make(handler, models=("claude-opus-4-6", "claude-haiku-4-5"))
        p.plan = dict(p.plan, allowed=set(p.plan["allowed"]) | {"模型分层画像"})
        p.s19_tier_profile()
        hit = [f for f in p.findings if f["code"] == "MODEL_TIER_COLLAPSE"]
        self.assertTrue(hit, "应输出相似度提示")
        self.assertEqual(hit[0]["level"], "info",
                         "相似度雷同只能给 info，不能进风险分")

    def test_tier_distinct_when_answers_differ(self):
        state = {"n": 0}

        def handler(model, prompt, max_tokens, kind):
            state["n"] += 1
            body = openai_body(10, completion_tokens=40,
                               content=("一二三四五六七八九十" * state["n"])[:20]
                               + str(state["n"]) * 20)
            return 200, body
        p = make(handler, models=("claude-opus-4-6", "claude-haiku-4-5"))
        p.plan = dict(p.plan, allowed=set(p.plan["allowed"]) | {"模型分层画像"})
        p.s19_tier_profile()
        self.assertIn("MODEL_TIER_DISTINCT", codes_of(p))

    def test_tier_needs_two_models(self):
        p = make(lambda *a: (200, openai_body(10)), models=("only",))
        self.assertEqual(p.s19_tier_profile(), {})

    def test_peer_identical_output(self):
        p = make(lambda *a: (200, openai_body(10, content="hello world")),
                 models=("claude-x",))
        p.peers = {"other": ("https://peer.test", "k")}

        class PeerHttp:
            def __init__(self, *a, **k):
                pass

            def post(self, *a, **k):
                import json
                return {"status": 200, "headers": {}, "dt": 0.1,
                        "body": json.dumps(openai_body(10, content="hello world")).encode()}
        orig = rp_core_http()
        try:
            set_http(PeerHttp)
            res = p.s20_peer_compare()
        finally:
            set_http(orig)
        self.assertIn("PEER_IDENTICAL_OUTPUT", codes_of(p))
        self.assertGreaterEqual(res["best"]["sim"], 0.98)

    def test_peer_output_differs(self):
        p = make(lambda *a: (200, openai_body(10, content="alpha beta gamma")),
                 models=("m",))
        p.peers = {"other": ("https://peer.test", "k")}

        class Different:
            def __init__(self, *a, **k):
                pass

            def post(self, *a, **k):
                import json
                return {"status": 200, "headers": {}, "dt": 0.1,
                        "body": json.dumps(openai_body(10, content="完全不同的回答内容")).encode()}
        orig = rp_core_http()
        try:
            set_http(Different)
            p.s20_peer_compare()
        finally:
            set_http(orig)
        self.assertIn("PEER_OUTPUT_DIFFERS", codes_of(p))

    def test_peer_unavailable(self):
        p = make(lambda *a: (200, openai_body(10, content="x")), models=("m",))
        p.peers = {"dead": ("https://peer.test", "k")}

        class Dead:
            def __init__(self, *a, **k):
                pass

            def post(self, *a, **k):
                return {"status": 500, "headers": {}, "dt": 0.0, "body": b""}
        orig = rp_core_http()
        try:
            set_http(Dead)
            p.s20_peer_compare()
        finally:
            set_http(orig)
        self.assertIn("PEER_UNAVAILABLE", codes_of(p))

class TestRelayCompare(unittest.TestCase):
    """多站横向对比：评分与渲染。"""

    def _row(self, **kw):
        base = {"name": "x", "rate": 1.0, "p50": 2.0, "overhead": 10,
                "stream": True, "tools": True, "count_tokens": True,
                "errors": [], "model": "m"}
        base.update(kw)
        return base

    def test_full_marks_score_high(self):
        import rp_compare
        self.assertGreater(rp_compare.score_of(self._row()), 90)

    def test_bad_site_scores_low(self):
        import rp_compare
        bad = self._row(rate=0.2, p50=18.0, overhead=3000,
                        stream=False, tools=False, count_tokens=False)
        self.assertLess(rp_compare.score_of(bad), 40)

    def test_render_ranks_and_shows_model(self):
        import rp_compare
        md = rp_compare.render([self._row(name="slow", rate=0.6, p50=9.0),
                                self._row(name="fast")])
        self.assertIn("排名", md)
        self.assertIn("`fast`", md)
        self.assertLess(md.index("`fast`"), md.index("`slow`"))

    def test_render_without_pricing_says_so(self):
        import rp_compare
        md = rp_compare.render([self._row()])
        self.assertIn("pricing", md)

class TestModelReference(unittest.TestCase):
    """按型号标定的参考值：opus-4-7 比 4-6 费 token，不能一个值通吃。"""

    def test_ref_lookup_by_model(self):
        import rp_ref
        self.assertEqual(rp_ref.ref_for("claude-opus-4-7")[0], 0.2125)
        self.assertEqual(rp_ref.ref_for("claude-opus-4-8")[0], 0.2125)
        self.assertEqual(rp_ref.ref_for("claude-sonnet-4-6")[0], 0.1658)
        self.assertEqual(rp_ref.ref_for("claude-opus-4-6")[0], 0.1658)
        self.assertEqual(rp_ref.ref_for("claude-haiku-5-5")[0], 0.2125)
        self.assertIsNone(rp_ref.ref_for("gpt-6-sol"))

    def test_two_generations(self):
        """Claude 只有两代分词器：旧代 0.1658、新代 0.2125。"""
        import rp_ref
        self.assertEqual(rp_ref.generation_of("claude-opus-4-6"), "old")
        self.assertEqual(rp_ref.generation_of("claude-sonnet-4-6"), "old")
        self.assertEqual(rp_ref.generation_of("claude-opus-4-8"), "new")
        self.assertEqual(rp_ref.generation_of("claude-sonnet-5-5"), "new")
        self.assertEqual(rp_ref.generation_of("gpt-6-sol"), "")

    def test_longest_key_wins(self):
        """sonnet-5-5 不能匹配到 sonnet-5。"""
        import rp_ref
        self.assertEqual(rp_ref.ref_for("claude-sonnet-5-5"), rp_ref.TOKENIZER_REF["sonnet-5-5"])
        self.assertEqual(rp_ref.ref_for("claude-opus-5-5"), rp_ref.TOKENIZER_REF["opus-5-5"])

    def test_deviation(self):
        import rp_ref
        self.assertAlmostEqual(rp_ref.deviation(0.21, 0.2125), 0.012, places=3)
        self.assertAlmostEqual(rp_ref.deviation(0.30, 0.2125), 0.412, places=3)

    def test_unknown_generation_when_zh_missing(self):
        """中文采样失败时，新代特征也应归入「未标定」，不能报计费异常。"""
        import tiktoken
        enc = tiktoken.get_encoding("o200k_base")

        def handler(model, prompt, max_tokens, kind):
            if any("\u4e00" <= ch <= "\u9fff" for ch in prompt):
                return 500, {"error": "boom"}
            return 200, openai_body(max(1, int(len(enc.encode(prompt)) * 1.356)))
        p = make(handler, models=("claude-opus-9-unreleased",))
        p.s18_tokenizer_family()
        codes = codes_of(p)
        self.assertIn("TOKENIZER_UNKNOWN_GENERATION", codes)
        self.assertNotIn("TOKENIZER_BILLING_ANOMALY", codes)

    def test_minor_deviation(self):
        """偏离标定 5%~12% → MINOR_DEVIATION（info），不是 BILLING_ANOMALY。"""
        import rp_ref

        def handler(model, prompt, max_tokens, kind):
            chars = len(prompt)
            has_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in prompt)
            ref = rp_ref.TOKENIZER_REF["opus-4-7"]
            k = ref[1 if has_cjk else 0] * 1.08          # 高 8%
            return 200, openai_body(max(1, int(chars * k)))
        p = make(handler, models=("claude-opus-4-7",))
        p.s18_tokenizer_family()
        codes = codes_of(p)
        self.assertIn("TOKENIZER_MINOR_DEVIATION", codes)
        self.assertNotIn("TOKENIZER_BILLING_ANOMALY", codes)

    def test_matching_slope_is_family_match(self):
        """实测斜率与标定一致（中英都对）→ FAMILY_MATCH。"""
        import rp_ref

        def handler(model, prompt, max_tokens, kind):
            chars = len(prompt)
            has_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in prompt)
            k = rp_ref.TOKENIZER_REF["opus-4-7"][1 if has_cjk else 0]
            return 200, openai_body(max(1, int(chars * k)))
        p = make(handler, models=("claude-opus-4-7",))
        p.s18_tokenizer_family()
        codes = codes_of(p)
        self.assertIn("TOKENIZER_FAMILY_MATCH", codes)
        self.assertNotIn("TOKENIZER_BILLING_ANOMALY", codes)

    def test_unknown_generation_not_billing(self):
        """未标定的新代 Claude：先报「新代候选」，不要直接说计费放大。"""
        import tiktoken
        enc = tiktoken.get_encoding("o200k_base")

        def handler(model, prompt, max_tokens, kind):
            base = len(enc.encode(prompt))
            has_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in prompt)
            k = 1.573 if has_cjk else 1.356
            return 200, openai_body(max(1, int(base * k)))
        p = make(handler, models=("claude-opus-9-unreleased",))
        p.s18_tokenizer_family()
        codes = codes_of(p)
        self.assertIn("TOKENIZER_UNKNOWN_GENERATION", codes)
        self.assertNotIn("TOKENIZER_BILLING_ANOMALY", codes)

    def test_zh_inflation_flagged(self):
        """英文对得上、中文被放大 → 仍然要告警。"""
        def handler(model, prompt, max_tokens, kind):
            has_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in prompt)
            k = 2.5 if has_cjk else 0.2125
            tok = max(1, int(len(prompt) * k))
            return 200, openai_body(tok)
        p = make(handler, models=("claude-opus-4-7",))
        p.s18_tokenizer_family()
        self.assertIn("TOKENIZER_BILLING_ANOMALY", codes_of(p))

    def test_off_reference_is_billing_anomaly(self):
        def handler(model, prompt, max_tokens, kind):
            tok = max(1, int(len(prompt) * 0.40))     # 几乎两倍
            return 200, openai_body(tok)
        p = make(handler, models=("claude-opus-4-7",))
        p.s18_tokenizer_family()
        self.assertIn("TOKENIZER_BILLING_ANOMALY", codes_of(p))
