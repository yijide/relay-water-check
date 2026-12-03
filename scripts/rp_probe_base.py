# -*- coding: utf-8 -*-
"""rp_probe_base —— Probe 的运行骨架：状态、并发、预算、熔断、小请求自适应。"""
from __future__ import annotations

import base64
import concurrent.futures
import json
import random
import re
import time

from rp_core import *                       # noqa: F401,F403
from rp_plan import build_plan
from rp_core import (_TOKEN_ENC, _b64_any, _err_hint, _is_safety_reject,
                     _is_timeout, _to_ascii, SAFE_PREFIX)  # noqa: F401
import os
import threading


class ProbeBase:
    NET_BREAKER = 5

    NET_BREAKER_SECONDS = 120  # 或者：连续失败累计耗时超过这么多秒（慢死的情况）

    SMALL_BUDGETS = (1, 64, 256)

    def __init__(self, http: Http, models: list[str], limit: int, verbose: bool,
                 full: bool = False, cancel=None, jobs: int = 1):
        self.http = http
        self.a = Adapter(http)
        self.models = models[:limit] if limit else models
        self.verbose = verbose
        self.full = full
        self.cancel = cancel or (lambda: False)
        self.jobs = max(1, min(int(jobs or 1), 6))
        self.findings: list[dict] = []      # {level, model, code, detail}
        self.model_report: dict[str, dict] = {}
        self._step_i = 0
        self._step_total = 16 if full else 13
        self.usable = 0            # 真正拿到可用模型数据的数量
        self.meter_attempted = False  # 是否真的跑过计量审计
        self.sample_series = {}
        self.meter_counts = {}
        self.meter_math = {}
        self._leak_shapes = {}        # 泄漏扫描顺手采到的结构样本
        try:
            self.deep_limit = int(os.environ.get("RELAY_DEEP_LIMIT", "0") or 0)
        except ValueError:
            self.deep_limit = 0      # 0=全部模型都做深度检查；>0 只做前 N 个
        self.skipped = {}             # 阶段 -> 未执行原因
        self.low_quota = False
        self.focus = None
        self.official = None          # --official：官方基线厂商列表
        self.official_keys = {}       # 厂商 -> key（只在内存）
        self.peers = {}               # 名称 -> (base, key)，跨站比对用
        self.interrupted = False
        self.plan = build_plan()      # 默认全跑；调用方按模式覆盖
        self.focus_unmet = False      # 聚焦的检查没有可测模型
        self.tokenizer_ok = False     # 绝对对账是否拿到可用数据
        self.evidence_ok = False      # 是否拿到了任何有效证据
        self.deadline = None          # 时间预算截止点（epoch 秒）
        self.budget_total = None
        self.model_meta = {}          # 模型目录里的元数据（含 pricing，若有）
        self.th = load_thresholds(os.environ.get("RELAY_THRESHOLDS"))
        self.overhead = {}            # 每个模型的固定额外开销（token，hi 探针）
        self.overhead_range = {}      # tiktoken 对账得到的开销区间 (lo, hi)
        self.endpoint_profile = {}    # 每模型各端点的上报 token
        self.endpoint_advice = {}     # 每模型的最优端点建议
        self._lock = threading.Lock()


    def allowed(self, label: str) -> bool:
        return label in self.plan.get("allowed", ())

    def _gated(self, label: str) -> bool:
        """本阶段是否被计划挡掉；挡掉时写一条 skip，返回 True。"""
        if self.allowed(label):
            return False
        self.skip(label, self.plan.get("note") or "本次计划未包含该项")
        return True

    def skip(self, stage: str, reason: str) -> None:
        """记录"这一项没测"及原因——报告里要写出来，不能留空让人猜。"""
        self.skipped[stage] = reason
        out(f"    ⚠ 未执行：{reason}")

    def net_broken(self) -> bool:
        """次数或累计耗时任一超标就熔断。

        只看次数时，单请求超时 150s × 重试 × 3 次要 20 分钟才触发；
        加上耗时判据后，一次 150s 的慢死就能立刻收手。
        """
        streak = getattr(self.http, "net_streak", 0)
        spent = getattr(self.http, "net_fail_seconds", 0.0)
        if streak >= self.NET_BREAKER:
            return True
        # 慢死：至少失败 2 次且累计耗时够久。单次超时不熔断，
        # 否则一个小站偶尔慢一次就把整场检测截断了。
        return streak >= 2 and spent >= self.NET_BREAKER_SECONDS

    def _net_guard(self, stage: str) -> bool:
        """阶段开始前检查网络熔断。返回 True 表示本阶段应当跳过。"""
        if self.net_broken():
            spent = getattr(self.http, "net_fail_seconds", 0.0)
            why = (f"连续 {getattr(self.http, 'net_streak', 0)} 次网络失败"
                   if getattr(self.http, "net_streak", 0) >= self.NET_BREAKER
                   else f"网络失败累计耗时 {spent:.0f}s")
            self.skip(stage, f"{why}，本阶段熔断")
            return True
        return False

    def _guard(self) -> None:
        """鉴权/风控一旦失败，后面每个请求都在加速 key 被禁。"""
        if getattr(self.http, "auth_failed", False):
            raise RelayDown("API Key 已失效（401），已停止后续请求")

    def step(self, title: str) -> None:
        if self.cancel():
            raise Cancelled()
        self._guard()
        self._step_i += 1
        out(f"\n[{self._step_i}/{self._step_total}] {title}")

    def _pmap(self, fn, items):
        """有界并发执行；jobs=1 时退化为串行。保持输入顺序返回。"""
        items = list(items)
        if self.net_broken():
            self.skipped.setdefault("部分模型", "网络已熔断，剩余模型未测")
            return [None] * len(items)

        _orig = fn          # 必须先抓住原函数，否则 _wrapped 会调用自己

        def _wrapped(x):
            if self.net_broken():
                self.skipped.setdefault("部分模型", "执行中网络熔断，剩余模型未测")
                return None     # 统一用 None 表示"这一项没跑"，各阶段按 None 处理
            return _orig(x)

        fn = _wrapped
        if self.jobs <= 1 or len(items) <= 1:
            return [fn(x) for x in items]
        results = [None] * len(items)
        with concurrent.futures.ThreadPoolExecutor(max_workers=self.jobs) as ex:
            futs = {ex.submit(fn, x): i for i, x in enumerate(items)}
            for fut in concurrent.futures.as_completed(futs):
                i = futs[fut]
                try:
                    results[i] = fut.result()
                except (RelayDown, Cancelled):
                    # 预算用完 / 鉴权失败 / 用户取消：这是"整场停下"的信号，
                    # 不能降级成"这个模型有问题"，否则干净站点会被判成掺水。
                    for f in futs:
                        f.cancel()
                    raise
                except Exception as e:  # 单个模型失败不影响整体
                    results[i] = {"_error": repr(e)}
                if self.cancel():
                    for f in futs:
                        f.cancel()
                    raise Cancelled()
        return results

    def scale_samples(self, want: int, floor: int = 2) -> int:
        """按剩余时间收缩采样次数。

        之前时间预算只管"测几个模型"，管不到"每个模型测多深" —— 泄漏扫描一次
        8 个采样 × N 个模型，占的时间比模型数本身还多。这里让它也跟着收缩。
        """
        want = int(want)
        rl = getattr(self.http, "rate_limited", 0)
        if rl >= 3 and want > floor and not getattr(self, "_rate_halved", False):
            # 只减半一次：否则跨阶段会一路 8→4→2，越测越少
            self._rate_halved = True
            got = max(floor, want // 2)
            if got < want:
                self.skipped.setdefault("采样量", f"连续 {rl} 次限流，采样量 {want}→{got}")
                self.add("info", "RATE_LIMITED",
                         f"连续 {rl} 次 429 限流，采样量从 {want} 收缩到 {got}；"
                         f"该站的限流阈值较低")
            want = got
        left = self.budget_left()
        if left is None or want <= floor:
            return want
        total = getattr(self, "budget_total", None) or 1
        ratio = max(0.0, min(1.0, left / total))
        if ratio >= 0.5:
            return want
        got = max(floor, int(want * ratio * 2))
        if got < want and not getattr(self, "_budget_note2", False):
            self._budget_note2 = True
            self.add("info", "TIME_BUDGET_TRUNCATED",
                     f"时间预算紧张，单模型采样次数从 {want} 收缩到 {got}")
        return got

    def budget_left(self) -> float | None:
        """距离时间预算还剩多少秒；没设预算时返回 None。"""
        dl = getattr(self, "deadline", None)
        return None if not dl else dl - time.time()

    def _small_call(self, model: str, text: str, budget: int = 1,
                    timeout: int | None = None, kind: str | None = None,
                    _wrapped: bool = False):
        """发一个极短请求；遇到"max_tokens 太小"就自动升预算重试。

        kind 用来强制走某个端点（跨协议对照需要显式指定 messages）；
        不传则按模型家族自动选。
        """
        use_anthropic = (kind == "messages") or (
            kind is None and self.family(model) == "anthropic")
        kw = {"timeout": timeout} if timeout else {}
        last = None
        tried = [budget] + [b for b in self.SMALL_BUDGETS if b > budget]
        for b in tried:
            if self.cancel():
                raise Cancelled()
            if use_anthropic:
                last = self.a.anthropic(model, text, max_tokens=b, **kw)
            else:
                last = self.a.openai_chat(model, text, max_tokens=b, **kw)
            if last["status"] == 200:
                body = as_json(last)
                if isinstance(body, dict) and body.get("error"):
                    # 有些中转站用 HTTP 200 包一个 error（模型没开通、分组无权限…）。
                    # 不把它说出来，上层只会看到"计量不可读（HTTP 200）"。
                    err = body["error"]
                    msg = err.get("message") if isinstance(err, dict) else str(err)
                    key = f"_err200:{model}"
                    if key not in getattr(self, "_seen_err200", set()):
                        self._seen_err200 = getattr(self, "_seen_err200", set())
                        self._seen_err200.add(key)
                        self.add("warn", "RELAY_ERROR_200",
                                 f"HTTP 200 但响应体是错误：{str(msg)[:140]}", model)
                    return last
                if b != budget and not getattr(self, "_budget_bumped", False):
                    self._budget_bumped = True
                    self.add("info", "MAX_TOKENS_ADAPTED",
                             f"该模型的推理 token 超出预算，计量探针自动放宽到 "
                             f"max_tokens={b} 才拿到结果")
                return last
            hint = _err_hint(last)
            if _is_safety_reject(hint) and not _wrapped:
                # 换个说法再问一次，别把"探针被拒"记成"计量不可读"
                res = self._small_call(model, SAFE_PREFIX + text, budget,
                                       timeout=timeout, kind=kind, _wrapped=True)
                res["_sent_chars"] = len(SAFE_PREFIX) + len(text)   # 口径要对得上
                return res
            low = hint.lower()
            if not any(k in low for k in ("max_tokens", "max_completion_tokens",
                                          "output limit", "higher max_tokens")):
                return last
        return last

    def deep_models(self, cap: int = 0) -> list:
        """深度检查覆盖哪些模型。默认全部；deep_limit 可收紧，cap 是硬上限。

        设了 --time-budget 时，随着时间流逝自动收缩覆盖范围，
        宁可少测几个也要把报告出完。
        """
        ms = list(self.models)
        if getattr(self, "deep_limit", 0) and self.deep_limit > 0:
            ms = ms[:self.deep_limit]
        if cap:
            ms = ms[:cap]

        left = self.budget_left()
        if left is not None and ms:
            total = getattr(self, "budget_total", None) or 1
            ratio = max(0.0, min(1.0, left / total))
            # 剩余时间不足一半时开始线性收缩，最少保留 2 个模型
            keep = len(ms) if ratio >= 0.5 else max(2, int(len(ms) * ratio * 2))
            if keep < len(ms):
                if getattr(self, "_budget_noted", False) is not True:
                    self._budget_noted = True
                    self.add("info", "TIME_BUDGET_TRUNCATED",
                             f"时间预算即将用尽，深度检查从 {len(ms)} 个模型收缩到 {keep} 个")
                ms = ms[:keep]
        return ms

    def add(self, level, code, detail, model="-"):
        # 置信度以判据表为唯一来源；表里没有的才回落到旧表/等级默认
        try:
            import rp_codes
            conf = (rp_codes.CODES.get(code) or {}).get("confidence")
        except Exception:                        # noqa: BLE001
            conf = None
        if not conf:
            conf = CONFIDENCE.get(code, "high" if level == "bad" else "medium")
        self.findings.append({"level": level, "model": model,
                              "code": code, "detail": detail,
                              "confidence": conf})

    def note(self, msg):
        if self.verbose:
            out("    · " + msg)

    def family(self, model: str) -> str:
        m = model.lower()
        if "claude" in m or "opus" in m or "sonnet" in m or "haiku" in m:
            return "anthropic"
        return "openai"

