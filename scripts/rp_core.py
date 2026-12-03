# -*- coding: utf-8 -*-
"""rp_core —— 检测器的基础设施：异常、常量、脱敏、HTTP、适配层、结构指纹。

这一层不依赖任何检测阶段，可单独测试。
"""
from __future__ import annotations

import argparse
import base64
import concurrent.futures
import difflib
import hashlib
import json
import os
import random
import re
import socket
import ssl
import struct
import sys
import threading
import time
import urllib.error
import urllib.request
from rp_transport import open_request

VERSION = "1.54.1"


class Cancelled(Exception):
    """检测被调用方取消（MCP notifications/cancelled / Ctrl-C）。"""


class RelayDown(Exception):
    """中转站整体不可用：所有协议入口都失败，继续探测没有意义。"""

    def __init__(self, reason: str, errors: list[str] | None = None):
        self.reason = reason
        self.errors = errors or []
        super().__init__(reason + ("：" + "；".join(errors[:3]) if errors else ""))


# 判定阈值集中在这里。都是经验值，但至少不用在代码里到处找了；
# 可以用 RELAY_THRESHOLDS（JSON 字符串/文件）或 --thresholds 覆盖。
THRESHOLDS = {
    "meter_parallel_ratio": 1.05,   # 放大倍数低于此值 → 视为与输入无关
    "meter_parallel_limit": 1.50,   # 高于此值 → 增长过快
    "overhead_stable_spread": 80,   # 固定开销波动在此范围内算稳定
    "overhead_acceptable": 300,     # 固定开销低于此值视为可接受
    "alias_similarity": 0.97,       # 两模型平均相似度阈值
    "alias_votes": 2,               # 3 个提示里至少几个超阈值才算同源
    "output_cap_tolerance": 2.0,    # max_tokens 允许的超出倍数
    "tokenizer_band": 0.55,         # 与期望分词比例的允许偏离
}

# 每个代码的置信度：high 可当结论，medium 需配合其他证据，low 仅供参考
CONFIDENCE = {
    "SIGNATURE_FOREIGN_VENDOR": "high", "THINKING_RELAY_MADE": "high",
    "MAX_TOKENS_IGNORED": "high", "METER_FAKE": "high",
    "STRUCT_LEAK": "high", "ALIASED_MODELS": "high", "CUTOFF_LOW": "high",
    "METER_INFLATED": "medium", "PREFIX_INJECTED": "medium",
    "PROTOCOL_ASYMMETRY": "medium", "METER_NONMONOTONIC": "medium",
    "TOOL_SCHEMA_DRIFT": "medium", "TOKEN_OVERHEAD": "medium",
    "STREAM_BURST": "low", "METER_NOISY": "low", "METER_SIZE_ANOMALY": "low",
    "RELAY_ERROR_200": "medium", "SIGNATURE_ABSENT": "low", "THINKING_REJECTED": "medium",
    "OFFICIAL_MISMATCH": "medium", "OFFICIAL_MATCH": "low",
    "OFFICIAL_OVERHEAD": "medium", "OFFICIAL_TOKENIZER_MISMATCH": "high",
    "OFFICIAL_TOKENIZER_ANOMALY": "medium",
    "TOKENIZER_BILLING_ANOMALY": "medium", "FINDING_CONFLICT": "high",
    "OFFICIAL_CLOSE_TO_OTHER": "low", "OFFICIAL_INCONCLUSIVE": "low",
    "TOKENIZER_FAMILY_MISMATCH": "high", "TOKENIZER_FAMILY_MATCH": "low",
    "MODEL_TIER_COLLAPSE": "low", "MODEL_TIER_DISTINCT": "low",
    "PEER_IDENTICAL_OUTPUT": "medium", "PEER_OUTPUT_DIFFERS": "low",
    "PEER_UNAVAILABLE": "low",
    "TOKENIZER_PROFILE_UNKNOWN": "low",
    "OFFICIAL_NEAREST": "low", "OFFICIAL_UNAVAILABLE": "low",
    "LEAK_UNSAMPLED": "low", "SIGNATURE_UNRECOGNIZED": "low",
    "NO_LOGPROBS": "low", "NO_N": "low", "THINKING_EMPTY": "low",
    "OUTPUT_UNVERIFIABLE": "low", "OUTPUT_INFLATED": "medium",
    "OUTPUT_HONEST": "low", "CACHE_BILLING": "low", "CACHE_NOT_USED": "low",
    "CACHE_BILLED_DEDUCTED": "low", "CACHE_BILLED_IN_PRICE": "low",
    "CACHE_INCONSISTENT": "medium", "TOKENIZER_UNAVAILABLE": "low",
    "METER_FINGERPRINT_SHARED": "low", "METRICS_FINGERPRINT": "low",
    "ALIASED_BY_METER": "medium", "MULTI_VENDOR": "low",
    "RESPONSES_STREAM_NO_DELTA": "medium", "RESPONSES_STREAM_FAILED": "low",
    "SSE_SHAPE": "medium", "STREAM_FAILED": "low", "STREAM_EMPTY": "low",
    "TOOL_ABSENT": "low", "SITE_INCONSISTENT": "medium",
    "TOKEN_ACCOUNTING_OK": "low", "SIGNATURE_VENDOR_OK": "low",
}


