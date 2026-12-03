# -*- coding: utf-8 -*-
"""rp_official —— 用官方 API 做"上游真值"基线。

用途：中转站声称是 GPT/Claude/某国产模型，但实际可能换了模型。
我们无法从响应里读出模型身份，但可以拿**同一段文本**同时问官方 API，
比较两边自己算出来的 prompt_tokens。

支持两类协议：
- OpenAI 兼容（OpenAI / DeepSeek / 通义 / Moonshot / SiliconFlow / 智谱 / Gemini）
- Anthropic 原生（/v1/messages + x-api-key）

配置可通过环境变量覆盖：
    OFFICIAL_<NAME>_BASE    自定义 base_url
    OFFICIAL_<NAME>_MODEL   自定义模型名
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from rp_transport import open_request

# style: "openai" = /chat/completions；"anthropic" = /v1/messages
PROVIDERS = {
    "openai": {
        "base": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
        "label": "OpenAI",
        "style": "openai",
    },
    "anthropic": {
        "base": "https://api.anthropic.com",
        "model": "claude-3-5-haiku-latest",
        "label": "Anthropic",
        "style": "anthropic",
    },
    "deepseek": {
        "base": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
        "label": "DeepSeek",
        "style": "openai",
    },
    "dashscope": {
        "base": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "model": "qwen-plus",
        "label": "通义千问",
        "style": "openai",
    },
    "moonshot": {
        "base": "https://api.moonshot.cn/v1",
        "model": "kimi-k3",
        "label": "Moonshot",
        "style": "openai",
        "temperature": 1,
    },
    "siliconflow": {
        "base": "https://api.siliconflow.cn/v1",
        "model": "Qwen/Qwen2.5-7B-Instruct",
        "label": "SiliconFlow",
        "style": "openai",
    },
    "bigmodel": {
        "base": "https://open.bigmodel.cn/api/paas/v4",
        "model": "glm-4-flash",
        "label": "智谱 GLM",
        "style": "openai",
    },
    "gemini": {
        "base": "https://generativelanguage.googleapis.com/v1beta/openai",
        "model": "gemini-flash-lite-latest",
        "label": "Gemini",
        "style": "openai",
    },
}

# 中英双语、各两档：两档才能把"分词器斜率"和"固定前缀开销"分开
SAMPLE_PLAN = (("en", 400), ("en", 1600), ("zh", 140), ("zh", 280))


def cfg_of(provider: str) -> dict:
    """取 provider 配置，允许环境变量覆盖 base/model。"""
    base = dict(PROVIDERS.get(provider) or {})
    if not base:
        return {}
    env = "OFFICIAL_" + provider.upper()
    if os.environ.get(env + "_BASE"):
        base["base"] = os.environ[env + "_BASE"]
    if os.environ.get(env + "_MODEL"):
        base["model"] = os.environ[env + "_MODEL"]
    return base


def _post(url: str, headers: dict, payload: dict, timeout: int = 60) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST", headers=headers)
    t0 = time.time()
    try:
        with open_request(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8", "replace") or "{}")
            return {"status": resp.status, "body": body, "dt": time.time() - t0}
    except urllib.error.HTTPError as e:
        return {"status": e.code, "body": {}, "dt": time.time() - t0,
                "error": e.read().decode("utf-8", "replace")[:160]}
    except Exception as e:                      # noqa: BLE001
        return {"status": None, "body": {}, "dt": time.time() - t0,
                "error": repr(e)[:160]}


def sample(provider: str, key: str, text: str, model: str = "") -> dict:
    """问官方 API 一次，返回它自己算的输入 token 数与输出。"""
    cfg = cfg_of(provider)
    if not cfg:
        return {"ok": False, "error": f"未知 provider: {provider}"}
    model = model or cfg["model"]

    if cfg.get("style") == "anthropic":
        r = _post(
            cfg["base"].rstrip("/") + "/v1/messages",
            {"x-api-key": key, "anthropic-version": "2023-06-01",
             "Content-Type": "application/json"},
            {"model": model, "max_tokens": 32,
             "messages": [{"role": "user", "content": text}]})
    else:
        payload = {"model": model, "max_tokens": 32,
                   "messages": [{"role": "user", "content": text}]}
        payload["temperature"] = cfg.get("temperature", 0)
        r = _post(cfg["base"].rstrip("/") + "/chat/completions",
                  {"Authorization": "Bearer " + key,
                   "Content-Type": "application/json"}, payload)

    if r["status"] != 200:
        return {"ok": False, "status": r["status"],
                "error": r.get("error") or ("HTTP %s" % r["status"])}

    body = r["body"] or {}
    usage = body.get("usage") or {}
    tok = usage.get("prompt_tokens")
    if not isinstance(tok, int):
        tok = usage.get("input_tokens")
    if isinstance(tok, int) and "cache_creation_input_tokens" in usage:
        # Anthropic 的 input_tokens 不含缓存；做指纹时用总量更可比
        tok += usage.get("cache_creation_input_tokens") or 0
    out = ""
    try:
        out = (body["choices"][0]["message"]["content"] or "")
    except Exception:                            # noqa: BLE001
        try:
            out = "".join(b.get("text", "") for b in (body.get("content") or [])
                          if isinstance(b, dict))
        except Exception:                        # noqa: BLE001
            out = ""
    return {"ok": isinstance(tok, int) and tok > 0, "tokens": tok,
            "chars": len(text),
            "ratio": round(len(text) / tok, 2)
            if isinstance(tok, int) and tok else None,
            "output": (out or "")[:200], "dt": round(r["dt"], 2)}


def fit_line(points) -> tuple:
    """最小二乘拟合 tokens = a*chars + b，返回 (斜率, 截距)。"""
    pts = [(c, t) for c, t in points if c and t]
    n = len(pts)
    if n < 2:
        return (None, None)
    sx = sum(c for c, _ in pts)
    sy = sum(t for _, t in pts)
    sxx = sum(c * c for c, _ in pts)
    sxy = sum(c * t for c, t in pts)
    den = n * sxx - sx * sx
    if den == 0:
        return (None, None)
    a = (n * sxy - sx * sy) / den
    b = (sy - a * sx) / n
    return (round(a, 4), round(b, 1))


def fingerprint_pair(provider: str, key: str, text_factory=None,
                     plan=SAMPLE_PLAN) -> dict:
    """按中英各两档取样，返回每档数据 + 最佳拟合的斜率/截距。"""
    rows = {}
    for lang, n in plan:
        text = text_factory(lang, n) if text_factory else ("word " * (n // 5))[:n]
        r = sample(provider, key, text)
        if not r.get("ok"):
            return {"ok": False, "error": r.get("error", "取样失败")}
        rows.setdefault(lang, []).append({"chars": r["chars"],
                                          "tokens": r["tokens"],
                                          "ratio": r["ratio"]})
        time.sleep(0.15)
    fits = {}
    for lang, pts in rows.items():
        slope, intercept = fit_line([(p["chars"], p["tokens"]) for p in pts])
        fits[lang] = {"slope": slope, "intercept": intercept,
                      "ratios": [p["ratio"] for p in pts]}
    cfg = cfg_of(provider)
    return {"ok": True, "rows": rows, "fits": fits,
            "en": fits.get("en", {}).get("ratios", [None])[0],
            "zh": fits.get("zh", {}).get("ratios", [None])[0],
            "label": cfg.get("label", provider), "model": cfg.get("model")}


CLAIM_PATTERNS = (
    ("openai", ("gpt", "o1", "o3", "o4", "codex")),
    ("anthropic", ("claude",)),
    ("gemini", ("gemini",)),
    ("deepseek", ("deepseek",)),
    ("dashscope", ("qwen", "qwq", "tongyi")),
    ("bigmodel", ("glm", "chatglm")),
    ("moonshot", ("kimi", "moonshot")),
    ("siliconflow", ("siliconflow",)),
)


def claim_of(model: str) -> str:
    """从模型名推断它"声称"是哪一家。"""
    m = (model or "").lower()
    for name, pats in CLAIM_PATTERNS:
        if any(p in m for p in pats):
            return name
    return ""
