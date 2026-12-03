#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
relay_probe.py — 中转站（API relay / 中转 API）是否"掺水"的统一检测器

隐私设计（重要）：
  * API Key 只从环境变量或 stdin 读取，**绝不接受命令行参数**（避免进入进程列表 / shell 历史）。
  * base_url 与 API Key 只存在于进程内存，脚本不写任何配置文件、缓存或历史记录。
  * 所有输出（标准输出 + 报告文件）都经过同一脱敏器，Key 与 base_url 一律被替换为占位符。
  * 不联网上报、不落盘原始响应（除非显式 --save-raw，且同样脱敏）。

用法：
  set RELAY_KEY=sk-xxx              # Windows
  export RELAY_KEY=sk-xxx           # bash
  python relay_probe.py --base https://api.example.com --quick
  echo sk-xxx | python relay_probe.py --base https://api.example.com --key-stdin

退出码：0 正常完成，2 无法连接 / 无可用模型，3 参数错误。
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from rp_core import *                       # noqa: F401,F403
from rp_core import (_TOKEN_ENC, _b64_any, _err_hint, _is_safety_reject,
                     _is_timeout, _to_ascii, SAFE_PREFIX, set_ascii_mode)  # noqa: F401
from rp_probe import Probe                  # noqa: F401
from rp_plan import build_plan, describe, execute, select_models, set_samples    # noqa: F401
from rp_report import (baseline_payload, compare_baseline, render_markdown,
                       save_baseline, site_fingerprint)  # noqa: F401
import re
import time


def read_key(args) -> str | None:
    if args.key_file:
        try:
            with open(args.key_file, "r", encoding="utf-8") as f:
                return f.readline().strip()
        except Exception:
            return None
    if args.key_env and args.key_env != "RELAY_KEY":
        return os.environ.get(args.key_env)
    if args.key_stdin:
        return sys.stdin.readline().strip()
    return os.environ.get("RELAY_KEY")


def _json_body(result: dict) -> dict:
    """CLI 的 --json 输出。与 MCP structuredContent 保持同一套语义：
    unavailable 且没有硬证据时 score 无意义，置 null 并标 score_valid=false。
    """
    sc = result.get("score") or {}
    valid = not (sc.get("verdict") == "unavailable" and not sc.get("hard_evidence"))
    body = {
        "version": VERSION,
        "models": result.get("models") or [], "catalog_models": result.get("catalog_models", []),
        "protocol": result.get("protocol"),
        "verdict": sc.get("verdict"),
        "label": sc.get("label"),
        "score": sc.get("score") if valid else None,
        "score_valid": valid,
        "reason": sc.get("reason"),
        "findings": result.get("findings") or [],
        "skipped": result.get("skipped") or {},
    }
    for key in ("assessment", "pricing", "output_cap", "cache", "protocols",
                "tools", "stream", "signature", "claude_cache", "leaks",
                "features", "shape", "alias", "cutoff", "meter",
                "official_count", "official_baseline", "tokenizer_family",
                "tier_profile", "peer_compare"):
        if result.get(key):
            body[key] = result[key]
    return body


