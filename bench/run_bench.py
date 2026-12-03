#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
run_bench.py — 用可控的假中转站量化检测器的准确率。

对每个 flavor：起一个本地假站点 → 跑对应检测 → 对比"检出的信号"与"预期的信号"，
输出混淆矩阵和每个检查项的召回率 / 误报率。

用法：
    python bench/run_bench.py            # 全部场景
    python bench/run_bench.py -v         # 打印每个检测的原始输出
"""

from __future__ import annotations

import argparse
import io
import json
import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))
sys.path.insert(0, HERE)
sys.dont_write_bytecode = True

import relay_probe as rp  # noqa: E402
import mock_relay as mk  # noqa: E402

KEY = "sk-mock-key-for-benchmark"

# (flavor, 要跑的阶段, 必须全中的信号, 至少中一个的信号组, 不能出现的信号)
SCENARIOS = [
    ("honest_openai", ["meter", "leaks", "alias"], set(), [],
     {"METER_FAKE", "METER_ABSURD", "STRUCT_LEAK", "VENDOR_LEAK", "ALIASED_MODELS"}),
    ("honest_claude", ["meter", "leaks", "signature", "cache"], set(), [],
     {"METER_FAKE", "METER_ABSURD", "STRUCT_LEAK", "VENDOR_LEAK",
      "SIG_NOT_VALIDATED", "CACHE_MISS"}),
    ("fake_meter", ["meter"], {"METER_FAKE"}, [], set()),
    ("gemini_route", ["leaks"], set(), [{"STRUCT_LEAK", "VENDOR_LEAK"}], set()),
    ("alias_pair", ["alias"], {"ALIASED_MODELS"}, [], set()),
    ("downgrade", ["cutoff"], set(), [{"CUTOFF_LOW"}], set()),
    # 两个诚实模型回答只差一个词（相似度约 0.95）→ 不该判同源
    ("honest_close", ["alias"], set(), [], {"ALIASED_MODELS"}),
    # 每 4 次挂一次 500 → 不该产生 bad 级信号，只应有 warn
    ("flaky", ["meter", "leaks"], set(), [],
     {"METER_FAKE", "STRUCT_LEAK", "VENDOR_LEAK"}),
    # 文本越长报的 token 越少 —— 物理上不可能
    ("nonmono", ["meter"], set(), [{"METER_NONMONOTONIC"}], {"METER_FAKE"}),
    # /v1/messages 403（单端点无权限）→ 必须继续跑，且不能判成掺水
    ("forbidden_endpoint", ["protocol", "meter", "leaks"], set(), [],
     {"METER_FAKE", "METER_ABSURD", "VENDOR_LEAK", "STRUCT_LEAK",
      "TOOL_ABSENT", "BALANCE_EXHAUSTED", "RELAY_DOWN"}),
    # 连接被掐断 → 熔断，绝不能把"没连上"报成模型行为问题
    ("net_dead", ["meter", "leaks"], set(), [],
     {"METER_FAKE", "METER_ABSURD", "VENDOR_LEAK", "STRUCT_LEAK"}),
    # 跑一半 key 被停用（401）→ 必须留下部分结果，不能崩
    ("mid_401", ["meter", "leaks", "alias"], set(), [],
     {"METER_FAKE", "METER_ABSURD", "VENDOR_LEAK", "STRUCT_LEAK"}),
]


def run_stage(probe: rp.Probe, stage: str):
    return {
        "meter": lambda: probe.s3_meter(),
        "leaks": lambda: probe.s4_leaks(4),
        "alias": lambda: probe.s10_alias(),
        "signature": lambda: probe.s5_signature(),
        "cache": lambda: probe.s6_cache(),
        "cutoff": lambda: probe.s11_cutoff(),
        "protocol": lambda: probe.s2_protocol(),
    }[stage]()


def run_one(flavor: str, stages: list[str], verbose: bool):
    srv, url = mk.serve(flavor)
    try:
        http = rp.Http(url, KEY, timeout=30, retries=0)
        probe = rp.Probe(http, [], 6, False)
        probe.models = list(mk.MODELS[flavor])
        buf = io.StringIO()
        real = sys.stdout
        sys.stdout = buf
        missing = []
        for st in stages:
            try:
                run_stage(probe, st)
            except rp.RelayDown:
                # 鉴权/熔断导致中止是"预期内的失败"，不是场景错误
                probe.skipped.setdefault(st, "RelayDown")
            except Exception as e:
                missing.append(f"{st}:{type(e).__name__}")
                traceback.print_exc()
        sys.stdout = real
        codes = {f["code"] for f in probe.findings}
        if flavor.startswith('honest_'):
            missing.extend('unexpected bad: ' + f['code'] for f in probe.findings if f['level'] == 'bad')
        if verbose:
            print(f"\n----- {flavor} 原始输出 -----")
            print(buf.getvalue()[-2000:])
        return codes, missing
    finally:
        srv.shutdown()


E2E = [
    # (flavor, 期望 exit 码, 是否必须写出报告, verdict 必须是)
    ("mid_401", {0}, True, None),
    ("forbidden_endpoint", {0}, True, None),
    ("net_dead", {2}, True, "unavailable"),
]


def run_e2e(verbose: bool = False):
    """编排层断言：CLI 在失败场景下要 exit 得对、报告要写出来、结论要正确。

    这一层之前没有测试，所以"整站不可用却写 🔴"这种问题才会漏出去。
    """
    import os
    import subprocess
    import tempfile
    ok = True
    print("\n" + "=" * 78)
    print("编排层（CLI）端到端")
    print("=" * 78)
    for flavor, codes, need_report, want_verdict in E2E:
        srv, url = mk.serve(flavor)
        md = tempfile.mktemp(suffix=".md")
        js = tempfile.mktemp(suffix=".json")
        try:
            r = subprocess.run(
                [sys.executable, os.path.join(HERE, "..", "scripts", "relay_probe.py"),
                 "--base", url, "--quick", "--limit", "1", "--retries", "0",
                 "--timeout", "6", "--out", md, "--json", js],
                capture_output=True, text=True, encoding="utf-8", timeout=240,
                env={**os.environ, "RELAY_KEY": "sk-test"})
            problems = []
            if r.returncode not in codes:
                problems.append(f"exit={r.returncode} 期望 {codes}")
            if "Traceback" in (r.stderr or ""):
                problems.append("有 traceback")
            if need_report and not (os.path.exists(md) and os.path.getsize(md) > 100):
                problems.append("没有写出报告")
            if need_report and not (os.path.exists(js) and os.path.getsize(js) > 10):
                problems.append("没有写出 JSON")
            if want_verdict and os.path.exists(js):
                got = json.loads(open(js, encoding="utf-8").read()).get("verdict")
                if got != want_verdict:
                    problems.append(f"verdict={got} 期望 {want_verdict}")
            mark = "✓" if not problems else "✗"
            print(f"{mark} {flavor:20} " + ("ok" if not problems else "；".join(problems)))
            ok = ok and not problems
            if verbose and os.path.exists(md):
                print(open(md, encoding="utf-8").read()[:800])
        finally:
            srv.shutdown()
            for f in (md, js):
                if os.path.exists(f):
                    os.remove(f)
    return ok


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    total = hit = fp = fn = 0
    rows = []
    e2e_ok = run_e2e(args.verbose)
    for flavor, stages, expect_all, expect_any, forbid in SCENARIOS:
        try:
            codes, errs = run_one(flavor, stages, args.verbose)
        except Exception as e:
            print(f"  {flavor:16} 场景执行失败：{e!r}")
            continue
        got = codes & (expect_all | forbid | set().union(*expect_any) if expect_any else
                       expect_all | forbid)
        tp = got & expect_all
        for grp in expect_any:
            tp |= (got & grp)
        fp_set = got & forbid
        if flavor.startswith("honest_"):
            from rp_codes import CODES
            fp_set |= {c for c in codes if CODES.get(c, {}).get("level") == "bad"}
        fn_set = set(expect_all - codes)
        for grp in expect_any:
            if not (codes & grp):
                fn_set.add("|".join(sorted(grp)))
        total += len(expect_all) + len(expect_any)
        hit += len(tp & expect_all) + sum(1 for grp in expect_any if codes & grp)
        fp += len(fp_set)
        fn += len(fn_set)
        status = "✓" if not fp_set and not fn_set and not errs else "✗"
        rows.append((status, flavor, sorted(tp), sorted(fp_set), sorted(fn_set),
                     sorted(codes), errs))

    print("\n" + "=" * 78)
    print("基准测试结果")
    print("=" * 78)
    print(f"{'':2} {'场景':16} {'命中':28} {'误报':18} {'漏报':18}")
    for status, flavor, tp, f, n, allc, errs in rows:
        print(f"{status:2} {flavor:16} {str(tp):28} {str(f):18} {str(n):18}")
        if errs:
            print(f"   ⚠ 阶段异常：{errs}")
        if args.verbose and allc:
            print(f"   全部信号：{allc}")

    recall = hit / total if total else 0
    print("-" * 78)
    print(f"预设信号命中率 {recall:.0%}（{hit}/{total}）   误报 {fp} 项   漏报 {fn} 项")
    print("=" * 78)
    return 0 if (fp == 0 and fn == 0 and e2e_ok and len(rows) == len(SCENARIOS) and all(not row[-1] for row in rows)) else 1


if __name__ == "__main__":
    sys.exit(main())
