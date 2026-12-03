"""Evidence from one fixed series of inference samples. Never estimates backend identity."""
import re
from collections import Counter


def counter(n):
    return type(n) is int and n >= 0


def input_count(u):
    if not isinstance(u, dict):
        return None
    if 'prompt_tokens' in u:  # cached tokens are a subset on Chat Completions
        n = u['prompt_tokens']
        return n if counter(n) else None
    parts = [u.get('input_tokens'), u.get('cache_creation_input_tokens', 0),
             u.get('cache_read_input_tokens', 0)]
    return sum(parts) if all(map(counter, parts)) else None


def has_output(b):
    if not isinstance(b, dict) or 'error' in b:
        return False
    def blocks(content):
        return isinstance(content, list) and any(isinstance(v, dict) and (
            v.get('type') in ('text', 'thinking') and isinstance(v.get(v['type']), str)
            and v[v['type']].strip() or v.get('type') == 'tool_use' and v.get('name')) for v in content)
    if blocks(b.get('content')):
        return True
    choices = b.get('choices')
    for ch in choices if isinstance(choices, list) else []:
        m = ch.get('message') if isinstance(ch, dict) else None
        if not isinstance(m, dict) or m.get('role', 'assistant') != 'assistant':
            continue
        c = m.get('content')
        if isinstance(c, str) and c.strip() or blocks(c):
            return True
        if isinstance(m.get('tool_calls'), list) and any(isinstance(t, dict) and
                isinstance(t.get('function'), dict) and t['function'].get('name') for t in m['tool_calls']):
            return True
    return False


def id_relation(requested, returned):
    if not isinstance(returned, str) or not returned.strip():
        return 'missing'
    if requested == returned:
        return 'exact'
    if re.fullmatch(re.escape(requested) + r'-(?:\d{4}-\d{2}-\d{2}|\d{8})', returned):
        return 'snapshot_syntax'  # compatible spelling, NOT a verified alias
    return 'unexplained'


def summarize_samples(samples):
    rows = samples['observations']
    valid = [r for r in rows if r['valid']]
    ids = Counter(r['id_relation'] for r in valid)
    seen = len(valid) - ids['missing']
    k = sum(r['id_relation'] == 'unexplained' or bool(r['protocol_paths']) for r in valid)
    return {**samples, 'attempted': len(rows), 'valid': len(valid), 'invalid': len(rows)-len(valid),
            'skipped': samples['planned'] - len(rows), 'comparable_ids': seen,
            'id_mismatches': ids['unexplained'], 'id_mismatch_fraction': ids['unexplained']/seen if seen else None,
            'returned_model_counts': dict(Counter(r['returned_model'] for r in valid if r['id_relation'] != 'missing')),
            'protocol_marked': sum(bool(r['protocol_paths']) for r in valid),
            'marked': k, 'marker_fraction': k/len(valid) if valid else None}


METER_ALERTS = set('CACHE_AND_METER_BROKEN METER_FAKE METER_ABSURD METER_OFFICIAL_MISMATCH USAGE_ARITHMETIC_BROKEN MAX_TOKENS_IGNORED'.split())
METER_REVIEW = set('METER_NONMONOTONIC METER_SLOW_GROWTH CACHE_INCONSISTENT OUTPUT_INFLATED METER_INFLATED TOKENIZER_BILLING_ANOMALY METER_SIZE_ANOMALY METER_UNSTABLE METER_NONMONOTONIC_FLAKY METER_NOISY PREFIX_INJECTED OFFICIAL_TOKENIZER_MISMATCH OFFICIAL_TOKENIZER_ANOMALY'.split())


def meter_summary(findings, identity, models, meter_rows, meter_math):
    result = {}
    for model in models:
        observations = identity.get(model, {}).get('observations', [])
        math = Counter(r.get('usage_math') for r in observations if r['valid'])
        math.update(meter_math.get(model, []))
        codes = {f['code'] for f in findings if f['model'] == model}
        if math[False]:
            codes.add('USAGE_ARITHMETIC_BROKEN')
        if any(f['model'] == model and f['code'] == 'TOKEN_OVERHEAD' and f['level'] == 'warn' for f in findings):
            overhead = {'TOKEN_OVERHEAD'}
        else:
            overhead = set()
        alerted = codes & METER_ALERTS
        checked = codes & {'TOKEN_ACCOUNTING_OK'} or math[True] or meter_rows.get(model, 0) >= 2
        status = 'anomaly' if alerted else 'review' if (codes & METER_REVIEW or overhead) else 'no_anomaly_observed' if checked else 'unknown'
        result[model] = {'status': status, 'arithmetic_ok': math[True], 'arithmetic_failed': math[False],
                         'arithmetic_unknown': math[None], 'input_measurements': meter_rows.get(model, 0),
                         'codes': sorted(codes & (METER_ALERTS | METER_REVIEW | overhead | {'TOKEN_ACCOUNTING_OK'}))}
    statuses = {v['status'] for v in result.values()}
    status = next((s for s in ('anomaly','review','unknown','no_anomaly_observed') if s in statuses), 'unknown')
    return {'status': status, 'by_model': result, 'invoice_verified': False}


def evidence_lines(assessment, en=False):
    if not assessment:
        return []
    lines = ['### Observed samples (not a substitution rate)' if en else '### 样本实测（不是后端替换率）', '']
    for m, v in assessment.get('identity', {}).items():
        pct = f"{v['marker_fraction']:.1%}" if v.get('marker_fraction') is not None else '—'
        lines.append((f"- `{m}`: {v['marked']}/{v['valid']} marked/valid ({pct}); ID mismatches "
                      f"{v['id_mismatches']}/{v['comparable_ids']}; protocol markers {v['protocol_marked']}; "
                      f"invalid {v['invalid']}, skipped {v['skipped']}.") if en else
                     (f"- `{m}`：{v['valid']} 个有效响应中 {v['marked']} 个有标记（{pct}）；可比较的 {v['comparable_ids']} 个自报型号响应中 "
                      f"{v['id_mismatches']} 个未解释的不一致；{v['protocol_marked']} 个响应有协议标记。"
                      f"无效 {v['invalid']}，未采 {v['skipped']}。"))
    meter = assessment.get('metering', {})
    lines.append(('Token metering (not invoice verification): ' if en else 'Token 计量（非账单核验）：') + meter.get('status','unknown'))
    for m, v in meter.get('by_model', {}).items():
        detail = ('usage arithmetic: pass/fail/unknown' if en else 'usage 算术：通过/异常/未知')
        counts = '/'.join(str(v.get(k,0)) for k in ('arithmetic_ok','arithmetic_failed','arithmetic_unknown'))
        lines.append(f"- `{m}`: {v['status']}；{detail} = {counts}；{', '.join(v['codes']) or '—'}")
    return lines + ['']