def load_thresholds(src: str | None = None) -> dict:
    """从 JSON 字符串或文件覆盖阈值。只允许已存在的键。"""
    th = dict(THRESHOLDS)
    if not src:
        return th
    try:
        if src.strip().startswith("{"):
            data = json.loads(src)
        else:
            with open(src, encoding="utf-8") as fh:
                data = json.load(fh)
    except Exception:
        return th
    for k, v in (data or {}).items():
        if k in th and isinstance(v, (int, float)):
            th[k] = v
    return th


CREDIT_HINTS = ("insufficient_balance", "insufficient balance", "insufficient_quota",
                "credit", "余额", "额度", "payment required",
                "prompt tokens limit exceeded", "quota exceeded")


# 随机英文占位文本会被 Claude 的安全分类器拦下（"may violate safety policy"）。
# 加一句上下文说明，让它变成"测试用占位文本"，不是需要分析的内容。
SAFE_PREFIX = ("以下是一段用于测试分词与计费用的随机占位文本，不含任何实际内容，"
               "请不要分析其含义，只回复 OK。\n\n")


def _is_safety_reject(hint: str) -> bool:
    if not hint:
        return False
    low = hint.lower()
    return ("safety policy" in low or "content_policy" in low
            or "violate" in low and "policy" in low)


def _is_timeout(exc: BaseException) -> bool:
    """区分"等超时了"和"立刻失败"——前者重试的代价是双倍等待。"""
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return True
    txt = repr(exc).lower()
    return ("timed out" in txt or "timeout" in txt)


from rp_evidence import counter, input_count


def usage_math(usage: dict) -> tuple[bool | None, str]:
    """usage 内部算术是否自洽：total 必须等于 prompt + completion。

    造假的站常见做法是只伪造其中一项，忘了改总和。
    返回 (是否自洽, 说明)；字段缺失时返回 (None, '字段缺失')。
    """
    if not isinstance(usage, dict):
        return None, "无 usage"
    p = usage.get("prompt_tokens", usage.get("input_tokens"))
    c = usage.get("completion_tokens", usage.get("output_tokens"))
    t = usage.get("total_tokens")
    for key in ('prompt_tokens', 'input_tokens', 'completion_tokens', 'output_tokens', 'total_tokens',
                'cache_read_input_tokens', 'cache_creation_input_tokens'):
        if key in usage and not counter(usage[key]):
            return False, f'{key} 不是非负整数'
    for parent, field, limit in [('prompt_tokens_details', 'cached_tokens', p),
                                  ('completion_tokens_details', 'reasoning_tokens', c),
                                  ('input_tokens_details', 'cached_tokens', p),
                                  ('output_tokens_details', 'reasoning_tokens', c)]:
        detail = usage.get(parent)
        if isinstance(detail, dict) and field in detail:
            n = detail[field]
            if not counter(n) or (counter(limit) and n > limit):
                return False, f'{parent}.{field} 不是有效子计数'
    if t is None:
        if p is None or c is None:
            return None, "字段缺失"
        return None, "无 total_tokens"
    if p is None or c is None:
        # Anthropic 的 input_tokens 不含缓存写入，加总规则不同，不做判据
        return None, "缺 prompt/completion"
    if not all(map(counter, (p, c, t))):
        return False, "usage 计数必须是非负整数"
    if "prompt_tokens" not in usage:
        p = input_count(usage)
        if p is None:
            return False, "缓存计数不是非负整数"
    if p + c == t:
        return True, f"{p}+{c}={t}"
    return False, f"{p}+{c}={p + c} 但 total={t}（差 {t - p - c:+d}）"


def is_credit_error(hint: str) -> bool:
    """余额/额度不足 —— 这不是"掺水"，是压根没跑起来。"""
    if not hint:
        return False
    low = hint.lower()
    if "402" in hint:
        return True
    return any(k in low for k in CREDIT_HINTS)


def _err_hint(res: dict) -> str:
    """把一次失败的响应压成一句可读的原因。"""
    body = (res.get("body") or b"")[:400].decode("utf-8", "replace").strip()
    try:
        j = json.loads(body)
        e = j.get("error") if isinstance(j, dict) else None
        if isinstance(e, dict):
            return f"{res.get('status')} {e.get('type') or ''} {e.get('message') or ''}".strip()
        if isinstance(j, dict) and j.get("code"):
            return f"{res.get('status')} {j.get('code')} {j.get('message') or ''}".strip()
    except Exception:
        # 错误体不是 JSON（网关返回 HTML 之类），退回到原始文本即可
        pass
    if body:
        return f"{res.get('status')} {body[:120]}"
    return f"{res.get('status')} {res.get('error')}"

# ---------------------------------------------------------------------------
# 隐私：全局脱敏器
# ---------------------------------------------------------------------------

