# -*- coding: utf-8 -*-
"""rp_ref —— 按型号标定的分词参考值（tokens per char）。

为什么需要它：早期版本用"一个 Anthropic 参考值"套所有 Claude 型号，
结果 `claude-opus-4-7` 被误报成计费异常——它比 4-6 费 token 得多。

数据来源：2026-11 在 站点A / 站点B / 站点C 三个互相独立的中转站上
两轮交叉标定（13 个关键字覆盖 14 个型号、每型号 4 档 × 3 站）。同一型号跨站极差 0.000。

**关键发现：Claude 只有两代分词器**

| 代次 | 英文 tokens/字符 | 覆盖型号 |
|---|---|---|
| 旧代 | **0.1658** | opus-4-6、sonnet-4-6、haiku-4-5 |
| 新代 | **0.2125** | opus-4-7/4-8/5/5-5、sonnet-5/5-5、haiku-5-5、fable-5-x |

中文斜率在所有型号、所有站点都是 **1.2357**——中文成本主要由逐字决定。

用法：`ref_for(model)` 返回该型号的 (en, zh) 参考值；没标定过返回 None。
单位是 **tokens / 字符**，与 `fit_line` 的斜率口径一致。

来源标注：`relay-calibrated` —— 由三家独立中转站交叉标定，
跨站极差 0.000，**不是** Anthropic 官方值。
"""
from __future__ import annotations

# 两代分词器
_OLD = (0.1658, 1.2357)
_NEW = (0.2125, 1.2357)

# 型号关键字 -> 参考值（按关键字长度倒序匹配，长的优先）
TOKENIZER_REF = {
    # 旧代
    "opus-4-6": _OLD,
    "sonnet-4-6": _OLD,
    "haiku-4-5": _OLD,
    # 新代
    "opus-4-7": _NEW,
    "opus-4-8": _NEW,
    "opus-5-5": _NEW,
    "opus-5": _NEW,
    "sonnet-5-5": _NEW,
    "sonnet-5": _NEW,
    "haiku-5-5": _NEW,
    "fable-5-2": _NEW,
    "fable-5-1": _NEW,
    "fable-5": _NEW,
}

# 允许偏差（相对值）：超过就是"分词口径明显不同"
TOLERANCE = 0.12

# 两代的英文分界：判断一个未知型号属于哪一代
GEN_SPLIT = 0.19


def ref_for(model: str):
    """按模型名找参考值；找不到返回 None。"""
    m = (model or "").lower()
    for key in sorted(TOKENIZER_REF, key=len, reverse=True):
        if key in m:
            return TOKENIZER_REF[key]
    return None


def deviation(observed, ref):
    """相对偏差（0.05 = 5%）。"""
    if not observed or not ref:
        return None
    return round(abs(observed - ref) / ref, 3)


def generation_of(model: str) -> str:
    """返回该型号所属的分词代次（"old" / "new" / ""）。"""
    ref = ref_for(model)
    if not ref:
        return ""
    return "old" if ref[0] < GEN_SPLIT else "new"
