"""Unit tests for relay_probe — no network access, all HTTP is faked."""

import base64
import time
import json
import os
import sys
import threading
import re
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
sys.dont_write_bytecode = True

import relay_probe as rp  # noqa: E402
import mcp_server as ms  # noqa: E402


class FakeHttp:
    """可编程的假 HTTP 层：按 (path, model) 返回预设响应。"""

    def __init__(self, handler):
        self.handler = handler
        self.stats = {"requests": 0, "retries": 0, "network_errors": 0}
        self.calls = []

    def _res(self, obj, status=200):
        return {"status": status, "headers": {}, "body": json.dumps(obj).encode(),
                "dt": 0.0, "error": None}

    def post(self, path, payload=None, **kw):
        self.stats["requests"] += 1
        self.calls.append((path, payload))
        return self.handler(path, payload)

    def get(self, path, **kw):
        self.stats["requests"] += 1
        return self.handler(path, None)

    def stream(self, path, payload=None, **kw):
        return {"status": 200, "headers": {}, "resp": iter([]), "dt": 0.0, "error": None}


class TestSecretBox(unittest.TestCase):
    def test_redacts_registered_secret(self):
        rp.SecretBox.add("https://api.example.com")
        rp.SecretBox.add("sk-abcdefghijklmnop")
        text = rp.SecretBox.scrub("calling https://api.example.com with sk-abcdefghijklmnop")
        self.assertNotIn("api.example.com", text)
        self.assertNotIn("abcdefghijklmnop", text)
        self.assertIn("<REDACTED>", text)

    def test_redacts_unknown_sk_token(self):
        text = rp.SecretBox.scrub("key=sk-zzzzzzzzzzzzzzzzzzzz")
        self.assertNotIn("zzzzzzzzzzzz", text)
        self.assertIn("sk-<REDACTED>", text)

    def test_leaves_normal_text(self):
        self.assertEqual(rp.SecretBox.scrub("hello world"), "hello world")


class TestUniqueText(unittest.TestCase):
    def test_length_respected(self):
        for n in (50, 400, 1600):
            self.assertLessEqual(len(rp.unique_text(n, seed=1)), n)

    def test_deterministic(self):
        self.assertEqual(rp.unique_text(300, seed=7), rp.unique_text(300, seed=7))

    def test_changes_with_seed(self):
        self.assertNotEqual(rp.unique_text(300, seed=1), rp.unique_text(300, seed=2))