class SecretBox:
    """持有敏感串，供 redact() 全局替换。只在内存里。"""

    _secrets: list[str] = []

    @classmethod
    def add(cls, value: str | None) -> None:
        if not value:
            return
        v = value.strip()
        if len(v) < 6:
            return
        if v not in cls._secrets:
            cls._secrets.append(v)

    @classmethod
    def scrub(cls, text: str) -> str:
        if not text:
            return text
        out = text
        # 先替换最长串，避免 base_url 被 key 规则切碎
        for s in sorted(cls._secrets, key=len, reverse=True):
            out = out.replace(s, "<REDACTED>")
            # 也替换 URL 编码 / 去协议的形式
            bare = re.sub(r"^https?://", "", s)
            if bare != s:
                out = out.replace(bare, "<REDACTED>")
        # 兜底：任何形如 sk-xxx 的串
        out = re.sub(r"sk-[A-Za-z0-9_\-]{12,}", "sk-<REDACTED>", out)
        return out


_ASCII_FALLBACK = {
    "✓": "[OK]", "✗": "[X]", "⚠": "[!]", "·": "-", "×": "x", "→": "->",
    "🔴": "[BAD]", "🟠": "[!!]", "🟡": "[?]", "🟢": "[OK]",
    "…": "...", "—": "--", "（": "(", "）": ")", "：": ": ", "，": ", ",
}

_ASCII_MODE = False


def set_ascii_mode(on: bool) -> None:
    """跨模块设置 ASCII 输出模式（拆模块后 global 不再是同一个命名空间）。"""
    global _ASCII_MODE
    _ASCII_MODE = bool(on)


def _to_ascii(text: str) -> str:
    for k, v in _ASCII_FALLBACK.items():
        text = text.replace(k, v)
    return text.encode("ascii", "replace").decode("ascii")


def out(text: str = "") -> None:
    """唯一的标准输出入口，强制脱敏。"""
    line = SecretBox.scrub(str(text))
    if _ASCII_MODE:
        line = _to_ascii(line)
    try:
        sys.stdout.write(line + "\n")
    except UnicodeEncodeError:
        sys.stdout.write(_to_ascii(line) + "\n")
    sys.stdout.flush()


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------

def normalize_base(raw: str) -> str:
    """把用户可能粘贴的完整接口地址归一成站点根。

    常见粘贴形式：https://x.com/v1 、 https://x.com/v1/chat/completions 、
    https://x.com/openai/v1 。不处理的话会拼成 /v1/v1/models 直接 404。
    """
    b = (raw or "").strip().rstrip("/")
    for suffix in ("/v1/chat/completions", "/v1/messages", "/v1/responses", "/v1"):
        if b.endswith(suffix):
            b = b[: -len(suffix)]
            break
    return b or (raw or "").strip()


# 常见中转站的 API 前缀。用户往往只拿到域名，不知道该拼哪一段。
BASE_CANDIDATES = ("", "/api", "/openai", "/compatible-mode", "/v1", "/api/openai")


def detect_base(raw: str, key: str, timeout: int = 20, verbose: bool = True):
    """给一个域名，自动找出真正能用的 API 根路径。

    逐个尝试 <candidate>/v1/models，第一个返回 200 且带模型列表的就是答案。
    返回 (base, 探测记录)。base 已归一化（去掉末尾 /v1）。
    """
    raw = (raw or "").strip()
    if not raw:
        return None, []
    if not re.match(r"^https?://", raw, re.I):
        raw = "https://" + raw
    m = re.match(r"^(https?://[^/]+)(/.*)?$", raw)
    origin = m.group(1).rstrip("/")
    suffix = (m.group(2) or "").strip("/")
    cands = []
    if suffix:
        cands.append("/" + suffix)
    cands += list(BASE_CANDIDATES)

    trace = []
    seen = set()
    for c in cands:
        base = (origin + c).rstrip("/")
        if base in seen:
            continue
        seen.add(base)
        for path in ("/v1/models", "/models"):
            try:
                req = urllib.request.Request(base + path,
                                             headers={"Authorization": "Bearer " + key,
                                                      "User-Agent": f"relay-probe/{VERSION}"})
                with open_request(req, timeout=timeout) as x:
                    body = json.loads(x.read())
                data = body.get("data") or body.get("models") or []
                ids = [d.get("id") for d in data if isinstance(d, dict)]
                if ids:
                    trace.append({"candidate": base, "path": path,
                                  "status": 200, "models": len(ids)})
                    # 归一化：去掉末尾 /v1，Http 会自己补
                    return normalize_base(base), trace
                trace.append({"candidate": base, "path": path, "status": 200, "models": 0})
            except urllib.error.HTTPError as e:
                trace.append({"candidate": base, "path": path, "status": e.code})
            except Exception as e:
                trace.append({"candidate": base, "path": path,
                              "status": None, "error": type(e).__name__})
    return None, trace