def main() -> int:
    ap = argparse.ArgumentParser(
        description="中转站掺水检测器（隐私优先：Key 只经环境变量或 stdin）",
        epilog="示例： set RELAY_KEY=sk-xxx && python relay_probe.py --base https://api.x.com --quick")
    ap.add_argument("--base", required=True, help="中转站 base_url，例如 https://api.example.com")
    ap.add_argument("--key-env", default="RELAY_KEY", help="存放 Key 的环境变量名（默认 RELAY_KEY）")
    ap.add_argument("--key-stdin", action="store_true", help="从 stdin 读取 Key")
    ap.add_argument("--key-file", help="从文件首行读取 Key（用完请自行删除该文件）")
    ap.add_argument("--label", default="", metavar="NAME",
                    help="对比模式下本站在报告里的名字（默认用域名，但会被脱敏）")
    ap.add_argument("--compare", action="store_true",
                    help="横向对比模式：对 --base 与所有 --peer 跑同一组探针，"
                         "输出价格/稳定性/开发适配排名（模型用 --models 指定）")
    ap.add_argument("--peer", action="append", metavar="NAME=URL",
                    help="跨站输出比对：指定另一个站的名称与地址（可重复），"
                         "key 从环境变量 PEER_<NAME> 读取")
    ap.add_argument("--official", metavar="LIST",
                    help="官方基线厂商，逗号分隔：openai,anthropic,deepseek,dashscope,moonshot,"
                         "siliconflow,bigmodel,gemini。对应的 key 放在环境变量 "
                         "OFFICIAL_<NAME> 里（如 OFFICIAL_DEEPSEEK）")
    ap.add_argument("--focus", choices=["signature", "meter", "leak", "tier", "peer"],
                    help="只跑指定的一组检查，把全部预算花在最有价值的那项上。"
                         "signature = 签名校验+提示缓存（判断是否真 Claude）；"
                         "meter = 计量放大；leak = 上游字段扫描")
    ap.add_argument("--low-quota", action="store_true",
                    help="低配额模式：只跑最高信噪比的几项，整场压到约 8 个请求。"
                         "试用 key 几十次就作废时用这个，多跑几轮比一次跑死更划算。"
                         "注意：会强制 --limit 1 --deep-limit 1，并冻结预算在 12")
    ap.add_argument("--max-requests", type=int, default=0, metavar="N",
                    help="本次最多发多少请求（0=不限）。试用 key 几十次就作废时，"
                         "用它给检测设个上限，到点主动停并照常出报告")
    ap.add_argument("--max-rpm", type=int, default=0, metavar="N",
                    help="每分钟最多请求数（0=不限）。设了它就进入严格节流："
                         "所有请求串行排队，宁慢勿封，适合频率风控严格的站")
    ap.add_argument("--delay", type=float, default=0.0, metavar="SEC",
                    help="全局最小请求间隔（秒）。对频率风控严格的站设 0.5 能少踩 401")
    ap.add_argument("--time-budget", metavar="DUR", default=None,
                    help="总时间预算，如 600 或 10m；超时会自动收缩深度检查范围")
    ap.add_argument("--deep-limit", type=int, default=0,
                    help="深度检查只做前 N 个模型；0=全部（默认）。大目录会明显变慢")
    ap.add_argument("--thresholds", metavar="JSON_OR_FILE",
                    help='覆盖判定阈值，JSON 字符串或文件路径，如 {"alias_similarity":0.95}')
    ap.add_argument("--baseline-save", metavar="PATH", help="把本次指标写入基线文件（可选）")
    ap.add_argument("--baseline-compare", metavar="PATH", help="与历史基线比较并输出差异")
    ap.add_argument("--detect-base", action="store_true",
                    help="给域名就自动探测正确的 API 根路径（如 openrouter.ai → /api）")
    ap.add_argument("--models", help="只测这些模型，逗号分隔")
    ap.add_argument("--limit", type=int, default=8, help="最多测多少个模型（默认 8）")
    ap.add_argument("--quick", action="store_true", help="快速模式：只跑计量+泄漏+流式")
    ap.add_argument("--full", action="store_true", help="全量模式（含签名/缓存/形态）")
    ap.add_argument("--out", help="写出 Markdown 报告（已脱敏）")
    ap.add_argument("--json", dest="json_out", help="写出 JSON 结果（已脱敏）")
    ap.add_argument("--timeout", type=int, default=150, help="单请求超时秒数")
    ap.add_argument("--retries", type=int, default=2,
                    help="网络层错误的重试次数（4xx/5xx 不重试），默认 2")
    ap.add_argument("--jobs", type=int, default=2,
                    help="并发探测数，默认 2。调大更快，但很多站点会回 429 限流")
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--ascii", action="store_true",
                    help="纯 ASCII 输出（老式 GBK 控制台 / 日志系统用）")
    ap.add_argument("--version", action="version", version=f"relay_probe {VERSION}")
    ap.add_argument('--samples', type=int, choices=range(1,201), metavar='1..200', help='每型号身份采样目标，不提高总请求预算')
    args = ap.parse_args()
    if args.max_requests < 0 or (args.max_requests and (args.compare or args.detect_base)) or (args.compare and (args.low_quota or args.focus)):
        ap.error('compare/detect-base 不支持请求限额；请分站单独检测')

    set_ascii_mode(args.ascii or (os.environ.get("RELAY_ASCII") == "1"))
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:
        # 冻结版可执行文件里 stdout 可能不支持 reconfigure，忽略即可
        pass

    base = args.base.strip()
    if not re.match(r"^https?://", base):
        out("✗ --base 必须以 http:// 或 https:// 开头")
        return 3
    SecretBox.add(base)

    key = read_key(args)
    if not key:
        out("✗ 没有拿到 API Key。")
        out("  请用环境变量：  set RELAY_KEY=sk-xxx   (Windows)  /  export RELAY_KEY=sk-xxx  (bash)")
        out("  或用管道：      echo sk-xxx | python relay_probe.py --base ... --key-stdin")
        out("  或用文件：      python relay_probe.py --base ... --key-file ./key.txt")
        out("  出于隐私考虑，本工具不接受 --key 命令行参数。")
        return 3
    SecretBox.add(key)

    out(f"relay_probe v{VERSION}")
    out(f"目标：<REDACTED>    Key：sk-<REDACTED>（{len(key)} 字符，仅内存持有）")

    budget_sec = None
    if args.time_budget:
        tb = str(args.time_budget).strip().lower()
        try:
            budget_sec = int(tb[:-1]) * 60 if tb.endswith("m") else int(tb)
        except ValueError:
            budget_sec = None
    if args.deep_limit:
        os.environ["RELAY_DEEP_LIMIT"] = str(args.deep_limit)
    if args.thresholds:
        os.environ["RELAY_THRESHOLDS"] = args.thresholds

    if args.detect_base:
        detected, trace = detect_base(base, key, timeout=min(20, args.timeout))
        out("\n[0] 自动探测 API 根路径")
        for t in trace[:8]:
            st = t.get("status")
            mark = "✓" if t.get("models") else ("✗" if st and st != 200 else "·")
            out(f"    {mark} {t['candidate']}{t['path']}  -> {st}"
                + (f" ({t['models']} 个模型)" if t.get("models") else ""))
        if detected:
            if detected != base:
                out(f"    ⚠ 你给的 {base} 不可用，改用探测到的 {detected}")
                SecretBox.add(base)
                base = detected
            else:
                out(f"    ✓ 与给定地址一致：{base}")
        else:
            out("    ✗ 所有候选路径都不可用，沿用给定地址")
        out("")

    delay = float(os.environ.get("RELAY_DELAY", "0") or 0) or args.delay
    # 阶段计划：跑哪些、采样几次、预算多少 —— CLI 与 MCP 共用同一份
    plan = build_plan("full" if args.full else "quick",
                      focus=args.focus, low_quota=args.low_quota)
    set_samples(plan, args.samples)
    if args.focus == "signature":
        args.full = True
    if plan["limit"]:
        args.limit = plan["limit"]
        args.deep_limit = 1
    if plan["max_requests"] and not args.max_requests:
        args.max_requests = plan["max_requests"]
    out(f"   阶段计划：{describe(plan)}")

    if args.max_rpm > 0 and args.jobs > 1:
        # --max-rpm 只约束"开始时间"，管不住"同时在途"。
        # 对风控严格的站，并发本身就会被封，所以直接降到单线程。
        out(f"   --max-rpm 已设置：并发从 {args.jobs} 降到 1（串行更安全）")
        args.jobs = 1
    if args.low_quota:
        # 一次只测一个模型，预算默认 12，深度检查收敛
        args.limit = 1 if args.limit > 1 else args.limit
        args.deep_limit = 1
        if not args.max_requests:
            args.max_requests = 12
    if args.compare:                                    # --compare 分流
        import rp_compare
        model = (args.models.split(",")[0].strip() if args.models else "")
        if not model:
            out("✗ --compare 需要 --models 指定要比较的模型")
            return 3
        target = (args.label or "target", base, key, model)
        peers = []
        for spec in (args.peer or []):
            if "=" not in spec:
                continue
            nm, url = spec.split("=", 1)
            nm = nm.strip()
            pmodel = model
            if "#" in url:                  # name=url#model 覆盖该站的模型名
                url, pmodel = url.split("#", 1)
                pmodel = pmodel.strip() or model
            pk = os.environ.get("PEER_" + nm.upper().replace("-", "_"))
            if pk:
                peers.append((nm, url.strip(), pk, pmodel))
        if not peers:
            out("✗ --compare 至少需要一个 --peer（key 放 PEER_<NAME>）")
            return 3
        out(f"对比 {len(peers) + 1} 个站点，模型 `{model}` ……")
        data = rp_compare.run_compare(target, peers)
        md = rp_compare.render(data["rows"])
        out("\n" + md)
        if args.out:
            with open(args.out, "w", encoding="utf-8") as fh:
                fh.write(SecretBox.scrub(md))
            out(f"\n报告已写入：{args.out}（已脱敏）")
        if args.json_out:
            with open(args.json_out, "w", encoding="utf-8") as fh:
                fh.write(SecretBox.scrub(json.dumps(data, ensure_ascii=False,
                                                    indent=2, default=str)))
            out(f"JSON 已写入：{args.json_out}（已脱敏）")
        return 0
    http = Http(base, key, timeout=args.timeout, retries=args.retries,
                min_interval=delay, max_rpm=args.max_rpm,
                max_requests=args.max_requests)
    if delay > 0:
        out(f"请求间隔：{delay} 秒")
    p = Probe(http, [], args.limit, args.verbose, full=args.full, jobs=args.jobs)
    p.low_quota = bool(args.low_quota)
    p.focus = args.focus
    for spec in (args.peer or []):
        if "=" not in spec:
            continue
        name, url = spec.split("=", 1)
        key = os.environ.get("PEER_" + name.upper().replace("-", "_"))
        if key:
            p.peers[name.strip()] = (url.strip(), key)
    p.plan = plan
    if args.official:
        names = [x.strip().lower() for x in args.official.split(",") if x.strip()]
        p.official = names
        for nm in names:
            v = os.environ.get("OFFICIAL_" + nm.upper())
            if v:
                p.official_keys[nm] = v
    if budget_sec:
        p.deadline = time.time() + budget_sec
        p.budget_total = budget_sec
        out(f"时间预算：{budget_sec} 秒，超出会自动收缩深度检查范围")
    t0 = time.time()

    ids = p.s1_models()
    catalog_ok = bool(ids)
    discovered = list(ids)
    if args.models:
        want = [x.strip() for x in args.models.split(",") if x.strip()]
        ids = [i for i in ids if i in want] or want
    p._all_ids = list(ids)        # 保留完整目录，家族筛选要用它
    select_models(p, ids if catalog_ok else [], args.limit)

    result = {"version": VERSION, "catalog_models": discovered, "models": p.models,
              "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S")}

    result["protocol"] = None
    try:
        if not catalog_ok or not p.models:
            raise RelayDown('无可测型号', ['目录不可用、为空或未匹配'])
        result["protocol"] = p.s2_protocol()
    except RelayDown as e:
        p.add("fail", "RELAY_DOWN", e.reason + "：" + "；".join(e.errors[:3]))
        out("\n" + "!" * 70)
        out(f"✗ 中转站整体不可用：{e.reason}")
        for line in e.errors[:3]:
            out(f"    · {line}")
        out("  继续跑下去只会把每个请求都拖到超时，已中止。")
        out("!" * 70)
        result["skipped"] = dict(p.skipped)
        result["findings"] = p.findings
        result["score"] = p.score()
        result["assessment"] = p.assessment()
        # 即使整站不可用，也把"为什么没测成"写成报告
        if args.out:
            try:
                md = SecretBox.scrub(render_markdown(result))
                with open(args.out, "w", encoding="utf-8") as fh:
                    fh.write(md)
                out(f"\n报告已写入：{args.out}（已脱敏）")
            except Exception as e:
                out(f"报告写出失败：{type(e).__name__}: {e}")
        if args.json_out:
            try:
                body = _json_body(result)
                with open(args.json_out, "w", encoding="utf-8") as fh:
                    fh.write(SecretBox.scrub(json.dumps(body, ensure_ascii=False, indent=2)))
                out(f"JSON 已写入：{args.json_out}（已脱敏）")
            except Exception as e:
                out(f"JSON 写出失败：{type(e).__name__}: {e}")
        out(f"结论：{result['score']['label']}")
        return 2

    # 任何阶段抛 RelayDown（鉴权/熔断）都只表示"别再发请求"，不等于"没有结果"。
    # 这里统一兜底：记进 skipped，保留已完成的部分，照常出报告。
    def run(stage_fn, label):
        try:
            return stage_fn()
        except RelayDown as e:
            p.interrupted = True
            p.skip(label, e.reason)
            return {}
        except Cancelled:
            raise
        except Exception as e:        # 意外异常也不能吞掉整份报告
            p.skip(label, f"未预期异常：{type(e).__name__}: {e}")
            return {}

    execute(p, result, run, full=args.full)

    p.relative_judgement()          # 站内相对异常也要进 findings，得在取 findings 之前算
    result["skipped"] = dict(p.skipped)
    result["findings"] = p.findings
    result["score"] = p.score()
    result["assessment"] = p.assessment()

    out("\n" + "=" * 70)
    sc = result["score"]
    shown = "—" if not sc.get("hard_evidence") and sc.get("verdict") == "unavailable" \
        else sc.get("score")
    out(f"结论：{sc['label']}   带标记样本数 {shown}")
    from rp_evidence import evidence_lines
    for line in evidence_lines(result["assessment"]):
        out(line)
    hard = result["score"]["hard_evidence"]
    if hard:
        out("\n硬证据（可直接作为掺水判定）：")
        for f in hard:
            out(f"  · [{f['code']}] {f['model']}: {f['detail']}")
    out(f"\n耗时 {round(time.time() - t0, 1)}s")

    if args.baseline_save or args.baseline_compare:
        bp = baseline_payload(p, result, base)
        if args.baseline_compare:
            out("\n与历史基线对比：")
            for line in compare_baseline(args.baseline_compare, bp):
                out("  · " + line)
        if args.baseline_save:
            save_baseline(args.baseline_save, bp)
            out(f"\n基线已写入：{args.baseline_save}（只含站点指纹与指标，不含地址和 Key）")

    if args.out:
        md = SecretBox.scrub(render_markdown(result))
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(md)
        out(f"\n报告已写入：{args.out}（已脱敏）")
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as f:
            f.write(SecretBox.scrub(json.dumps(_json_body(result),
                                               ensure_ascii=False, indent=2)))
        out(f"JSON 已写入：{args.json_out}（已脱敏）")

    out("\n提醒：本次运行未保存 base_url 与 API Key；进程退出后即从内存消失。")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        out("\n已中断。")
        sys.exit(130)