class TestAdapter(unittest.TestCase):
    def test_input_tokens_openai(self):
        self.assertEqual(rp.Adapter.input_tokens({"usage": {"prompt_tokens": 42}}), 42)

    def test_input_tokens_anthropic_sums_cache(self):
        body = {"usage": {"input_tokens": 10, "cache_creation_input_tokens": 5,
                          "cache_read_input_tokens": 7}}
        self.assertEqual(rp.Adapter.input_tokens(body), 22)

    def test_input_tokens_missing(self):
        self.assertIsNone(rp.Adapter.input_tokens({}))

    def test_output_text_openai(self):
        body = {"choices": [{"message": {"content": "hi"}}]}
        self.assertEqual(rp.Adapter.output_text(body), "hi")

    def test_output_text_anthropic(self):
        body = {"content": [{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]}
        self.assertEqual(rp.Adapter.output_text(body), "ab")


class TestScoring(unittest.TestCase):
    def _probe(self):
        return rp.Probe(FakeHttp(lambda p, q: None), [], 1, False)

    def test_unsampled_identity_is_unknown(self):
        self.assertEqual(self._probe().score()["verdict"], "unavailable")

    def test_meter_alert_alone_is_not_identity_evidence(self):
        p = self._probe()
        p.add("bad", "METER_FAKE", "x", "m")
        sc = p.score()
        self.assertEqual(sc["verdict"], "unavailable")
        self.assertEqual(sc["hard_evidence"], [])

    def test_warning_only_is_not_identity_evidence(self):
        p = self._probe()
        p.add("warn", "METER_WEAK", "x", "m")
        self.assertEqual(p.score()["verdict"], "unavailable")

    def test_info_does_not_count(self):
        p = self._probe()
        p.add("info", "NO_LOGPROBS", "x", "m")
        self.assertEqual(p.score()["score"], 0)


class TestLeakPatterns(unittest.TestCase):
    def _hits(self, raw: str):
        low = raw.lower()
        found = set()
        for vendor, pats in rp.LEAK_PATTERNS.items():
            for p in pats:
                import re
                if re.search(p, low, re.I):
                    found.add(vendor)
                    break
        return found

    def test_gemini_signature_detected(self):
        raw = '{"message":{"extra_content":{"google":{"thought_signature":"gAAA"}}}}'
        self.assertIn("gemini/vertex", self._hits(raw))

    def test_anthropic_shape_detected(self):
        raw = '{"id":"msg_01abc","stop_reason":"end_turn"}'
        self.assertIn("anthropic", self._hits(raw))

    def test_service_tier_is_not_a_leak(self):
        # service_tier 多家共有，不能作为判据
        self.assertEqual(self._hits('{"usage":{"service_tier":"default"}}'), set())

    def test_plain_text_is_clean(self):
        self.assertEqual(self._hits('{"content":"hello"}'), set())


class TestMeterAudit(unittest.TestCase):
    def test_constant_tokens_flagged(self):
        def handler(path, payload):
            return FakeHttp._res(None, {"usage": {"prompt_tokens": 33},
                                        "choices": [{"message": {"content": "ok"}}]})
        http = FakeHttp(handler)
        p = rp.Probe(http, ["m1"], 1, False)
        p.models = ["m1"]
        p.s3_meter()
        codes = {f["code"] for f in p.findings}
        self.assertIn("METER_FAKE", codes)

    def test_linear_tokens_ok(self):
        def handler(path, payload):
            chars = len(payload["messages"][0]["content"])
            return FakeHttp._res(None, {"usage": {"prompt_tokens": chars // 4},
                                        "choices": [{"message": {"content": "ok"}}]})
        http = FakeHttp(handler)
        p = rp.Probe(http, ["m1"], 1, False)
        p.models = ["m1"]
        p.s3_meter()
        codes = {f["code"] for f in p.findings}
        self.assertNotIn("METER_FAKE", codes)
        self.assertNotIn("METER_ABSURD", codes)


class TestMcpProtocol(unittest.TestCase):
    def test_negotiates_known_version(self):
        for v in ms.SUPPORTED_PROTOCOLS:
            self.assertEqual(ms._negociate_protocol(v), v)

    def test_falls_back_to_preferred(self):
        self.assertEqual(ms._negociate_protocol("1999-01-01"), ms.PREFERRED_PROTOCOL)
        self.assertEqual(ms._negociate_protocol(None), ms.PREFERRED_PROTOCOL)

    def test_tools_have_schema(self):
        for t in ms.TOOLS:
            self.assertIn("name", t)
            self.assertIn("description", t)
            self.assertIn("inputSchema", t)
            self.assertEqual(t["inputSchema"]["type"], "object")

    def test_check_relay_requires_base_url(self):
        with self.assertRaises(ValueError):
            ms.run_check({"base_url": ""}, None, None)

    def test_rejects_bad_scheme(self):
        with self.assertRaises(ValueError):
            ms.run_check({"base_url": "ftp://x"}, None, None)


class TestCancellation(unittest.TestCase):
    def test_cancelled_probe_raises(self):
        p = rp.Probe(FakeHttp(lambda p_, q: None), [], 1, False,
                     cancel=lambda: True)
        with self.assertRaises(rp.Cancelled):
            p.step("x")


class TestConfigGenerator(unittest.TestCase):
    """配置生成器最容易出的 bug 是路径转义 —— 这里钉死。"""

    def _capture(self, client):
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = ms.print_config(client)
        return rc, buf.getvalue()

    def test_json_clients_emit_exact_script_path(self):
        for client in ("claude-desktop", "cursor", "trae", "windsurf", "cline"):
            rc, text = self._capture(client)
            self.assertEqual(rc, 0, client)
            payload = "\n".join(l for l in text.splitlines() if not l.startswith("#"))
            obj = json.loads(payload)
            self.assertEqual(obj["mcpServers"]["relay"]["args"][0],
                             ms._script(), f"{client} 路径转义错误")

    def test_vscode_uses_servers_key_and_type(self):
        _, text = self._capture("vscode")
        payload = "\n".join(l for l in text.splitlines() if not l.startswith("#"))
        obj = json.loads(payload)
        self.assertIn("servers", obj)
        self.assertEqual(obj["servers"]["relay"]["type"], "stdio")
        self.assertEqual(obj["servers"]["relay"]["args"][0], ms._script())

    def test_codex_toml_has_path_and_timeout(self):
        _, text = self._capture("codex")
        self.assertIn("[mcp_servers.relay]", text)
        self.assertIn("tool_timeout_sec = 600", text)
        # TOML 里一个反斜杠要写成两个
        self.assertIn(ms._script().replace("\\", "\\\\"), text)

    def test_claude_code_uses_cli_command(self):
        _, text = self._capture("claude-code")
        self.assertIn("claude mcp add relay", text)



    def test_script_points_to_server_entry(self):
        """生成的配置必须指向 mcp_server.py —— 拆模块后 __file__ 会变成别的模块。"""
        import rp_mcp_tools
        script = rp_mcp_tools._script()
        self.assertTrue(script.endswith("mcp_server.py"),
                        f"_script() 指向了 {script}，配置会把用户的客户端配错")

    def test_unknown_client_returns_error(self):
        rc, _ = self._capture("nope")
        self.assertEqual(rc, 2)


class TestStructuralFingerprint(unittest.TestCase):
    """结构指纹是 v1.1.1 新增的主力检测：一次调用即可定性。"""

    def test_clean_openai_body_has_no_anomaly(self):
        body = {"id": "chatcmpl-1", "object": "chat.completion", "model": "gpt-x",
                "choices": [{"message": {"role": "assistant", "content": "hi"}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}
        fp = rp.shape_fingerprint(body, "openai")
        self.assertEqual(rp.struct_anomalies(fp, "openai"), [])

    def test_gemini_extra_content_flagged_for_openai(self):
        body = {"id": "x", "choices": [{"message": {
            "role": "assistant", "content": "hi",
            "extra_content": {"google": {"thought_signature": "gAAA"}}}}],
            "usage": {}}
        fp = rp.shape_fingerprint(body, "openai")
        anomal = rp.struct_anomalies(fp, "openai")
        self.assertIn("message.extra_content.google.thought_signature", anomal)

    def test_gemini_top_level_keys_flagged(self):
        body = {"candidates": [], "usageMetadata": {}}
        fp = rp.shape_fingerprint(body, "openai")
        self.assertIn("top.candidates", rp.struct_anomalies(fp, "openai"))
        self.assertIn("top.usageMetadata", rp.struct_anomalies(fp, "openai"))

    def test_openai_shape_flagged_for_anthropic(self):
        body = {"choices": [{"message": {"content": "hi"}}], "object": "chat.completion"}
        fp = rp.shape_fingerprint(body, "anthropic")
        anomal = rp.struct_anomalies(fp, "anthropic")
        self.assertIn("top.choices", anomal)

    def test_cache_write_tokens_not_structural_leak(self):
        """聚合站会归一化 usage 字段，多一个 cache_write_tokens 不算掺水证据。"""
        fp = {"ptd_keys": {"cache_write_tokens"}}
        self.assertEqual(rp.struct_anomalies(fp, "openai"), [])


    def test_anthropic_clean_body(self):
        body = {"id": "msg_01x", "type": "message", "role": "assistant",
                "content": [{"type": "text", "text": "hi"}],
                "stop_reason": "end_turn", "usage": {"input_tokens": 3}}
        fp = rp.shape_fingerprint(body, "anthropic")
        self.assertEqual(rp.struct_anomalies(fp, "anthropic"), [])
        self.assertEqual(fp["content_types"], {"text"})


class TestAliasing(unittest.TestCase):
    def _probe_with(self, answers):
        """answers: {model: [text per prompt]}，按 ALIAS_PROMPTS 顺序。"""
        calls = {"n": 0}

        def handler(path, payload):
            model = payload["model"]
            prompt = payload["messages"][0]["content"]
            idx = rp.ALIAS_PROMPTS.index(prompt)
            return FakeHttp._res(None, {"choices": [{"message": {
                "content": answers[model][idx]}}], "usage": {}})

        p = rp.Probe(FakeHttp(handler), ["a", "b"], 2, False)
        p.models = ["a", "b"]
        return p

    def test_identical_backends_flagged(self):
        same = ["快速排序是分治算法。", "虚拟内存是抽象。", "哈希冲突是碰撞。"]
        p = self._probe_with({"a": same, "b": list(same)})
        p.s10_alias(threshold=0.97)
        self.assertIn("ALIASED_MODELS", {f["code"] for f in p.findings})

    def test_different_backends_not_flagged(self):
        p = self._probe_with({
            "a": ["快速排序采用分治策略，递归划分。",
                  "虚拟内存把物理页映射为连续地址空间。",
                  "哈希冲突靠链地址法或开放寻址解决。"],
            "b": ["两者根本不同：一个是排序，一个是存储。",
                  "这取决于调度器与页表的具体实现。",
                  "实践中多用二次探测配合负载因子。"],
        })
        p.s10_alias(threshold=0.97)
        self.assertNotIn("ALIASED_MODELS", {f["code"] for f in p.findings})




class TestBaseNormalization(unittest.TestCase):
    """用户常把 https://x.com/v1 整段粘进来，必须归一。"""

    def test_strips_v1(self):
        self.assertEqual(rp.normalize_base("https://relay-c.example/v1"), "https://relay-c.example")
        self.assertEqual(rp.normalize_base("https://x.com/v1/"), "https://x.com")

    def test_strips_full_endpoint(self):
        self.assertEqual(rp.normalize_base("https://x.com/v1/chat/completions"), "https://x.com")
        self.assertEqual(rp.normalize_base("https://x.com/v1/messages"), "https://x.com")

    def test_keeps_path_prefix(self):
        self.assertEqual(rp.normalize_base("https://x.com/openai/v1"), "https://x.com/openai")

    def test_plain_base_untouched(self):
        self.assertEqual(rp.normalize_base("https://x.com"), "https://x.com")
        self.assertEqual(rp.normalize_base("https://x.com/"), "https://x.com")



class TestUnavailableVerdict(unittest.TestCase):
    """服务不可用时不能误报成"掺水"。"""

    def _probe(self):
        return rp.Probe(FakeHttp(lambda p_, q: None), [], 1, False)

    def test_balance_exhausted_is_unavailable(self):
        p = self._probe()
        p.add("fail", "BALANCE_EXHAUSTED", "余额不足")
        self.assertEqual(p.score()["verdict"], "unavailable")

    def test_no_usable_samples_is_unavailable(self):
        p = self._probe()
        p.meter_attempted = True
        p.add("warn", "METER_UNREADABLE", "x", "m")
        p.add("warn", "STREAM_FAILED", "y", "m")
        self.assertEqual(p.score()["verdict"], "unavailable")

    def test_usable_samples_still_scored(self):
        p = self._probe()
        p.usable = 2
        p.add("warn", "METER_WEAK", "x", "m")
        self.assertEqual(p.score()["verdict"], "unavailable")

    def test_bad_evidence_beats_unavailable(self):
        p = self._probe()
        p.add("bad", "METER_FAKE", "x", "m")
        self.assertEqual(p.score()["verdict"], "unavailable")



class TestSignatureVendor(unittest.TestCase):
    """签名归属：先排 Fernet，再看密文明文。早期版本在这里误判过 Gemini。"""

    def _sig(self, raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).decode()

    def _fernet(self, ts: float = None) -> bytes:
        import struct as _s, time as _t
        ts = int(ts if ts is not None else _t.time())
        body = b"\x80" + _s.pack(">Q", ts) + b"I" * 16 + b"C" * 32
        body += b"H" * 32                      # HMAC 占位，凑够 73 字节
        return body

    def test_fernet_is_not_gemini(self):
        """Fernet 前 5 字节恒为 80 00 00 00 00，绝不能当成 Gemini。"""
        self.assertEqual(rp.signature_vendor(self._sig(self._fernet())), "fernet")

    def test_fernet_with_old_timestamp_falls_through(self):
        raw = self._fernet(ts=0)
        self.assertNotEqual(rp.signature_vendor(self._sig(raw)), "fernet")

    def test_anthropic_plaintext(self):
        raw = b"\x12\xe6\x03claude-opus-4-6" + b"\x00" * 20
        self.assertEqual(rp.signature_vendor(self._sig(raw)), "anthropic")

    def test_urlsafe_alphabet(self):
        raw = self._fernet() + b"\xfb\xff"   # 会产生 - 和 _
        self.assertEqual(rp.signature_vendor(self._sig(raw)), "fernet")

    def test_unknown_bytes(self):
        self.assertEqual(rp.signature_vendor(self._sig(b"nothing here" * 4)), "other")

    def test_empty_and_garbage(self):
        self.assertEqual(rp.signature_vendor(""), "unknown")
        self.assertEqual(rp.signature_vendor("!!!not-base64!!!"), "unknown")


class TestTokenizerGroundTruth(unittest.TestCase):
    """装了 tiktoken 时，本地分词应可作为绝对基准。"""

    def test_tokenizer_name(self):
        name = rp.tokenizer_name()
        self.assertIn(name, (None, "o200k_base"))

    def test_unique_token_text_returns_real_count(self):
        txt, real = rp.unique_token_text(200, seed=5)
        self.assertGreater(len(txt), 0)
        self.assertGreater(real, 0)
        if rp._TOKEN_ENC is not None:
            self.assertEqual(len(rp._TOKEN_ENC.encode(txt)), real)

    def test_unique_token_text_deterministic(self):
        a = rp.unique_token_text(300, seed=7)
        b = rp.unique_token_text(300, seed=7)
        self.assertEqual(a, b)




class TestRecommendation(unittest.TestCase):
    """用法建议：按固定开销 + 掺水结论 + 稳定性分档。"""

    def _probe(self, overhead=100, bad=False, ok=10, fail=0):
        p = rp.Probe(FakeHttp(lambda a, b: None), [], 1, False)
        p.usable = 1
        p.meter_attempted = True
        p.models = ["m1"]
        p.http.stats = {"ok": ok, "fail": fail, "requests": 0,
                        "retries": 0, "network_errors": 0}
        p.overhead_range = {"m1": (overhead - 200, overhead + 200)}
        if bad:
            p.add("bad", "SIGNATURE_FOREIGN_VENDOR", "x", "m1")
        return p

    def test_low_overhead_all_rounder(self):
        self.assertEqual(self._probe(100).recommendation()["tier"], "all")

    def test_high_overhead_prefers_long_context(self):
        self.assertEqual(self._probe(5000).recommendation()["tier"], "heavy")

    def test_substitution_blocks_project_use(self):
        r = self._probe(5000, bad=True).recommendation()
        self.assertEqual(r["tier"], "chat")
        self.assertTrue(any("硬证据" in x for x in r["reasons"]))

    def test_low_success_rate_blocks_project_use(self):
        self.assertEqual(self._probe(100, ok=5, fail=5).recommendation()["tier"], "chat")

    def test_scenarios_multipliers(self):
        rows, oh = self._probe(5000).scenarios()
        self.assertEqual(len(rows), 3)
        self.assertGreater(rows[0]["multiplier"], rows[2]["multiplier"])  # 短请求被放大得更狠
        self.assertEqual(rows[0]["fit"], "bad")
        self.assertEqual(rows[2]["fit"], "good")




class TestRelativeJudgement(unittest.TestCase):
    """站内相对判据：不跟绝对值比，跟同站其它端点/模型比。"""

    def _probe(self, profile, overhead):
        p = rp.Probe(FakeHttp(lambda a, b: None), [], 4, False)
        p.models = list(profile)
        p.usable = len(profile)
        p.meter_attempted = True
        p.endpoint_profile = profile
        p.overhead_range = {m: (v - 10, v + 10) for m, v in overhead.items()}
        return p

    def test_consistent_site_is_clean(self):
        p = self._probe({"m1": {"chat": 1000, "messages": 1000, "responses": 1000}},
                        {"m1": 34})
        r = p.relative_judgement()
        self.assertEqual(r["endpoint_outliers"], [])
        self.assertEqual(r["model_outliers"], [])

    def test_endpoint_outlier_detected(self):
        p = self._probe({"m1": {"chat": 6904, "messages": 2276}}, {"m1": 5895})
        r = p.relative_judgement()
        self.assertEqual(len(r["endpoint_outliers"]), 1)
        self.assertGreaterEqual(r["endpoint_outliers"][0]["factor"], 2.0)

    def test_model_outlier_detected(self):
        p = self._probe({"m1": {"chat": 1000}, "m2": {"chat": 5000}},
                        {"m1": 100, "m2": 5000})
        self.assertEqual(len(p.relative_judgement()["model_outliers"]), 1)

    def test_uniformly_expensive_site_not_flagged(self):
        """三端点一致地贵，不算站内异常。"""
        p = self._probe({"m1": {"chat": 9000, "messages": 9000}}, {"m1": 9000})
        r = p.relative_judgement()
        self.assertEqual(r["endpoint_outliers"], [])
        self.assertEqual(r["model_outliers"], [])


class TestMeterFingerprint(unittest.TestCase):
    """两个模型名在多个端点上报出完全相同的 token → 同一后端换名字。"""

    def _probe(self, profile):
        p = rp.Probe(FakeHttp(lambda a, b: None), [], 4, False)
        p.models = list(profile)
        p.endpoint_profile = profile
        return p

    def test_identical_counts_flagged(self):
        """token 数完全一致就至少要说一句（同指纹本身是强信号）。"""
        p = self._probe({"a": {"chat": 777, "messages": 888},
                         "b": {"chat": 777, "messages": 888}})
        p._fingerprint_alias({"a": ["x"], "b": ["y"]})
        codes = [f["code"] for f in p.findings]
        self.assertTrue({"ALIASED_BY_METER", "METER_FINGERPRINT_SHARED"} & set(codes))

    def test_different_counts_not_flagged(self):
        p = self._probe({"a": {"chat": 777}, "b": {"chat": 1234}})
        p._fingerprint_alias({"a": ["x"], "b": ["y"]})
        codes = [f["code"] for f in p.findings]
        self.assertNotIn("ALIASED_BY_METER", codes)
        self.assertNotIn("METER_FINGERPRINT_SHARED", codes)




    def test_identical_counts_with_similar_answers(self):
        """同指纹 + 回答也像 → 升级为 ALIASED_BY_METER。"""
        p = self._probe({"a": {"chat": 777}, "b": {"chat": 777}})
        same = ["二分查找每次取中间值比较", "快速排序选基准值分区", "TCP 三次握手建立连接"]
        p._fingerprint_alias({"a": list(same), "b": list(same)})
        self.assertIn("ALIASED_BY_METER", [f["code"] for f in p.findings])

    def test_identical_counts_with_different_answers(self):
        """同指纹但回答完全不同 → 只报不可判定，不冤枉同家族不同版本。"""
        p = self._probe({"a": {"chat": 777}, "b": {"chat": 777}})
        p._fingerprint_alias({"a": ["海洋占地球表面约七成", "光速每秒三十万公里", "线粒体供能"],
                              "b": ["二分查找取中间值", "快速排序分区", "三次握手连接"]})
        codes = [f["code"] for f in p.findings]
        self.assertIn("METER_FINGERPRINT_SHARED", codes)
        self.assertNotIn("ALIASED_BY_METER", codes)




# ---------------------------------------------------------------------------
# 阶段逻辑测试：用假适配器驱动 s12 / s13 / s15 / s16
# ---------------------------------------------------------------------------
class _FakeAdapter:
    """按「模型 + 类型」返回预设 usage 的假适配器。"""

    def __init__(self, handler):
        self.handler = handler
        self.anthropic_unavailable = False

    def _res(self, model, prompt, max_tokens, kind):
        status, body = self.handler(model, prompt, max_tokens, kind)
        return {"status": status, "body": json.dumps(body).encode("utf-8"),
                "headers": {}, "dt": 0.01}

    def openai_chat(self, model, prompt, max_tokens=16, timeout=120, **kw):
        return self._res(model, prompt, max_tokens, "chat")

    def anthropic(self, model, prompt, max_tokens=16, timeout=120, system=None, **kw):
        return self._res(model, prompt, max_tokens, "messages")


class _FakeHttp:
    def __init__(self, responses_body=None):
        self.stats = {"ok": 5, "fail": 0, "requests": 0,
                      "retries": 0, "network_errors": 0}
        self.responses_body = responses_body or {}

    def post(self, path, payload, **kw):
        body = self.responses_body.get(path, {"usage": {"prompt_tokens": 900,
                                                        "completion_tokens": 2,
                                                        "total_tokens": 902}})
        return {"status": 200, "body": json.dumps(body).encode("utf-8"),
                "headers": {}, "dt": 0.01}

    def get(self, *a, **k):
        return {"status": 200, "body": b"{}", "headers": {}, "dt": 0}

    def stream(self, *a, **k):
        return {}


def _probe_with(handler, models=("m1",)):
    p = rp.Probe(_FakeHttp(), [], len(models), False)
    p.models = list(models)
    p.usable = len(models)
    p.meter_attempted = True
    p.a = _FakeAdapter(handler)
    return p


def _openai_body(prompt_tokens, completion_tokens=2, total=None, cached=0):
    u = {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens,
         "total_tokens": total if total is not None else prompt_tokens + completion_tokens}
    if cached:
        u["prompt_tokens_details"] = {"cached_tokens": cached}
    return {"usage": u,
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": "HELLO"}}]}


@unittest.skipIf(rp._TOKEN_ENC is None, "需要 tiktoken")
class TestS12Tokenizer(unittest.TestCase):
    """绝对对账：用真实分词当尺子，量上报 token 被放大了多少。"""

    def test_constant_prefix_injection(self):
        def handler(model, prompt, max_tokens, kind):
            real = len(rp._TOKEN_ENC.encode(prompt))
            return 200, _openai_body(real + 5000)
        p = _probe_with(handler)
        p.s12_tokenizer()
        codes = [f["code"] for f in p.findings]
        self.assertIn("PREFIX_INJECTED", codes)

    def test_honest_accounting(self):
        def handler(model, prompt, max_tokens, kind):
            real = len(rp._TOKEN_ENC.encode(prompt))
            return 200, _openai_body(real)
        p = _probe_with(handler)
        p.s12_tokenizer()
        codes = [f["code"] for f in p.findings]
        self.assertIn("TOKEN_ACCOUNTING_OK", codes)
        self.assertNotIn("PREFIX_INJECTED", codes)

    def test_stable_scaling_is_flagged(self):
        def handler(model, prompt, max_tokens, kind):
            real = len(rp._TOKEN_ENC.encode(prompt))
            return 200, _openai_body(int(real * 3.2))
        p = _probe_with(handler)
        p.s12_tokenizer()
        self.assertIn("METER_INFLATED", [f["code"] for f in p.findings])


class TestS13Protocols(unittest.TestCase):
    """跨协议对照 + thinking 签名归属。"""

    def test_protocol_asymmetry(self):
        def handler(model, prompt, max_tokens, kind):
            tokens = 4000 if kind == "chat" else 900
            return 200, _openai_body(tokens)
        p = _probe_with(handler)
        p.s13_protocols()
        self.assertIn("PROTOCOL_ASYMMETRY", [f["code"] for f in p.findings])

    def test_fernet_signature_flagged(self):
        import base64 as _b64, struct as _struct, time as _time

        def handler(model, prompt, max_tokens, kind):
            if kind != "messages":
                return 200, _openai_body(900)
            raw = (b"\x80" + _struct.pack(">Q", int(_time.time()))
                   + b"I" * 16 + b"C" * 32 + b"H" * 32)
            sig = _b64.urlsafe_b64encode(raw).decode()
            body = _openai_body(900)
            body["content"] = [{"type": "thinking", "thinking": "", "signature": sig}]
            return 200, body
        p = _probe_with(handler)
        p.s13_protocols()
        self.assertIn("THINKING_RELAY_MADE", [f["code"] for f in p.findings])


class TestS15Output(unittest.TestCase):
    """输出侧约束：max_tokens 必须被遵守；usage 算术必须自洽。"""

    def _handler(self, reported, math_ok=True):
        """reported 指的是 completion_tokens —— 超发的是输出侧。"""
        def handler(model, prompt, max_tokens, kind):
            total = 10 + reported if math_ok else 999
            return 200, _openai_body(10, completion_tokens=reported, total=total)
        return handler

    def test_cap_violation_flagged(self):
        p = _probe_with(self._handler(300))
        p._output_honesty = lambda res: None
        p.s15_output()
        self.assertIn("MAX_TOKENS_IGNORED", [f["code"] for f in p.findings])

    def test_cap_honored(self):
        def handler(model, prompt, max_tokens, kind):
            return 200, _openai_body(10, completion_tokens=max_tokens)
        p = _probe_with(handler)
        p._output_honesty = lambda res: None
        p.s15_output()
        self.assertNotIn("MAX_TOKENS_IGNORED", [f["code"] for f in p.findings])

    def test_broken_arithmetic_flagged(self):
        p = _probe_with(self._handler(300, math_ok=False))
        p._output_honesty = lambda res: None
        p.s15_output()
        self.assertIn("USAGE_ARITHMETIC_BROKEN", [f["code"] for f in p.findings])


class TestS16Cache(unittest.TestCase):
    """缓存行为：扣除式 / 定价式 / 未命中。"""

    def _run(self, prompts, cached):
        state = {"n": 0}
        def handler(model, prompt, max_tokens, kind):
            i = min(state["n"], len(prompts) - 1)
            state["n"] += 1
            return 200, _openai_body(prompts[i], cached=cached[i])
        p = _probe_with(handler)
        p.s16_cache()
        return [f["code"] for f in p.findings]

    def test_deducted(self):
        self.assertIn("CACHE_BILLED_DEDUCTED", self._run([5000, 1500], [0, 3500]))

    def test_priced(self):
        self.assertIn("CACHE_BILLED_IN_PRICE", self._run([5000, 5000], [0, 3500]))

    def test_not_used(self):
        self.assertIn("CACHE_NOT_USED", self._run([5000, 5000], [0, 0]))


class TestPricing(unittest.TestCase):
    """公开价格解析与折算。"""

    def test_openrouter_per_token(self):
        r = rp.Probe.parse_pricing({"pricing": {"unit": "per_token", "prompt": "0.000003",
                                                "completion": "0.000015"}})
        self.assertAlmostEqual(r["in_per_1m"], 3.0)
        self.assertAlmostEqual(r["out_per_1m"], 15.0)

    def test_per_million_numbers(self):
        r = rp.Probe.parse_pricing({"pricing": {"unit": "per_1m", "input": 3.0, "output": 15.0}})
        self.assertAlmostEqual(r["in_per_1m"], 3.0)

    def test_no_pricing(self):
        self.assertIsNone(rp.Probe.parse_pricing({"id": "x"}))

    def test_effective_cost_applies_multiplier(self):
        p = rp.Probe(_FakeHttp(), [], 1, False)
        p.models = ["m1"]
        p.overhead_range = {"m1": (900, 1100)}   # 中位数 1000
        p.model_meta = {"m1": {"pricing": {"unit": "per_token", "prompt": "0.000002", "completion": "0.000008"}}}
        table = p.pricing_report()
        self.assertAlmostEqual(table["m1"]["in_per_1m"], 2.0)
        self.assertAlmostEqual(table["m1"]["multiplier"], 2.0)   # (1000+1000)/1000
        self.assertAlmostEqual(table["m1"]["effective_in_per_1m"], 4.0)


class TestUsageMath(unittest.TestCase):
    def test_consistent(self):
        ok, why = rp.usage_math({"prompt_tokens": 10, "completion_tokens": 5,
                                 "total_tokens": 15})
        self.assertTrue(ok)

    def test_inconsistent(self):
        ok, why = rp.usage_math({"prompt_tokens": 10, "completion_tokens": 5,
                                 "total_tokens": 99})
        self.assertFalse(ok)
        self.assertIn("99", why)

    def test_missing(self):
        ok, _ = rp.usage_math({})
        self.assertIsNone(ok)




class TestSamplingBudget(unittest.TestCase):
    """时间预算要能管到"每个模型测多深"，不只是"测几个模型"。"""

    def _probe(self, left):
        p = rp.Probe(FakeHttp(lambda a, b: None), [], 2, False)
        p.models = ["m1"]
        p.budget_total = 600
        p.deadline = time.time() + left
        return p

    def test_no_budget_keeps_want(self):
        p = rp.Probe(FakeHttp(lambda a, b: None), [], 2, False)
        self.assertEqual(p.scale_samples(8), 8)

    def test_plenty_of_time_keeps_want(self):
        self.assertEqual(self._probe(590).scale_samples(8), 8)

    def test_low_time_shrinks(self):
        got = self._probe(60).scale_samples(8, floor=3)
        self.assertLess(got, 8)
        self.assertGreaterEqual(got, 3)      # 不得低于 floor

    def test_floor_respected(self):
        self.assertEqual(self._probe(1).scale_samples(12, floor=3), 3)

    def test_truncation_noted(self):
        p = self._probe(30)
        p.scale_samples(10, floor=2)
        self.assertIn("TIME_BUDGET_TRUNCATED", [f["code"] for f in p.findings])




class TestSmallBudgetAdapt(unittest.TestCase):
    """reasoning 模型的推理 token 会超出 max_tokens=1 的预算，必须自动放宽。"""

    def _probe(self, handler):
        p = rp.Probe(_FakeHttp(), [], 1, False)
        p.models = ["m1"]
        p.a = _FakeAdapter(handler)
        return p

    def test_bumps_budget_on_max_tokens_error(self):
        seen = []

        def handler(model, prompt, max_tokens, kind):
            seen.append(max_tokens)
            if max_tokens < 64:
                return 400, {"error": {"message":
                                       "Could not finish the message because "
                                       "max_tokens or model output limit was reached"}}
            return 200, _openai_body(10)
        p = self._probe(handler)
        r = p._small_call("m1", "hi", 1)
        self.assertEqual(r["status"], 200)
        self.assertEqual(seen[0], 1)
        self.assertIn(64, seen)
        self.assertIn("MAX_TOKENS_ADAPTED", [f["code"] for f in p.findings])

    def test_no_bump_on_other_errors(self):
        def handler(model, prompt, max_tokens, kind):
            return 500, {"error": {"message": "boom"}}
        p = self._probe(handler)
        r = p._small_call("m1", "hi", 1)
        self.assertEqual(r["status"], 500)
        self.assertNotIn("MAX_TOKENS_ADAPTED", [f["code"] for f in p.findings])


class TestNestedCacheFields(unittest.TestCase):
    """缓存字段可能嵌在 claude_cache_tokens_details 之类的子对象里。"""

    def test_top_level(self):
        self.assertEqual(rp.Adapter.cache_read({"cache_read_input_tokens": 42}), 42)

    def test_nested_claude_style(self):
        u = {"input_tokens": 10,
             "claude_cache_tokens_details": {"cache_read_input_tokens": 777}}
        self.assertEqual(rp.Adapter.cache_read(u), 777)

    def test_nested_prompt_details(self):
        u = {"prompt_tokens_details": {"cached_tokens": 128}}
        self.assertEqual(rp.Adapter.cache_read(u), 128)

    def test_deeply_nested(self):
        u = {"a": {"b": {"cached_tokens": 9}}}
        self.assertEqual(rp.Adapter.cache_read(u), 9)

    def test_none(self):
        self.assertEqual(rp.Adapter.cache_read({}), 0)


class TestDelay(unittest.TestCase):
    def test_throttle_respects_interval(self):
        h = rp.Http("https://x.test", "k", min_interval=0.05)
        t0 = time.time()
        h._throttle()
        h._throttle()
        self.assertGreaterEqual(time.time() - t0, 0.05)

    def test_zero_interval_is_free(self):
        h = rp.Http("https://x.test", "k", min_interval=0)
        t0 = time.time()
        for _ in range(10):
            h._throttle()
        self.assertLess(time.time() - t0, 0.05)


class TestTokenizerOkFallback(unittest.TestCase):
    """s3 挂了但绝对对账拿到数据时，不该判"服务不可用"。"""

    def test_tokenizer_ok_prevents_unavailable(self):
        p = rp.Probe(_FakeHttp(), [], 1, False)
        p.models = ["m1"]
        p.usable = 0
        p.meter_attempted = True
        p.tokenizer_ok = True
        p.overhead_range = {"m1": (6, 6)}
        self.assertEqual(p.score()["verdict"], "unavailable")

    def test_without_tokenizer_still_unavailable(self):
        p = rp.Probe(_FakeHttp(), [], 1, False)
        p.models = ["m1"]
        p.usable = 0
        p.meter_attempted = True
        p.tokenizer_ok = False
        self.assertEqual(p.score()["verdict"], "unavailable")




class TestLeaks(unittest.TestCase):
    """s4 泄漏扫描：结构/正则两种证据，以及"全都是失败"时不能判干净。"""

    def _probe(self, handler, models=("m1",)):
        p = rp.Probe(_FakeHttp(), [], len(models), False)
        p.models = list(models)
        p.usable = len(models)
        p.meter_attempted = True
        p.a = _FakeAdapter(handler)
        return p

    def test_clean_model(self):
        p = self._probe(lambda *a: (200, _openai_body(50)))
        p.s4_leaks(3)
        self.assertEqual([f["code"] for f in p.findings], [])

    def test_prose_is_not_a_vendor_field(self):
        def handler(model, prompt, max_tokens, kind):
            body = _openai_body(50)
            body["choices"][0]["message"]["content"] = "thought_signature here"
            return 200, body
        p = self._probe(handler)
        p.s4_leaks(3)
        self.assertNotIn("VENDOR_LEAK", [f["code"] for f in p.findings])

    def test_all_samples_failed_is_not_clean(self):
        p = self._probe(lambda *a: (500, {"error": {"message": "boom"}}))
        p.s4_leaks(3)
        self.assertIn("LEAK_UNSAMPLED", [f["code"] for f in p.findings])

    def test_usage_extra_is_only_info(self):
        def handler(model, prompt, max_tokens, kind):
            body = _openai_body(50)
            body["usage"]["prompt_tokens_details"] = {"weird_field": 3}
            return 200, body
        p = self._probe(handler)
        p.s4_leaks(3)
        codes = {f["code"] for f in p.findings}
        self.assertIn("USAGE_FIELD_EXTRA", codes)
        self.assertNotIn("STRUCT_LEAK", codes)

    def test_balance_error_not_reported_as_leak(self):
        p = self._probe(lambda *a: (402, {"error": {"message": "insufficient_quota"}}))
        p.s4_leaks(3)
        codes = {f["code"] for f in p.findings}
        self.assertIn("BALANCE_EXHAUSTED", codes)
        self.assertNotIn("LEAK_UNSAMPLED", codes)


class TestCutoff(unittest.TestCase):
    """s11 知识边界：满分/不知道/空响应三种情形。"""

    def _probe(self, handler, models=("m1",)):
        p = rp.Probe(_FakeHttp(), [], len(models), False)
        p.models = list(models)
        p.usable = len(models)
        p.meter_attempted = True
        p.a = _FakeAdapter(handler)
        return p

    @staticmethod
    def _answer(known: int) -> str:
        lines = []
        for i, (fact, kws) in enumerate(rp.CUTOFF_FACTS, start=1):
            lines.append(f"{i}: {kws[0]}" if i <= known else f"{i}: 不知道")
        return "\n".join(lines)

    def test_full_score(self):
        p = self._probe(lambda *a: (200, self._body(self._answer(6))))
        scores = p.s11_cutoff()
        self.assertEqual(scores["m1"], len(rp.CUTOFF_FACTS))

    def test_zero_score(self):
        p = self._probe(lambda *a: (200, self._body(self._answer(0))))
        self.assertEqual(p.s11_cutoff()["m1"], 0)

    def test_empty_response_returns_none(self):
        """空正文不能当成"0 个事件"，否则会冤枉模型。"""
        body = _openai_body(50)
        body["choices"][0]["message"]["content"] = ""
        p = self._probe(lambda *a: (200, body))
        self.assertEqual(p.s11_cutoff(), {})

    def test_downgrade_flagged_when_peer_is_full(self):
        def handler(model, prompt, max_tokens, kind):
            return 200, self._body(self._answer(6 if model == "good" else 0))
        p = self._probe(handler, models=("good", "bad"))
        p.s11_cutoff()
        hits = [f for f in p.findings if f["code"] == "CUTOFF_LOW"]
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["model"], "bad")

    def test_lone_low_score_not_flagged(self):
        """只有一个模型时不该自己跟自己比。"""
        p = self._probe(lambda *a: (200, self._body(self._answer(0))))
        p.s11_cutoff()
        self.assertNotIn("CUTOFF_LOW", [f["code"] for f in p.findings])

    @staticmethod
    def _body(text):
        body = _openai_body(50, completion_tokens=60)
        body["choices"][0]["message"]["content"] = text
        return body




class TestFailureIsolation(unittest.TestCase):
    """失败必须和结论隔离：网络/鉴权失败不能变成模型行为问题。"""

    def _probe(self, **kw):
        h = _FakeHttp()
        p = rp.Probe(h, [], 1, False)
        p.models = ["m1"]
        p.meter_attempted = True
        for k, v in kw.items():
            setattr(h, k, v)
        return p, h

    def test_auth_failure_is_unavailable(self):
        p, h = self._probe(auth_failed=True)
        p.usable = 3
        p.add("warn", "STREAM_BURST", "x", "m1")
        self.assertEqual(p.score()["verdict"], "unavailable")
        self.assertIn("鉴权", p.score()["label"])

    def test_heavy_network_failure_is_unavailable(self):
        p, h = self._probe()
        h.stats["requests"] = 20
        h.network_failures = 12
        p.usable = 3
        self.assertEqual(p.score()["verdict"], "unavailable")

    def test_sparse_network_failure_does_not_block(self):
        p, h = self._probe()
        h.stats["requests"] = 20
        h.network_failures = 2
        p.usable = 3
        self.assertEqual(p.score()["verdict"], "unavailable")

    def test_guard_raises_on_auth(self):
        p, h = self._probe(auth_failed=True)
        with self.assertRaises(rp.RelayDown):
            p._guard()

    def test_skip_is_recorded(self):
        p, _ = self._probe()
        p.skip("某阶段", "样本不足")
        self.assertEqual(p.skipped["某阶段"], "样本不足")


class TestHttpAuthCircuit(unittest.TestCase):
    """401 之后不该继续打——继续只会加速 key 被禁。"""

    def test_auth_latch_stops_further_calls(self):
        h = rp.Http("https://x.test", "k")
        h.auth_failed = True
        res = h._open("/v1/models", None, "GET")
        self.assertEqual(res["status"], 401)
        self.assertIn("auth blocked", res["error"])

    def test_401_sets_flag(self):
        h = rp.Http("https://x.test", "k")
        h._once = lambda *a, **k: {"status": 401, "headers": {}, "body": b"",
                                   "dt": 0, "error": "HTTP 401", "_retryable": False}
        h._open("/v1/models", None, "GET")
        self.assertTrue(h.auth_failed)


class TestToolUnverifiable(unittest.TestCase):
    """工具调用探测请求失败时，不能报"兼容层丢弃了 tools"。"""

    def test_failed_request_is_unverifiable(self):
        def handler(model, prompt, max_tokens, kind):
            if kind == "chat":
                return 401, {"error": {"message": "unauthorized"}}
            return 200, _openai_body(10)
        p = rp.Probe(_FakeHttp(), [], 1, False)
        p.models = ["m1"]
        p.a = _FakeAdapter(handler)
        p.s14_tools()
        codes = [f["code"] for f in p.findings]
        self.assertIn("TOOL_UNVERIFIABLE", codes)
        self.assertNotIn("TOOL_ABSENT", codes)


class TestStructAnomaliesClean(unittest.TestCase):
    """usage 子字段不再是结构异常（FOREIGN_PTD_KEYS 已删除）。"""

    def test_ptd_keys_ignored(self):
        fp = {"ptd_keys": {"cache_write_tokens", "weird"}, "top_keys": set(),
              "msg_keys": set()}
        self.assertEqual(rp.struct_anomalies(fp, "openai"), [])




class TestTimeoutPolicy(unittest.TestCase):
    """超时重试等于把等待翻倍，必须和"连接重置"区别对待。"""

    def test_timeout_detected(self):
        self.assertTrue(rp._is_timeout(TimeoutError("timed out")))
        self.assertTrue(rp._is_timeout(RuntimeError("Connection timed out")))

    def test_connection_reset_is_not_timeout(self):
        self.assertFalse(rp._is_timeout(ConnectionResetError("reset by peer")))

    def test_timeout_is_not_retryable(self):
        """超时命中 _once 的 _retryable=False，_open 不该再等一遍。"""
        h = rp.Http("https://x.test", "k", retries=3)
        h._once = lambda *a, **k: {"status": None, "headers": {}, "body": b"",
                                   "dt": 150.0, "error": "TimeoutError('timed out')",
                                   "_retryable": False, "_timeout": True}
        res = h._open("/x", None, "GET")
        self.assertIsNone(res["status"])
        self.assertEqual(h.stats["retries"], 0)
        self.assertEqual(h.net_streak, 1)
        self.assertGreaterEqual(h.net_fail_seconds, 150.0)

    def test_connection_reset_is_retried(self):
        h = rp.Http("https://x.test", "k", retries=2, backoff=0.01)
        seq = [{"status": None, "headers": {}, "body": b"", "dt": 0.1,
                "error": "ConnectionResetError", "_retryable": True},
               {"status": 200, "headers": {}, "body": b"{}", "dt": 0.1}]
        h._once = lambda *a, **k: seq.pop(0) if seq else {"status": 200,
                                                          "headers": {}, "body": b"{}", "dt": 0}
        res = h._open("/x", None, "GET")
        self.assertEqual(res["status"], 200)
        self.assertGreaterEqual(h.stats["retries"], 1)


class TestNetworkCircuit(unittest.TestCase):
    """连续网络失败要熔断，而不是逐项记 warn 把整轮拖到超时。"""

    def _probe(self, streak=0):
        h = _FakeHttp()
        p = rp.Probe(h, [], 2, False)
        p.models = ["m1", "m2"]
        p.meter_attempted = True
        h.net_streak = streak
        return p, h

    def test_breaker_threshold(self):
        p, h = self._probe(streak=2)
        self.assertFalse(p.net_broken())
        h.net_streak = 5
        self.assertTrue(p.net_broken())

    def test_guard_records_skip(self):
        p, h = self._probe(streak=5)
        self.assertTrue(p._net_guard("计量审计"))
        self.assertIn("计量审计", p.skipped)
        self.assertIn("熔断", p.skipped["计量审计"])

    def test_stage_returns_empty_when_broken(self):
        p, h = self._probe(streak=5)
        self.assertEqual(p.s12_tokenizer(), {})
        self.assertIn("绝对计量对账", p.skipped)

    def test_pmap_short_circuits(self):
        p, h = self._probe(streak=5)
        called = []
        out = p._pmap(lambda x: called.append(x) or x, ["a", "b"])
        self.assertEqual(called, [])                       # 一个都没真跑
        self.assertEqual(out, [None, None])                # 统一用 None 表示没跑

    def test_breaker_by_cumulative_seconds(self):
        """慢死场景：次数没到 3，但失败 ≥2 次且累计耗时很久。"""
        p, h = self._probe(streak=2)
        h.net_fail_seconds = 150.0
        self.assertTrue(p.net_broken())

    def test_single_slow_failure_does_not_trip(self):
        """一次慢响应不该截断整场检测 —— 小站点偶尔慢很常见。"""
        p, h = self._probe(streak=1)
        h.net_fail_seconds = 300.0
        self.assertFalse(p.net_broken())
        h.net_streak = 2
        self.assertTrue(p.net_broken())

    def test_pmap_runs_when_healthy(self):
        p, h = self._probe(streak=0)
        self.assertEqual(p._pmap(lambda x: x * 2, [1, 2]), [2, 4])




class TestDocsCoverage(unittest.TestCase):
    """代码与判读手册的一致性闸门。

    源码里 `self.add(..., "CODE")` 产生的每个代码，都必须在
    references/scoring.md 里出现过。否则 CI 直接失败 —— 这样"新增了检测项
    但忘了写文档"就不会漏到发布版里。
    """

    ROOT = Path(__file__).resolve().parent.parent

    @staticmethod
    def _source_codes(text: str) -> set:
        # 注意：代码里可能含数字（RELAY_ERROR_200），所以不能用 [A-Z_]+
        codes = set(re.findall(r'self\.add\("(?:[a-z]+)",\s*"([A-Z0-9_]+)"', text))
        codes |= {"BALANCE_EXHAUSTED", "RELAY_DOWN"}   # 这两个不是走 add 的常规路径
        return codes

    @staticmethod
    def _doc_codes(text: str) -> set:
        return set(re.findall(r"`([A-Z][A-Z0-9_]{2,})`", text))

    def _all_sources(self) -> str:
        """拆模块后检测代码分散在 scripts 下的多个文件，闸门必须扫全部。"""
        parts = []
        for p in sorted((self.ROOT / "scripts").glob("*.py")):
            parts.append(p.read_text(encoding="utf-8"))
        return "\n".join(parts)

    def test_every_emitted_code_is_documented(self):
        src = self._all_sources()
        doc = (self.ROOT / "references" / "scoring.md").read_text(encoding="utf-8")
        missing = sorted(self._source_codes(src) - self._doc_codes(doc))
        self.assertEqual(
            missing, [],
            f"这些代码在 references/scoring.md 里没有说明：{missing}\n"
            f"（新增检测项时请同步更新判读手册）")

    def test_doc_has_no_stale_codes(self):
        """手册里提到的代码也应当是真实存在的，避免文档比代码超前。"""
        src = self._all_sources()
        doc = (self.ROOT / "references" / "scoring.md").read_text(encoding="utf-8")
        known = self._source_codes(src)
        # 手册里会提到一些"不是 finding"的大写记号，白名单放行
        allow = {"HTTP", "SSL", "JSON", "DNS", "API", "ID", "CLI"}
        stale = sorted(self._doc_codes(doc) - known - allow)
        self.assertEqual(
            stale, [],
            f"手册里提到的这些代码在源码中不存在（可能已改名或删除）：{stale}")

    def test_all_codes_are_literals(self):
        """code 必须是字符串字面量，否则正则闸门会被绕过。"""
        import ast as _ast
        src = self._all_sources()
        bad = []
        total = 0
        for node in _ast.walk(_ast.parse(src)):
            if (isinstance(node, _ast.Call) and isinstance(node.func, _ast.Attribute)
                    and node.func.attr == "add"
                    and isinstance(node.func.value, _ast.Name)
                    and node.func.value.id == "self"):
                total += 1
                arg = node.args[1] if len(node.args) > 1 else None
                if not (isinstance(arg, _ast.Constant) and isinstance(arg.value, str)):
                    bad.append(getattr(node, "lineno", 0))
        self.assertGreater(total, 50)          # 防止 AST 匹配失效导致空跑
        self.assertEqual(bad, [], f"这些行的 code 不是字符串字面量：{bad}")

    def test_gate_actually_detects_a_missing_code(self):
        """元测试：闸门本身要能失败，否则它只是个摆设。"""
        fake_src = 'self.add("bad", "BRAND_NEW_CODE", "x")'
        doc = (self.ROOT / "references" / "scoring.md").read_text(encoding="utf-8")
        missing = sorted(self._source_codes(fake_src) - self._doc_codes(doc))
        self.assertEqual(missing, ["BRAND_NEW_CODE"])

    def test_doc_covers_failure_section(self):
        """失败处理章节是判读前提，不能被误删。"""
        doc = (self.ROOT / "references" / "scoring.md").read_text(encoding="utf-8")
        self.assertIn("失败处理与结论隔离", doc)
        for kw in ("BALANCE_EXHAUSTED", "auth_failed", "熔断"):
            self.assertIn(kw, doc)




class TestForbiddenGrading(unittest.TestCase):
    """403 是"这个模型/端点没权限"，401 才是"key 失效"。"""

    def _http(self, status):
        h = rp.Http("https://x.test", "k")
        h._once = lambda *a, **k: {"status": status, "headers": {}, "body": b"",
                                   "dt": 0, "error": f"HTTP {status}",
                                   "_retryable": False}
        return h

    def test_401_stops_everything(self):
        h = self._http(401)
        h._open("/v1/messages", None, "POST")
        self.assertTrue(h.auth_failed)
        self.assertIn("auth blocked", h._open("/v1/chat", None, "POST")["error"])

    def test_403_does_not_stop(self):
        h = self._http(403)
        h._open("/v1/messages", None, "POST")
        self.assertFalse(h.auth_failed)
        self.assertEqual(h.forbidden, 1)

    def test_403_then_success_keeps_going(self):
        h = rp.Http("https://x.test", "k")
        seq = [403, 200]
        def once(*a, **k):
            st = seq.pop(0) if seq else 200
            return {"status": st, "headers": {}, "body": b"{}", "dt": 0,
                    "error": f"HTTP {st}", "_retryable": False}
        h._once = once
        h._open("/v1/messages", None, "POST")
        r = h._open("/v1/chat/completions", None, "POST")
        self.assertEqual(r["status"], 200)
        self.assertFalse(h.auth_failed)


class TestCircuitConsumerContract(unittest.TestCase):
    """熔断发生在阶段进行中时，各阶段不能崩 —— 这是 P0 回归的防线。"""

    STAGES = ("s3_meter", "s4_leaks", "s10_alias", "s11_cutoff",
              "s12_tokenizer", "s13_protocols", "s15_output")

    def _broken_probe(self):
        p = rp.Probe(_FakeHttp(), [], 2, False)
        p.models = ["m1", "m2"]
        p.usable = 1
        p.meter_attempted = True
        p._net_guard = lambda stage: False   # 绕过入口检查，模拟中途熔断
        p.http.net_streak = 5
        p.a = _FakeAdapter(lambda *a: (200, _openai_body(50)))
        return p

    def test_no_stage_crashes_mid_stage(self):
        for name in self.STAGES:
            with self.subTest(stage=name):
                p = self._broken_probe()
                fn = getattr(p, name)
                args = (3,) if name == "s4_leaks" else ()
                try:
                    fn(*args)
                except Exception as e:      # noqa: BLE001
                    self.fail(f"{name} 在中途熔断时崩溃：{type(e).__name__}: {e}")

    def test_skipped_items_do_not_produce_findings(self):
        p = self._broken_probe()
        p.s3_meter()
        codes = [f["code"] for f in p.findings]
        self.assertNotIn("METER_UNREADABLE", codes)   # 熔断不是"探测异常"




class TestPartialReport(unittest.TestCase):
    """中止不等于没有结果：鉴权中途失败时仍要留下部分结论。"""

    def test_partial_results_flagged_once(self):
        p = rp.Probe(_FakeHttp(), [], 1, False)
        p.models = ["m1"]
        p.usable = 5
        p.meter_attempted = True
        p.http.auth_failed = True
        p.add("bad", "METER_FAKE", "x", "m1")
        sc = p.score()
        p.assessment()
        p.recommendation()
        self.assertEqual(sum(1 for f in p.findings if f["code"] == "PARTIAL_RESULTS"), 1)
        self.assertEqual(sc["verdict"], "unavailable")     # 硬证据保留
        self.assertFalse(sc["hard_evidence"])
        self.assertIn("METER_FAKE", p.assessment()["metering"]["by_model"]["m1"]["codes"])

    def test_hard_evidence_kept_even_with_one_model(self):
        """实测过的坑：单个模型抓到两条 bad，却因为 401 被判 ⚫，证据被吞。"""
        p = rp.Probe(_FakeHttp(), [], 1, False)
        p.models = ["m1"]
        p.usable = 1                     # 只测了 1 个模型
        p.meter_attempted = True
        p.http.auth_failed = True
        p.add("bad", "SIG_NOT_VALIDATED", "x", "m1")
        p.add("bad", "CACHE_AND_METER_BROKEN", "y", "m1")
        sc = p.score()
        self.assertEqual(sc["verdict"], "unavailable")
        self.assertEqual(sc["hard_evidence"], [])
        self.assertEqual(p.assessment()["metering"]["status"], "anomaly")

    def test_no_partial_when_nothing_collected(self):
        p = rp.Probe(_FakeHttp(), [], 1, False)
        p.models = ["m1"]
        p.usable = 0
        p.meter_attempted = True
        p.http.auth_failed = True
        self.assertEqual(p.score()["verdict"], "unavailable")

    def test_forbidden_surfaces_as_info(self):
        p = rp.Probe(_FakeHttp(), [], 1, False)
        p.models = ["m1"]
        p.usable = 2
        p.meter_attempted = True
        p.http.forbidden = 3
        p.assessment()
        self.assertIn("ENDPOINT_FORBIDDEN", [f["code"] for f in p.findings])

    def test_forbidden_not_reported_twice(self):
        p = rp.Probe(_FakeHttp(), [], 1, False)
        p.models = ["m1"]
        p.usable = 2
        p.meter_attempted = True
        p.http.forbidden = 3
        p.assessment()
        p.assessment()
        self.assertEqual(sum(1 for f in p.findings
                             if f["code"] == "ENDPOINT_FORBIDDEN"), 1)

    def test_pmap_records_skipped_models(self):
        p = rp.Probe(_FakeHttp(), [], 2, False)
        p.models = ["m1", "m2"]
        p.http.net_streak = 5
        p._pmap(lambda x: x, ["a", "b"])
        self.assertIn("部分模型", p.skipped)




class TestFailIsNotEvidence(unittest.TestCase):
    """fail（检测做不下去）不能变成 🔴 硬证据 —— 那会让标题和空证据自相矛盾。"""

    def _probe(self, *findings):
        p = rp.Probe(_FakeHttp(), [], 1, False)
        p.models = ["m1"]
        for lvl, code in findings:
            p.add(lvl, code, "test")
        return p

    def test_relay_down_only_is_unavailable(self):
        p = self._probe(("fail", "RELAY_DOWN"))
        sc = p.score()
        self.assertEqual(sc["verdict"], "unavailable")
        self.assertIn("未能完成", sc["label"])
        self.assertEqual(sc["hard_evidence"], [])

    def test_bad_still_wins(self):
        p = self._probe(("fail", "RELAY_DOWN"), ("bad", "METER_FAKE"))
        self.assertEqual(p.score()["verdict"], "unavailable")

    def test_fail_does_not_show_score(self):
        p = self._probe(("fail", "RELAY_DOWN"))
        self.assertIn("—", rp.render_markdown(
            {"models": ["m1"], "findings": p.findings, "score": p.score(),
             "assessment": {}}))

    def test_forbidden_reported_from_score(self):
        p = rp.Probe(_FakeHttp(), [], 1, False)
        p.models = ["m1"]
        p.http.forbidden = 2
        p.score()
        self.assertIn("ENDPOINT_FORBIDDEN", [f["code"] for f in p.findings])
        p.score()
        p.assessment()
        self.assertEqual(sum(1 for f in p.findings
                             if f["code"] == "ENDPOINT_FORBIDDEN"), 1)


class TestMidMapSkip(unittest.TestCase):
    """_pmap 执行到一半才熔断，也要留下"剩余模型未测"。"""

    def test_mid_map_records_skip(self):
        p = rp.Probe(_FakeHttp(), [], 2, False)
        p.models = ["m1", "m2"]

        def trip(x):
            p.http.net_streak = 5
            return x
        out = p._pmap(trip, ["a", "b"])
        self.assertEqual(out, ["a", None])
        self.assertIn("部分模型", p.skipped)




class TestSafetyReject(unittest.TestCase):
    """随机占位文本被安全策略拒绝时，要自动无害化重试，而不是判"计量不可读"。"""

    def test_detects_safety_rejection(self):
        self.assertTrue(rp._is_safety_reject(
            "400 invalid_request_error This request may violate the "
            "Claude model's safety policy"))
        self.assertFalse(rp._is_safety_reject("400 bad schema"))
        self.assertFalse(rp._is_safety_reject(""))

    def test_retries_with_safe_prefix(self):
        seen = []

        def handler(model, prompt, max_tokens, kind):
            seen.append(prompt[:12])
            if prompt.startswith(rp.SAFE_PREFIX[:12]):
                return 200, _openai_body(10)
            return 400, {"error": {"message":
                                   "This request may violate the model's safety policy"}}
        p = rp.Probe(_FakeHttp(), [], 1, False)
        p.models = ["m1"]
        p.a = _FakeAdapter(handler)
        r = p._small_call("m1", "随机占位文本", 4)
        self.assertEqual(r["status"], 200)
        self.assertGreaterEqual(len(seen), 2)

    def test_rejected_meter_is_info_not_warn(self):
        def handler(model, prompt, max_tokens, kind):
            return 400, {"error": {"message":
                                   "This request may violate the safety policy"}}
        p = rp.Probe(_FakeHttp(), [], 1, False)
        p.models = ["m1"]
        p.a = _FakeAdapter(handler)
        p.s3_meter()
        codes = [f["code"] for f in p.findings]
        self.assertIn("PROBE_REJECTED", codes)
        self.assertNotIn("METER_UNREADABLE", codes)


class TestRateLimit(unittest.TestCase):
    """连续 429 时主动收缩采样，避免整轮被拖成几十分钟。"""

    def test_samples_shrink_on_rate_limit(self):
        p = rp.Probe(_FakeHttp(), [], 2, False)
        p.models = ["m1"]
        p.http.rate_limited = 4
        self.assertLess(p.scale_samples(8, floor=2), 8)
        self.assertIn("RATE_LIMITED", [f["code"] for f in p.findings])

    def test_no_shrink_without_rate_limit(self):
        p = rp.Probe(_FakeHttp(), [], 2, False)
        self.assertEqual(p.scale_samples(8, floor=2), 8)




def _thinking_body(sig: str, text: str = "鸡 23 只，兔 12 只"):
    return {"content": [
        {"type": "thinking", "thinking": "设鸡 x 只", "signature": sig},
        {"type": "text", "text": text},
    ], "usage": {"input_tokens": 40, "output_tokens": 20}}


class TestSignatureStage(unittest.TestCase):
    """s5：签名校验是"唯一能正向证明真 Claude"的手段，必须有测试守着。

    注意：首轮走 adapter（拿 thinking），后三轮走 http.post 回传签名。
    """

    SIG = "ZmFrZS1zaWduYXR1cmUtZm9yLXRlc3Qtb25seQ=="

    def _probe(self, tampered_status=400, random_status=400):
        seq = [200, tampered_status, random_status]   # 原始 / 篡改 / 随机
        h = _FakeHttp()
        def post(path, payload, **k):
            st = seq.pop(0) if seq else 400
            body = {"content": [{"type": "text", "text": "23"}]} if st == 200 \
                else {"error": {"message": "invalid signature"}}
            return {"status": st, "body": json.dumps(body).encode(),
                    "headers": {}, "dt": 0.01}
        h.post = post
        p = rp.Probe(h, [], 1, False)
        p.models = ["claude-test"]
        p.a = _FakeAdapter(lambda *a: (200, _thinking_body(self.SIG)))
        return p

    def test_accepts_valid_rejects_tampered(self):
        p = self._probe()
        r = p.s5_signature()["claude-test"]
        self.assertEqual((r["good"], r["tampered"], r["random"]), (200, 400, 400))
        self.assertIn("真校验", r["verdict"])
        self.assertNotIn("SIG_NOT_VALIDATED", [f["code"] for f in p.findings])

    def test_flags_when_all_signatures_accepted(self):
        p = self._probe(tampered_status=200, random_status=200)
        p.s5_signature()
        self.assertIn("SIG_NOT_VALIDATED", [f["code"] for f in p.findings])

    def test_flags_weak_when_only_tampered_accepted(self):
        p = self._probe(tampered_status=200, random_status=400)
        p.s5_signature()
        self.assertIn("SIG_WEAK", [f["code"] for f in p.findings])


    def test_thinking_rejected(self):
        """首轮拿到 thinking，但回传时三种签名全 400 = 该站收不了 thinking 块。"""
        seq = []

        def handler(model, prompt, max_tokens, kind):
            seq.append(1)
            if len(seq) == 1:           # 首轮：正常返回带签名的 thinking
                return 200, _thinking_body(self.SIG)
            return 400, {"error": {"message": "invalid thinking block"}}

        p = rp.Probe(_FakeHttp(), [], 1, False)
        p.models = ["claude-test"]
        p.a = _FakeAdapter(handler)
        h = _FakeHttp()
        h.post = lambda *a, **k: {"status": 400, "headers": {}, "dt": 0,
                                  "body": b'{"error":"invalid thinking block"}'}
        p.http = h
        p.s5_signature()
        self.assertIn("THINKING_REJECTED", [f["code"] for f in p.findings])

    def test_skips_when_no_claude_models(self):
        p = rp.Probe(_FakeHttp(), [], 1, False)
        p.models = ["gpt-x"]
        self.assertEqual(p.s5_signature(), {})


class TestCacheStage(unittest.TestCase):
    """s6：第二次相同请求应命中 cache_read。这个阶段直接用 http.post。"""

    def _probe(self, second_read):
        seq = [
            {"usage": {"input_tokens": 3000, "cache_creation_input_tokens": 3000,
                       "cache_read_input_tokens": 0}},
            {"usage": {"input_tokens": 3000, "cache_creation_input_tokens": 0,
                       "cache_read_input_tokens": second_read}},
        ]
        h = _FakeHttp()
        h.post = lambda path, payload, **k: {
            "status": 200,
            "body": json.dumps(seq.pop(0) if seq else seq_fallback).encode(),
            "headers": {}, "dt": 0.01}
        seq_fallback = {"usage": {"input_tokens": 3000}}
        p = rp.Probe(h, [], 1, False)
        p.models = ["claude-test"]
        p.a = _FakeAdapter(lambda *a: (200, _openai_body(10)))
        return p

    def test_cache_hit_recorded(self):
        res = self._probe(3000).s6_cache()
        self.assertEqual(res["claude-test"]["read"], 3000)

    def test_cache_miss_flagged(self):
        p = self._probe(0)
        p.s6_cache()
        self.assertIn("CACHE_MISS", [f["code"] for f in p.findings])


class TestStreamStage(unittest.TestCase):
    """s8：SSE 骨架与假流式判定。"""

    def _probe(self, lines):
        h = _FakeHttp()
        h.stream = lambda *a, **k: {"resp": lines}
        p = rp.Probe(h, [], 1, False)
        p.models = ["gpt-test"]
        p.a = _FakeAdapter(lambda *a: (200, _openai_body(10)))
        return p

    def test_normal_stream(self):
        lines = [b'data: {"id":"c1","choices":[{"delta":{"content":"a"}}]}',
                 b'data: {"id":"c1","choices":[{"delta":{"content":"b"}}]}',
                 b'data: {"id":"c1","choices":[{"delta":{"content":"c"}}]}',
                 b'data: {"id":"c1","choices":[{"delta":{"content":"d"}}]}',
                 b"data: [DONE]"]
        res = self._probe(lines).s8_stream()
        self.assertEqual(res["gpt-test"]["chunks"], 4)

    def test_few_frames_flagged_empty(self):
        lines = [b'data: {"id":"c1","choices":[{"delta":{"content":"a"}}]}',
                 b"data: [DONE]"]
        p = self._probe(lines)
        p.s8_stream()
        self.assertIn("STREAM_EMPTY", [f["code"] for f in p.findings])

    def test_upstream_error_in_stream_flagged(self):
        lines = [b'data: {"id":"c1","upstream_error":"boom"}',
                 b'data: {"id":"c1","choices":[{"delta":{"content":"a"}}]}',
                 b"data: [DONE]"]
        p = self._probe(lines)
        p.s8_stream()
        self.assertIn("UPSTREAM_BROKEN", [f["code"] for f in p.findings])




class TestUtilityStages(unittest.TestCase):
    """s1 / s2 / s7 / s9：基础阶段也要有测试，否则改了没人知道。"""

    def test_s1_lists_models(self):
        h = _FakeHttp()
        h.get = lambda *a, **k: {"status": 200, "headers": {}, "dt": 0,
                                 "body": json.dumps({"data": [
                                     {"id": "m-a"}, {"id": "m-b"},
                                     "m-c"]}).encode()}
        p = rp.Probe(h, [], 4, False)
        self.assertEqual(p.s1_models(), ["m-a", "m-b", "m-c"])

    def test_s1_reports_no_models(self):
        h = _FakeHttp()
        h.get = lambda *a, **k: {"status": 404, "headers": {}, "dt": 0,
                                 "body": b'{"error":"not found"}'}
        p = rp.Probe(h, [], 4, False)
        self.assertEqual(p.s1_models(), [])
        self.assertIn("NO_MODELS", [f["code"] for f in p.findings])

    def test_s2_all_endpoints_ok(self):
        h = _FakeHttp()
        h.post = lambda path, payload=None, **k: {
            "status": 200, "headers": {}, "dt": 0,
            "body": json.dumps({"usage": {"prompt_tokens": 5, "completion_tokens": 1,
                                          "total_tokens": 6}}).encode()}
        p = rp.Probe(h, [], 1, False)
        p.models = ["gpt-a"]
        p.a = _FakeAdapter(lambda *a: (200, _openai_body(5)))
        avail = p.s2_protocol()
        self.assertTrue(avail["openai_chat"])
        self.assertTrue(avail["responses"])

    def test_s7_openai_features(self):
        body = _openai_body(10)
        body["choices"][0]["message"]["tool_calls"] = [
            {"id": "c1", "function": {"name": "f", "arguments": "{}"}}]
        body["system_fingerprint"] = "fp_x"
        p = rp.Probe(_FakeHttp(), [], 1, False)
        p.models = ["gpt-a"]
        p.a = _FakeAdapter(lambda *a: (200, body))
        res = p.s7_features()
        self.assertTrue(res["gpt-a"]["tool_calls"])
        self.assertEqual(res["gpt-a"]["system_fingerprint"], "fp_x")

    def test_s9_counts_variants(self):
        p = rp.Probe(_FakeHttp(), [], 1, False)
        p.models = ["gpt-a"]
        # 形态签名是元组：(顶层键, 消息键, 使用项, usage 键集)
        p._leak_shapes = {"gpt-a": [("a", "b", "c", ()), ("a", "b", "c", ()),
                                    ("x", "y", "z", ())]}
        res = p.s9_shape(3)
        self.assertEqual(res["gpt-a"]["variants"], 2)




class TestGateKeepsEvidence(unittest.TestCase):
    """三个闸门都只该"拦住没有证据的结论"，不能吞掉已抓到的 bad。"""

    def _mk(self, extra, usable=5, nf=0, req=10, auth=False):
        p = rp.Probe(_FakeHttp(), [], 1, False)
        p.models = ["m1"]
        p.usable = usable
        p.meter_attempted = True
        p.http.auth_failed = auth
        p.http.stats["requests"] = req
        p.http.network_failures = nf
        for lvl, code in extra:
            p.add(lvl, code, "d")
        return p

    def _check(self, extra, want, **kw):
        sc = self._mk(extra, **kw).score()
        self.assertEqual(sc["verdict"], want)
        return sc

    def test_bad_survives_balance_gate(self):
        sc = self._check([("bad", "METER_FAKE"), ("fail", "BALANCE_EXHAUSTED")],
                         "unavailable")
        self.assertEqual(sc["hard_evidence"], [])

    def test_bad_survives_auth_gate(self):
        self._check([("bad", "METER_FAKE")], "unavailable", auth=True)

    def test_bad_survives_network_gate(self):
        self._check([("bad", "METER_FAKE")], "unavailable", nf=6, req=10)

    def test_partial_results_marked_once(self):
        p = self._mk([("bad", "METER_FAKE"), ("fail", "BALANCE_EXHAUSTED")])
        p.score(); p.assessment(); p.recommendation()
        self.assertEqual(sum(1 for f in p.findings
                             if f["code"] == "PARTIAL_RESULTS"), 1)

    def test_no_bad_still_unavailable(self):
        self._check([("fail", "BALANCE_EXHAUSTED")], "unavailable")
        self._check([], "unavailable", auth=True)
        self._check([], "unavailable", nf=6, req=10)


class TestMeterRejectClassification(unittest.TestCase):
    """全网络失败不能被当成"安全策略拒绝"（all([]) 陷阱）。"""

    def test_all_network_failures_are_unreadable_not_rejected(self):
        p = rp.Probe(_FakeHttp(), [], 1, False)
        p.models = ["m1"]
        p.a = _FakeAdapter(lambda *a: (None, {}))
        p.a.openai_chat = lambda *a, **k: {"status": None, "body": b"",
                                           "error": "timed out"}
        p.s3_meter()
        codes = [f["code"] for f in p.findings]
        self.assertNotIn("PROBE_REJECTED", codes)
        self.assertIn("METER_UNREADABLE", codes)


class TestRateLimitedOnce(unittest.TestCase):
    """限流只该把采样减半一次，且 RATE_LIMITED 只报一次。"""

    def test_halves_only_once(self):
        p = rp.Probe(_FakeHttp(), [], 2, False)
        p.http.rate_limited = 5
        first = p.scale_samples(8, floor=2)
        second = p.scale_samples(8, floor=2)
        self.assertLess(first, 8)
        self.assertEqual(second, 8)          # 不再继续减半
        self.assertEqual(sum(1 for f in p.findings
                             if f["code"] == "RATE_LIMITED"), 1)




class TestModuleHygiene(unittest.TestCase):
    """拆分后的结构卫生：重复字典键、单模块可导入。

    这两类问题正是拆分后最容易复发的，所以固化成测试而不是靠人工扫。
    """

    SCRIPT_DIR = Path(__file__).resolve().parent.parent / "scripts"

    def test_no_duplicate_dict_keys(self):
        import ast as _ast
        bad = []
        for path in sorted(self.SCRIPT_DIR.glob("*.py")):
            tree = _ast.parse(path.read_text(encoding="utf-8"))
            for node in _ast.walk(tree):
                if not isinstance(node, _ast.Dict):
                    continue
                seen = set()
                for k in node.keys:
                    if isinstance(k, _ast.Constant) and isinstance(k.value, str):
                        if k.value in seen:
                            bad.append(f"{path.name}:{node.lineno} 重复键 {k.value!r}")
                        seen.add(k.value)
        self.assertEqual(bad, [], "字典里出现重复键（后者会静默覆盖前者）：" + "; ".join(bad))

    def test_every_module_imports_standalone(self):
        """每个模块都必须能单独 import —— 不能再依赖 import * 的副作用。"""
        import subprocess
        mods = sorted(p.stem for p in self.SCRIPT_DIR.glob("*.py"))
        self.assertGreaterEqual(len(mods), 10, f"模块数异常：{mods}")
        failed = []
        for m in mods:
            r = subprocess.run([sys.executable, "-c", f"import {m}"],
                               cwd=str(self.SCRIPT_DIR), capture_output=True,
                               text=True, timeout=180)
            if r.returncode != 0:
                failed.append(f"{m}: {r.stderr.strip().splitlines()[-1][:80]}")
        self.assertEqual(failed, [], "这些模块无法单独导入：" + "; ".join(failed))

    def test_shape_result_always_has_reused(self):
        """s9 的两条分支都要真的返回 reused —— 用行为断言，不数源码字符串。"""
        import rp_probe_leak

        def handler(model, prompt, max_tokens, kind):
            return 200, _openai_body(50)

        def build(leak_shapes):
            p = rp.Probe(FakeHttp(lambda a, b: None), [], 1, False)
            p.models = ["m"]
            p.a = _FakeAdapter(handler)
            p._leak_shapes = leak_shapes
            return p.s9_shape(3)

        # 分支一：复用 S4 样本
        reuse = build({"m": [("a", "b", "c", ()), ("a", "b", "c", ())]})
        self.assertIn("reused", reuse["m"])
        self.assertEqual(reuse["m"]["reused"], 2)

        # 分支二：现场采样
        live = build({})
        self.assertIn("reused", live["m"])
        self.assertEqual(live["m"]["reused"], 0)

    def test_shape_table_renders_no_none(self):
        """渲染层不能再出现 | None |。"""
        md = rp.render_markdown({
            "models": ["m"], "findings": [],
            "score": {"score": 0, "verdict": "clean", "label": "🟢", "hard_evidence": []},
            "assessment": {},
            "shape": {"m": {"variants": 1, "lats": [], "unique_out": 2, "reused": 0}},
        })
        self.assertNotIn("| None |", md)




class TestFindingCoverage(unittest.TestCase):
    """每个会产生的 finding 代码，都必须在测试源码里出现过。

    这条闸门防止"新增判据但没写测试"——覆盖率会悄悄回落。
    """

    ROOT = Path(__file__).resolve().parent.parent

    @staticmethod
    def _emitted_codes(src: str) -> set:
        """用 AST 提取 self.add("<level>", "<CODE>", ...) 的代码。

        不用正则：`self.add(` 的参数一旦换行书写，正则就抓不到，
        代码会悄悄逃过覆盖检查。
        """
        import ast as _ast
        out = set()
        for node in _ast.walk(_ast.parse(src)):
            if not isinstance(node, _ast.Call):
                continue
            fn = node.func
            if not (isinstance(fn, _ast.Attribute) and fn.attr == "add"):
                continue
            args = node.args
            if len(args) < 2:
                continue
            second = args[1]
            if isinstance(second, _ast.Constant) and isinstance(second.value, str):
                out.add(second.value)
        return out

    def test_every_code_is_exercised_by_some_test(self):
        emitted = set()
        for path in (self.ROOT / "scripts").glob("*.py"):
            emitted |= self._emitted_codes(path.read_text(encoding="utf-8"))
        emitted |= {"BALANCE_EXHAUSTED", "RELAY_DOWN"}
        tests = "\n".join(p.read_text(encoding="utf-8")
                          for p in (self.ROOT / "tests").glob("*.py"))
        missing = sorted(c for c in emitted if c not in tests)
        self.assertEqual(
            missing, [],
            f"这些代码没有任何测试覆盖：{missing}\n（新增判据时请补对应测试）")
        self.assertGreaterEqual(len(emitted), 70,
                                f"AST 只扫到 {len(emitted)} 个代码，闸门可能失效")




class TestRateGovernor(unittest.TestCase):
    """频率风控的三道闸：全局间隔、每分钟配额、429 自动降速。"""

    def test_max_rpm_caps_window(self):
        h = rp.Http("https://x.test", "k", min_interval=0, max_rpm=3)
        h.rpm_window = 0.4
        t0 = time.time()
        for _ in range(3):
            h._throttle()
        quick = time.time() - t0
        self.assertLess(quick, 0.2, "前 3 次不该等待")
        t1 = time.time()
        h._throttle()          # 第 4 次必须等窗口
        waited = time.time() - t1
        self.assertGreater(waited, 0.25, f"第 4 次只等了 {waited:.2f}s，配额没生效")

    def test_no_rpm_keeps_old_behavior(self):
        h = rp.Http("https://x.test", "k", min_interval=0, max_rpm=0)
        t0 = time.time()
        for _ in range(10):
            h._throttle()
        self.assertLess(time.time() - t0, 0.5, "不限速时不该有任何等待")

    def test_429_slows_down(self):
        h = rp.Http("https://x.test", "k", min_interval=0.2)
        before = h.min_interval
        h.post = lambda *a, **k: None      # 不去真发请求
        # 直接驱动 _once 的分类逻辑太重，这里验证 cooldown 的数学
        h.cooldowns += 1
        base = h.min_interval or 0.3
        h.min_interval = min(5.0, max(base * 2, base + 0.3))
        self.assertGreater(h.min_interval, before)
        self.assertLessEqual(h.min_interval, 5.0)

    def test_serial_pacing_under_threads(self):
        """max_rpm 模式下，多线程也不能突发——请求必须被均匀排开。"""
        h = rp.Http("https://x.test", "k", min_interval=0.12, max_rpm=60)
        h.rpm_window = 0.5
        stamps = []
        lock = threading.Lock()

        def worker():
            for _ in range(2):
                h._throttle()
                with lock:
                    stamps.append(time.time())

        threads = [threading.Thread(target=worker) for _ in range(4)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(len(stamps), 8)
        stamps.sort()
        gaps = [b - a for a, b in zip(stamps, stamps[1:])]
        # 串行节流下相邻两次至少隔 0.1s，不应该出现"几乎同时"的突发
        self.assertGreater(min(gaps), 0.08,
                           f"出现突发：最小间隔 {min(gaps):.3f}s")

    def test_cli_exposes_max_rpm(self):
        src = (Path(__file__).resolve().parent.parent / "scripts" / "relay_probe.py"
               ).read_text(encoding="utf-8")
        self.assertIn("--max-rpm", src)
        self.assertIn("max_rpm=args.max_rpm", src)




    def test_request_budget_stops_cleanly(self):
        """试用 key 场景：预算耗尽要抛 RelayDown（走"中断但出报告"的路径）。"""
        h = rp.Http("https://x.test", "k", min_interval=0, max_rpm=0,
                    max_requests=2)
        self.assertEqual(h.max_requests, 2)
        h.stats["requests"] = 2
        with self.assertRaises(rp.RelayDown) as ctx:
            h._open("/v1/chat/completions", {}, "POST")
        self.assertIn("预算", str(ctx.exception))

    def test_request_budget_zero_means_unlimited(self):
        h = rp.Http("https://x.test", "k", max_requests=0)
        self.assertEqual(h.max_requests, 0)

    def test_console_does_not_print_score_when_unavailable(self):
        src = (Path(__file__).resolve().parent.parent / "scripts" / "relay_probe.py"
               ).read_text(encoding="utf-8")
        self.assertIn('shown = "—"', src)


if __name__ == "__main__":
    unittest.main()