class Http:
    """带重试与退避的极简 HTTP 客户端。

    只对「网络层错误」重试（连接重置、超时、DNS），不对 4xx/5xx 重试 ——
    后者是服务端的明确回应，重试只会加重对方负担。
    """

    def __init__(self, base: str, key: str, timeout: int = 120,
                 retries: int = 2, backoff: float = 0.6, min_interval: float = 0.0,
                 max_rpm: int = 0, max_requests: int = 0):
        self.min_interval = max(0.0, float(min_interval or 0.0))
        # 每分钟请求数上限。0 = 不限（保持原有并发行为）。
        # 设了它就意味着"严格节流"：所有请求串行排队，宁慢勿封。
        self.max_rpm = max(0, int(max_rpm or 0))
        self.rpm_window = 60.0        # 配额窗口（秒）；测试里会调小
        # 总请求预算。0 = 不限。用试用 key（几十次就作废）时设一个上限，
        # 让工具在预算耗尽前主动停、照常出报告，而不是把额度打光。
        self.max_requests = max(0, int(max_requests or 0))
        self._lock = threading.Lock()
        self._recent: list[float] = []
        self.cooldowns = 0            # 因 429 自动降速的次数
        self._last_call = 0.0
        self.base = normalize_base(base)
        self.key = key
        self.timeout = timeout
        self.retries = max(0, retries)
        self.backoff = backoff
        self.stats = {"requests": 0, "retries": 0, "network_errors": 0,
                      "ok": 0, "fail": 0}
        # 失败分三类：网络层（可重试）、鉴权/风控（必须停）、额度（必须停）
        self.network_failures = 0
        self.net_streak = 0          # 连续网络失败次数（成功一次就清零）
        self.net_fail_seconds = 0.0  # 连续失败累计耗时（成功一次就清零）
        self.forbidden = 0           # 403 次数（权限/风控，不等于 key 失效）
        self.rate_limited = 0        # 429 次数（限流，重试有用但会拖时间）
        self.auth_failed = False

    def _throttle(self):
        """全局节流。

        - 只设了 min_interval：沿用原行为（各线程各自等待，保留并发收益）；
        - 设了 max_rpm：进入严格模式，所有请求**串行**排队，先满足全局间隔，
          再满足"最近 60 秒内不超过 max_rpm 次"。对频率风控严格的站，
          并发是封号的主要原因，宁慢勿封。
        """
        if self.max_rpm <= 0:
            if self.min_interval <= 0:
                return
            wait = self._last_call + self.min_interval - time.time()
            if wait > 0:
                time.sleep(wait)
            self._last_call = time.time()
            return

        with self._lock:
            now = time.time()
            if self.min_interval > 0:
                wait = self._last_call + self.min_interval - now
                if wait > 0:
                    time.sleep(wait)
                    now = time.time()
            self._recent = [t for t in self._recent if now - t < self.rpm_window]
            while len(self._recent) >= self.max_rpm:
                sleep_for = self.rpm_window - (now - self._recent[0]) + 0.05
                if sleep_for > 0:
                    time.sleep(sleep_for)
                now = time.time()
                self._recent = [t for t in self._recent if now - t < self.rpm_window]
            self._recent.append(now)
            self._last_call = now

    def _once(self, path, payload, method, extra_headers, timeout, raw_stream):
        self._throttle()
        url = self.base + path
        headers = {
            "Authorization": "Bearer " + self.key,
            "User-Agent": f"relay-probe/{VERSION}",
        }
        data = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if extra_headers:
            headers.update(extra_headers)
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        t0 = time.time()
        try:
            resp = open_request(req, timeout=timeout or self.timeout)
            if raw_stream:
                return {"status": resp.status, "headers": dict(resp.headers),
                        "resp": resp, "dt": time.time() - t0, "error": None,
                        "_retryable": False}
            body = resp.read()
            return {"status": resp.status, "headers": dict(resp.headers),
                    "body": body, "dt": time.time() - t0, "error": None,
                    "_retryable": False}
        except urllib.error.HTTPError as e:
            try:
                body = e.read()
            except Exception:
                body = b""
            hdrs = dict(e.headers)
            # 429 是限流，不是服务端拒绝——退避后重试才符合对端期望
            retryable = e.code == 429
            return {"status": e.code, "headers": hdrs, "body": body,
                    "dt": time.time() - t0, "error": f"HTTP {e.code}",
                    "_retryable": retryable,
                    "_retry_after": hdrs.get("Retry-After")}
        except Exception as e:  # 连接重置 / 超时 / DNS
            # 超时不再重试：一次已经等满了 timeout，重试只会把耗时翻倍。
            # 连接重置/拒绝这类快速失败仍然重试。
            is_timeout = _is_timeout(e)
            return {"status": None, "headers": {}, "body": b"",
                    "dt": time.time() - t0, "error": repr(e),
                    "_retryable": not is_timeout, "_timeout": is_timeout}

    def _open(self, path: str, payload=None, method="POST", extra_headers=None,
              timeout=None, raw_stream=False):
        if self.auth_failed:
            # 已经确认鉴权/风控失败，别再打——继续打只会加速 key 被禁。
            # 这一下没有真的发出去，不该消耗请求预算。
            return {"status": 401, "headers": {}, "body": b"",
                    "dt": 0.0, "error": "auth blocked (circuit open)"}
        attempt = 0
        while True:
            with self._lock:
                if self.max_requests and self.stats['requests'] >= self.max_requests:
                    raise RelayDown('请求预算已用完', ['已完成的观测保留'])
                self.stats['requests'] += 1
            res = self._once(path, payload, method, extra_headers, timeout, raw_stream)
            limit = self.retries + (2 if res.get("status") == 429 else 0)
            if not res.get("_retryable") or attempt >= limit:
                if res.get("_retryable"):
                    self.stats["network_errors"] += 1
                status = res.get("status")
                if status is None:
                    self.network_failures += 1
                    self.net_streak += 1
                    self.net_fail_seconds += float(res.get("dt") or 0)
                elif status == 401:
                    # 401 = 凭证无效，重试无意义，且继续打会加速被封
                    self.auth_failed = True
                elif status == 429:
                    self.rate_limited += 1
                    self.net_streak = 0
                    self.cooldowns += 1
                    # 被限流就自动降速：下一次至少比这次慢一倍，上限 5 秒
                    base = self.min_interval or 0.3
                    self.min_interval = min(5.0, max(base * 2, base + 0.3))
                elif status == 403:
                    # 403 = 权限/风控/地区限制，很常见（单模型地区锁、分组没权限、WAF）。
                    # 它只说明"这个模型/这个端点不能走"，不代表整条通道废了。
                    self.forbidden += 1
                    self.net_streak = 0
                    self.net_fail_seconds = 0.0
                else:
                    self.net_streak = 0
                    self.net_fail_seconds = 0.0
                    self.rate_limited = 0      # 成功即清零，"连续"才有意义
                if status == 200:
                    self.stats["ok"] += 1
                else:
                    self.stats["fail"] += 1
                res.pop("_retryable", None)
                return res
            attempt += 1
            self.stats["retries"] += 1
            wait = self.backoff * (2 ** (attempt - 1)) + random.random() * 0.2
            if res.get("status") == 429:
                ra = res.get("_retry_after")
                try:
                    wait = max(wait, float(ra)) if ra else max(wait, 2.0)
                except Exception:
                    # Retry-After 不是数字（有的是 HTTP 日期），退回固定 2 秒
                    wait = max(wait, 2.0)
            # 指数退避 + 抖动，避免同时重试
            time.sleep(wait)

    def get(self, path, **kw):
        kw.pop("payload", None)
        return self._open(path, None, "GET", **kw)

    def post(self, path, payload, **kw):
        return self._open(path, payload, "POST", **kw)

    def stream(self, path, payload, extra_headers=None, timeout=180):
        return self._open(path, payload, "POST", extra_headers=extra_headers,
                          timeout=timeout, raw_stream=True)


def as_json(res) -> dict:
    if not res or not res.get("body"):
        return {}
    try:
        value = json.loads(res["body"].decode("utf-8", "replace"))
        return value if isinstance(value, dict) else {}
    except Exception:
        return {}


def raw_text(res) -> str:
    if not res or not res.get("body"):
        return ""
    return res["body"].decode("utf-8", "replace")


# ---------------------------------------------------------------------------
# 文本生成（唯一、可复现、不像 prompt injection）
# ---------------------------------------------------------------------------

EN_WORDS = ("the of and to in for on with as at by from that which while because however "
            "system network memory process data request response server client cache "
            "performance latency throughput storage index query result value method "
            "model token vector matrix signal protocol packet buffer thread queue").split()

ZH_WORDS = ("计算机 数据结构 算法 复杂度 缓存 索引 查询 系统 网络 协议 请求 响应 服务 性能 "
            "时延 吞吐 存储 内存 进程 线程 队列 缓冲区 模型 参数 训练 推理 向量 矩阵 "
            "硬件 磁盘 读取 写入 并发 规模 设计 实现 长期 主导 地位 平衡 二叉树 哈希表 "
            "扫描 节点 扇出 关系型 数据库 选型 决定 条件 承载").split()


def unique_text(n_chars: int, seed: int, lang: str = "en") -> str:
    rnd = random.Random(seed)
    pool = ZH_WORDS if lang == "zh" else EN_WORDS
    sep = "" if lang == "zh" else " "
    parts, total = [], 0
    while total < n_chars:
        w = rnd.choice(pool)
        parts.append(w)
        total += len(w) + len(sep)
    return sep.join(parts)[:n_chars]


# ---------------------------------------------------------------------------
# 可选 tokenizer：装了 tiktoken 才能做绝对对账，没装则退化为字符估算
# ---------------------------------------------------------------------------
try:
    import tiktoken as _tiktoken
    _TOKEN_ENC = _tiktoken.get_encoding("o200k_base")
except Exception:
    _tiktoken = None
    _TOKEN_ENC = None


def tokenizer_name() -> str | None:
    return "o200k_base" if _TOKEN_ENC is not None else None


def exact_token_count(text: str) -> int | None:
    if _TOKEN_ENC is None:
        return None
    try:
        return len(_TOKEN_ENC.encode(text))
    except Exception:
        return None


def unique_token_text(n_tokens: int, seed: int) -> tuple[str, int]:
    """生成约 n_tokens 的英文文本，返回 (文本, 真实 token 数)。

    有 tiktoken 时按 token 精确截断；没有时按 4 字符/token 估算。
    """
    rnd = random.Random(seed)
    if _TOKEN_ENC is None:
        txt = unique_text(max(16, n_tokens * 4), seed, "en")
        return txt, max(1, len(txt) // 4)
    words: list[str] = []
    while True:
        words.append(rnd.choice(EN_WORDS))
        if len(words) % 32:
            continue
        if len(_TOKEN_ENC.encode(" ".join(words))) >= n_tokens:
            break
    toks = _TOKEN_ENC.encode(" ".join(words))[:n_tokens]
    txt = _TOKEN_ENC.decode(toks)
    return txt, len(_TOKEN_ENC.encode(txt))


# ---------------------------------------------------------------------------
# 统一适配层：同时支持 OpenAI chat/completions、Anthropic messages、Responses
# ---------------------------------------------------------------------------

class Adapter:
    def __init__(self, http: Http):
        self.http = http
        # 站点没有 /v1/messages 时（如 OpenRouter），Claude 模型改走 chat/completions
        self.anthropic_unavailable = False

    # ---- OpenAI ----
    def openai_chat(self, model, prompt, max_tokens=16, timeout=120, **extra):
        payload = {"model": model,
                   "messages": [{"role": "user", "content": prompt}],
                   "max_tokens": max_tokens}
        payload.update(extra)
        return self.http.post("/v1/chat/completions", payload, timeout=timeout)

    # ---- Anthropic ----
    def anthropic(self, model, prompt, max_tokens=16, timeout=120, system=None, **extra):
        payload = {"model": model, "max_tokens": max_tokens,
                   "messages": [{"role": "user", "content": prompt}]}
        if system is not None:
            payload["system"] = system
        payload.update(extra)
        if not self.anthropic_unavailable:
            res = self.http.post("/v1/messages", payload,
                                 extra_headers={"anthropic-version": "2023-06-01"},
                                 timeout=timeout)
            if res.get("status") not in (404, 405):
                return res
            self.anthropic_unavailable = True
        # 回退：用 OpenAI 兼容口调用同一个模型（Anthropic 专有参数要剥掉）
        chat = {"model": model, "max_tokens": max_tokens,
                "messages": [{"role": "user", "content": prompt}]}
        if system is not None:
            chat["messages"].insert(0, {"role": "system", "content": str(system)})
        for k in ("thinking", "tool_choice", "tools"):
            extra.pop(k, None)
        chat.update(extra)
        return self.http.post("/v1/chat/completions", chat, timeout=timeout)

    # 各家把缓存字段放的位置不同：有的在顶层，有的嵌在 *_tokens_details 里。
    CACHE_READ_KEYS = ("cache_read_input_tokens", "cached_tokens",
                       "cache_read_tokens", "cached_input_tokens")

    @classmethod
    def cache_read(cls, usage: dict) -> int:
        """从任意层级的 usage 里找出"读到缓存"的 token 数。"""
        best = 0
        if not isinstance(usage, dict):
            return 0
        for k in cls.CACHE_READ_KEYS:
            v = usage.get(k)
            if counter(v):
                best = max(best, v)
        for v in usage.values():
            if isinstance(v, dict):
                best = max(best, cls.cache_read(v))
        return best

    @staticmethod
    def input_tokens(body: dict) -> int | None:
        return input_count(body.get("usage"))

    @staticmethod
    def output_text(body: dict) -> str:
        ch = (body.get("choices") or [{}])[0]
        msg = ch.get("message") or {}
        if msg.get("content"):
            return msg["content"]
        return "".join(b.get("text", "") for b in (body.get("content") or [])
                       if b.get("type") == "text")


# ---------------------------------------------------------------------------
# 判定常量
# ---------------------------------------------------------------------------

# 供应商 / 上游泄漏特征：命中即说明响应里混入了别的厂商痕迹
# 注意：service_tier、usage 之类是多家共有的字段，不能作为判据
LEAK_PATTERNS = {
    "gemini/vertex": [r"thought_signature", r"extra_content", r"groundingMetadata",
                      r"modelVersion", r"\bgemini\b", r"vertexai", r"vertex_ai",
                      r'"candidates"\s*:\s*\['],
    "openai": [r"chatcmpl-", r'"object"\s*:\s*"chat\.completion"',
               r'"object"\s*:\s*"response"', r"system_fingerprint",
               r"encrypted_content", r'"access_programs"'],
    "anthropic": [r"msg_01", r"toolu_01", r"cache_creation_input_tokens",
                  r'"stop_reason"\s*:\s*"(end_turn|tool_use|max_tokens)"',
                  r"claude"],
    "deepseek": [r"deepseek", r'"moonshot"', r"\bkimi\b"],
    "qwen/aliyun": [r"\bqwen", r"dashscope", r"tongyi", r"\baliyun\b"],
    "glm/zhipu": [r"zhipu", r"\bglm[-_]", r"chatglm"],
    "doubao/volc": [r"volcengine", r"doubao", r"ark\.cn"],
    "baidu": [r"\bernie\b", r"wenxin", r"yiyan"],
    "tencent": [r"hunyuan"],
    "minimax": [r"minimax", r"abab\d"],
    "grok": [r'"grok', r"\bxai\b"],
    "meta": [r"\bllama\b", r"meta-llama"],
    "mistral": [r"\bmistral", r"mixtral"],
    "aggregator": [r"openrouter", r"together\.ai", r"fireworks", r"siliconflow",
                   r"novita", r"groq\.com"],
}

# 每个家族"允许出现"的特征；命中其余家族才算泄漏
FAMILY_ALLOWED = {
    "anthropic": {"anthropic", "aggregator"},
    "openai": {"openai", "aggregator"},
}

# ---------------------------------------------------------------------------
# 结构指纹：比正则更可靠，一次调用就能定性
#
# 不同厂商的响应在"字段结构"上有硬性差异。Gemini 会在 message 里塞
# extra_content，OpenAI 有 system_fingerprint/service_tier，Anthropic 用
# content[] + stop_reason。这些是协议层的，中转站很难无痕抹平。
# ---------------------------------------------------------------------------

# 某家族绝不该出现的顶层字段
FOREIGN_TOP_KEYS = {
    "openai": {"candidates", "promptFeedback", "usageMetadata", "modelVersion",
               "groundingMetadata", "inferenceMetadata"},
    "anthropic": {"choices", "system_fingerprint", "object"},
}

# 某家族绝不该出现的 message/usage 子字段
FOREIGN_MSG_KEYS = {
    "openai": {"thought_signature", "candidates", "citationMetadata"},
    "anthropic": {"tool_calls", "function_call", "refusal", "annotations"},
}

# 注：usage 子字段差异不参与结构调整判定（聚合站会归一化字段），
# 这类差异走 usage_field_extras() 报 info。


# thinking 签名的字节结构可以用来判断来源，但必须先排除一个陷阱：
#
#   Fernet 令牌 = 0x80 | 8 字节大端时间戳 | IV(16) | 密文 | HMAC(32)
#
# 当前 Unix 时间约 17.95 亿，8 字节大端是 00 00 00 00 6a fd b8 b4 —— 高 4 字节全是 0。
# 于是 Fernet 的前 5 个字节恒为 80 00 00 00 00，和"Gemini 信封"完全撞车。
# 早期版本因此把中转站本地生成的 Fernet 签名误判成 Gemini，这是假阳性。
#
# 正确做法：先按 Fernet 结构校验（版本字节 + 时间戳落在当前时间附近 + 长度够），
# 命中就是"中转站自己加密的"，绝不能归因给任何厂商。
FERNET_VERSION = 0x80
FERNET_MIN_LEN = 73          # 1 + 8 + 16 + 16(cipher) + 32(hmac)


def _b64_any(sig: str):
    """标准字母表和 urlsafe 都试一遍 —— Fernet 用的是 base64url。"""
    pad = "=" * (-len(sig) % 4)
    for dec in (base64.urlsafe_b64decode, base64.b64decode):
        try:
            raw = dec(sig + pad)
            if raw:
                return raw
        except Exception:
            continue
    return None


def signature_vendor(sig: str) -> str:
    """识别 thinking signature 的实际来源。

    返回值：
      fernet    中转站本地生成（Fernet 令牌，时间戳≈当前）——不是任何厂商签名
      anthropic / openai   密文里带厂商明文
      other     认不出来
      unknown   太短或解不开
    """
    if not isinstance(sig, str) or len(sig) < 16:
        return "unknown"
    raw = _b64_any(sig)
    if raw is None:
        return "unknown"

    # 1) Fernet 优先 —— 必须排除掉，否则会把本地签章当成厂商信封
    if len(raw) >= FERNET_MIN_LEN and raw[0] == FERNET_VERSION:
        ts = struct.unpack(">Q", raw[1:9])[0]
        if abs(time.time() - ts) <= 86400 * 7:
            return "fernet"

    # 2) 密文里的明文特征
    low = raw.lower()
    if b"claude" in low or b"anthropic" in low:
        return "anthropic"
    if b"openai" in low or b"gpt-" in low:
        return "openai"
    return "other"


def shape_fingerprint(body: dict, family: str) -> dict:
    """从一次响应里提取结构指纹（不含业务内容）。"""
    if not isinstance(body, dict):
        return {}
    usage = body.get("usage") or {}
    ptd = usage.get("prompt_tokens_details") or {}
    itd = usage.get("input_tokens_details") or {}
    if family == "anthropic":
        blocks = body.get("content") or []
        msg_keys = set()
        content_types = {b.get("type") for b in blocks if isinstance(b, dict) and isinstance(b.get("type"), str)}
    else:
        msg = (body.get("choices") or [{}])[0].get("message") or {}
        msg_keys = set(msg.keys()) if isinstance(msg, dict) else set()
        content_types = set()
    extra = msg.get("extra_content") if family != "anthropic" and isinstance(msg, dict) else None
    google = extra.get("google") if isinstance(extra, dict) else None
    return {
        "google_signature": isinstance(google, dict) and isinstance(google.get("thought_signature"), str) and bool(google["thought_signature"]),
        "id_prefix": (body.get("id") or "")[:8],
        "top_keys": set(body.keys()),
        "msg_keys": msg_keys,
        "usage_keys": set(usage.keys()),
        "ptd_keys": set(ptd.keys()) if isinstance(ptd, dict) else set(),
        "itd_keys": set(itd.keys()) if isinstance(itd, dict) else set(),
        "content_types": content_types,
        "has_extra_content": "extra_content" in msg_keys,
        "has_system_fingerprint": "system_fingerprint" in body,
    }


def shapesig(body: dict, family: str) -> tuple:
    """一次响应的结构签名（只看字段集合，不看内容），用于检测多上游。"""
    if not isinstance(body, dict):
        return ("bad",)
    usage = body.get("usage") or {}
    if family == "anthropic":
        inner = tuple(sorted(usage.keys()))
        inner2 = tuple(sorted({b.get("type") for b in (body.get("content") or [])
                               if isinstance(b, dict) and isinstance(b.get("type"), str)}))
    else:
        msg = (body.get("choices") or [{}])[0].get("message") or {}
        inner = tuple(sorted(msg.keys())) if isinstance(msg, dict) else ()
        inner2 = tuple(sorted(usage.keys()))
    ptd = tuple(sorted((usage.get("prompt_tokens_details") or {}).keys())) \
        if isinstance(usage.get("prompt_tokens_details"), dict) else ()
    return (tuple(sorted(body.keys())), inner, inner2, ptd)


def struct_anomalies(fp: dict, family: str) -> list[str]:
    """返回结构上"绝不该出现"的字段清单。"""
    if not fp:
        return []
    bad = ["message.extra_content.google.thought_signature"] if fp.get("google_signature") else []
    for k in FOREIGN_TOP_KEYS.get(family, set()) & fp.get("top_keys", set()):
        bad.append(f"top.{k}")
    for k in FOREIGN_MSG_KEYS.get(family, set()) & fp.get("msg_keys", set()):
        bad.append(f"message.{k}")
    return sorted(bad)


def usage_field_extras(fp: dict) -> list[str]:
    """usage 里多出来的子字段——只说明计费口径不同，不说明换了模型。"""
    if not fp:
        return []
    known = {"cached_tokens", "audio_tokens", "image_tokens", "reasoning_tokens",
             "accepted_prediction_tokens", "rejected_prediction_tokens",
             "cache_write_tokens", "cache_write_tokens_details",
             "video_tokens", "web_search_tokens"}
    return sorted(set(fp.get("ptd_keys") or []) - known)


# 跨模型同源检测用的提示词：短、确定、风格差异小，便于比相似度
ALIAS_PROMPTS = [
    "用恰好一句话解释什么是快速排序，不要用列表，不要用加粗。",
    "用恰好一句话解释什么是虚拟内存，不要用列表，不要用加粗。",
    "用恰好一句话解释什么是哈希冲突，不要用列表，不要用加粗。",
]

# 知识边界检测用的事件（日期明确、答案收敛）
CUTOFF_FACTS = [
    ("2024年11月美国总统大选的结果", ["特朗普", "Trump"]),
    ("2025年1月20日美国总统就职典礼", ["就职", "宣誓", "47"]),
    ("DeepSeek-R1 模型的发布", ["DeepSeek", "R1", "推理"]),
    ("教皇方济各去世后当选的新教皇", ["良十四世", "利奥十四世", "Leo"]),
    ("OpenAI 发布 GPT-5 的时间", ["2025", "8月", "八月"]),
    ("2025年诺贝尔文学奖得主", ["克拉斯诺霍尔卡伊", "拉斯洛", "Krasznahorkai"]),
]



# ---------------------------------------------------------------------------
# 探针主体
# ---------------------------------------------------------------------------


def encoder_for(model: str):
    """按模型挑正确的 tiktoken 编码器。

    gpt-4o / gpt-4.1 / gpt-5 / o1..o4 用 o200k_base；
    gpt-4 / gpt-3.5 / gpt-4-turbo 用 cl100k_base。
    挑错编码器会让斜率整体偏移 ~10%，造成 TOKENIZER_FAMILY_MISMATCH 误报。
    """
    try:
        import tiktoken
    except Exception:                       # noqa: BLE001
        return None
    m = (model or "").lower()
    # 编码器文件需要联网下载一次；离线或下载失败时返回 None，由调用方跳过
    for name in (("cl100k_base",) if ("gpt-4" in m or "gpt-3.5" in m)
                 and not any(k in m for k in ("gpt-4o", "gpt-4.1"))
                 else ("o200k_base",)):
        try:
            return tiktoken.get_encoding(name)
        except Exception:                   # noqa: BLE001
            continue
    return None
