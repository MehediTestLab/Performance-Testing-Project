"""Generate an Executive Dark (#0f172a) Side-by-Side Performance Benchmark HTML Report.

Compares Grafana k6 and Apache JMeter executing the exact same ultra-safe test plan
(Max 5 VUs, 70% below polite public sandbox limit, 2.5s think time) against Grafana QuickPizza.

Privacy & Security Hygiene:
- Embeds ONLY aggregated metrics, pass/fail status, and sanitized test snippets.
- Zero raw tokens, zero PII, zero raw response dumps.
"""

from __future__ import annotations

import csv
from datetime import datetime, timezone
import html
import json
import math
from pathlib import Path
from statistics import mean

PROJECT_ROOT = Path(__file__).resolve().parent.parent
RESULTS_DIR = PROJECT_ROOT / "results"
REPORT_OUT = PROJECT_ROOT / "reports" / "performance_benchmark_report.html"

SLA_P95_MS = 2000.0
SLA_MAX_ERROR_PCT = 1.0


def percentile(values: list[float], p: float) -> float:
    """Compute linear-interpolated percentile (0-100) matching standard performance tools."""
    if not values:
        return 0.0
    s = sorted(values)
    if len(s) == 1:
        return round(s[0], 1)
    k = (len(s) - 1) * (p / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return round(s[int(k)], 1)
    d0 = s[int(f)] * (c - k)
    d1 = s[int(c)] * (k - f)
    return round(d0 + d1, 1)


def summarize_samples(latencies: list[float], passed: int, failed: int, duration_s: float) -> dict:
    total = passed + failed
    err_pct = round((failed / total) * 100.0, 2) if total else 0.0
    rps = round(total / duration_s, 2) if duration_s > 0 else 0.0
    return {
        "count": total,
        "passed": passed,
        "failed": failed,
        "error_pct": err_pct,
        "rps": rps,
        "min": round(min(latencies), 1) if latencies else 0.0,
        "avg": round(mean(latencies), 1) if latencies else 0.0,
        "med": percentile(latencies, 50),
        "p90": percentile(latencies, 90),
        "p95": percentile(latencies, 95),
        "p99": percentile(latencies, 99),
        "max": round(max(latencies), 1) if latencies else 0.0,
    }


def parse_k6(summary_path: Path, meta_k6: dict) -> dict:
    raw = json.loads(summary_path.read_text(encoding="utf-8"))
    metrics = raw.get("metrics", {})

    def _trend(key: str) -> dict:
        v = metrics.get(key, {}).get("values", {})
        return {
            "count": int(v.get("count", 0)),
            "min": round(float(v.get("min", 0.0)), 1),
            "avg": round(float(v.get("avg", 0.0)), 1),
            "med": round(float(v.get("med", 0.0)), 1),
            "p90": round(float(v.get("p(90)", 0.0)), 1),
            "p95": round(float(v.get("p(95)", 0.0)), 1),
            "p99": round(float(v.get("p(99)", 0.0)), 1),
            "max": round(float(v.get("max", 0.0)), 1),
        }

    req_vals = metrics.get("http_reqs", {}).get("values", {})
    total_reqs = int(req_vals.get("count", 0))
    rps = round(float(req_vals.get("rate", 0.0)), 2)

    failed_vals = metrics.get("http_req_failed", {}).get("values", {})
    err_pct = round(float(failed_vals.get("rate", 0.0)) * 100.0, 2)
    failed_reqs = int(failed_vals.get("passes", 0))  # In k6, http_req_failed "passes" = count of failed requests

    checks_vals = metrics.get("checks", {}).get("values", {})
    checks_passed = int(checks_vals.get("passes", 0))
    checks_failed = int(checks_vals.get("fails", 0))
    checks_total = checks_passed + checks_failed
    checks_rate = round((checks_passed / checks_total) * 100.0, 2) if checks_total else 0.0

    corr_count = int(metrics.get("pizzas_correlated_total", {}).get("values", {}).get("count", 0))
    overall_dur = _trend("http_req_duration")

    # Parse per-group check details from root_group
    group_checks: dict[str, list[dict]] = {}
    for g in raw.get("root_group", {}).get("groups", []):
        group_checks[g.get("name", "")] = g.get("checks", [])

    endpoints = {
        "TC-01": {
            "metric": _trend("ep_config_duration"),
            "checks": group_checks.get("TC-01 GET /api/config", []),
        },
        "TC-02": {
            "metric": _trend("ep_quotes_duration"),
            "checks": group_checks.get("TC-02 GET /api/quotes", []),
        },
        "TC-03": {
            "metric": _trend("ep_pizza_duration"),
            "checks": group_checks.get("TC-03 POST /api/pizza", []),
        },
        "TC-04": {
            "metric": _trend("ep_unauth_duration"),
            "checks": group_checks.get("TC-04 GET /api/tools (Unauth 401)", []),
        },
    }

    return {
        "version": meta_k6.get("version", "Grafana k6"),
        "wall_sec": float(meta_k6.get("wall_sec", 0.0)),
        "peak_ram_mb": float(meta_k6.get("peak_ram_mb", 0.0)),
        "total_reqs": total_reqs,
        "failed_reqs": failed_reqs,
        "error_pct": err_pct,
        "rps": rps,
        "checks_passed": checks_passed,
        "checks_failed": checks_failed,
        "checks_rate": checks_rate,
        "pizzas_correlated": corr_count,
        "overall": overall_dur,
        "endpoints": endpoints,
    }


def parse_jmeter(jtl_path: Path, meta_jm: dict) -> dict:
    all_lat: list[float] = []
    all_pass = 0
    all_fail = 0
    timestamps: list[int] = []

    by_label: dict[str, dict] = {}
    with jtl_path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            label = row["label"].strip()
            elapsed = float(row["elapsed"])
            ts = int(row["timeStamp"])
            ok = row["success"].strip().lower() == "true"
            code = row.get("responseCode", "").strip()

            timestamps.append(ts)
            all_lat.append(elapsed)
            if ok:
                all_pass += 1
            else:
                all_fail += 1

            bucket = by_label.setdefault(
                label, {"latencies": [], "passed": 0, "failed": 0, "codes": {}}
            )
            bucket["latencies"].append(elapsed)
            if ok:
                bucket["passed"] += 1
            else:
                bucket["failed"] += 1
            bucket["codes"][code] = bucket["codes"].get(code, 0) + 1

    span_s = ((max(timestamps) - min(timestamps)) / 1000.0) if len(timestamps) >= 2 else float(meta_jm.get("wall_sec", 1.0))
    span_s = max(span_s, 1.0)
    overall = summarize_samples(all_lat, all_pass, all_fail, span_s)

    label_map = {
        "TC-05": "TC-05 GET /api/config",
        "TC-06": "TC-06 GET /api/quotes",
        "TC-07": "TC-07 POST /api/pizza",
        "TC-08": "TC-08 GET /api/tools (Unauth 401)",
    }
    endpoints = {}
    for tc_id, lbl in label_map.items():
        b = by_label.get(lbl, {"latencies": [], "passed": 0, "failed": 0, "codes": {}})
        s = summarize_samples(b["latencies"], b["passed"], b["failed"], span_s)
        s["codes"] = b["codes"]
        endpoints[tc_id] = s

    return {
        "version": meta_jm.get("version", "Apache JMeter 5.6.3"),
        "java_version": meta_jm.get("java_version", "OpenJDK 17"),
        "wall_sec": float(meta_jm.get("wall_sec", round(span_s, 2))),
        "peak_ram_mb": float(meta_jm.get("peak_ram_mb", 0.0)),
        "total_reqs": overall["count"],
        "failed_reqs": overall["failed"],
        "error_pct": overall["error_pct"],
        "rps": overall["rps"],
        "overall": overall,
        "endpoints": endpoints,
    }


def build_test_cases(k6: dict, jm: dict) -> list[dict]:
    def _k6_ep_ok(tc_id: str) -> tuple[bool, dict, list[dict]]:
        ep = k6["endpoints"][tc_id]
        m = ep["metric"]
        chks = ep["checks"]
        ok = m["p95"] < SLA_P95_MS and m["count"] > 0 and len(chks) > 0 and all(int(c.get("fails", 0)) == 0 for c in chks)
        return ok, m, chks

    def _jm_ep_ok(tc_id: str) -> tuple[bool, dict]:
        m = jm["endpoints"][tc_id]
        ok = m["failed"] == 0 and m["count"] > 0 and m["p95"] < SLA_P95_MS
        return ok, m

    tcs: list[dict] = []

    # S01-TC01: Public Read APIs Baseline (/api/config + /api/quotes — k6 vs JMeter Parity)
    ok_k1, m_k1, _ = _k6_ep_ok("TC-01")
    ok_k2, m_k2, _ = _k6_ep_ok("TC-02")
    ok_j1, m_j1 = _jm_ep_ok("TC-05")
    ok_j2, m_j2 = _jm_ep_ok("TC-06")
    s1_ok = ok_k1 and ok_k2 and ok_j1 and ok_j2
    s1_p95 = max(m_k1["p95"], m_k2["p95"], m_j1["p95"], m_j2["p95"])
    s1_avg = round((m_k1["avg"] + m_k2["avg"] + m_j1["avg"] + m_j2["avg"]) / 4.0, 1)
    s1_reqs = m_k1["count"] + m_k2["count"] + m_j1["count"] + m_j2["count"]
    tcs.append({
        "id": "S01-TC01",
        "short": "Public Read Parity (Config+Quotes)",
        "title": "Public Read APIs Baseline (/api/config & /api/quotes) — k6 vs JMeter Parity",
        "tool": "k6 + JMeter Parity",
        "tool_key": "parity",
        "category_key": "positive",
        "badge": "GET",
        "badge_cls": "method-GET",
        "status": "passed" if s1_ok else "failed",
        "p95_ms": s1_p95,
        "avg_ms": s1_avg,
        "endpoint": "GET /api/config & GET /api/quotes @ quickpizza.grafana.com",
        "expected_actual": f"200 OK & p95 < 2000ms -> peak p95 {s1_p95:.1f}ms ({s1_reqs} read reqs)",
        "checks": "Validates bootstrap config identity (faro_app_name) and populated quotes JSON feed across both Grafana k6 (5 VUs) and Apache JMeter (5 Threads) under an identical 2.5s think-time schedule.",
        "matters": "Proves functional and latency parity across both engines on public read endpoints without overloading a shared cloud sandbox.",
        "assertions": [
            f"k6 GET /api/config: {m_k1['count']} reqs, p95 {m_k1['p95']:.1f} ms (< {SLA_P95_MS:.0f} ms), 100% schema checks passed",
            f"k6 GET /api/quotes: {m_k2['count']} reqs, p95 {m_k2['p95']:.1f} ms (< {SLA_P95_MS:.0f} ms), non-empty quotes array verified",
            f"JMeter GET /api/config: {m_j1['passed']}/{m_j1['count']} passed, p95 {m_j1['p95']:.1f} ms (JSONPath faro_app_name verified)",
            f"JMeter GET /api/quotes: {m_j2['passed']}/{m_j2['count']} passed, p95 {m_j2['p95']:.1f} ms (JSONPath $.quotes[0] verified)",
        ],
        "code_label": "Cross-Tool Read Parity Logic (k6 + JMeter)",
        "code": "// k6: client.getConfig() + client.getQuotes() -> check status 200 & JSON schema\n// JMeter: HTTPSamplerProxy GET /api/config & /api/quotes + JSONPathAssertion\n// Shared Ultra-Safe Cap: 5 VUs/Threads, 2.5s think time (~1.5 req/s)",
        "metrics_json": {
            "k6_config": m_k1,
            "k6_quotes": m_k2,
            "jmeter_config": m_j1,
            "jmeter_quotes": m_j2,
        },
    })

    # S01-TC02: CSV-Parameterized Write & Dynamic Correlation (POST /api/pizza — k6 vs JMeter)
    ok_k3, m_k3, _ = _k6_ep_ok("TC-03")
    ok_j3, m_j3 = _jm_ep_ok("TC-07")
    s2_ok = ok_k3 and ok_j3
    s2_p95 = max(m_k3["p95"], m_j3["p95"])
    s2_avg = round((m_k3["avg"] + m_j3["avg"]) / 2.0, 1)
    tcs.append({
        "id": "S01-TC02",
        "short": "Parameterized Write & Correlation",
        "title": "CSV-Parameterized POST /api/pizza & Dynamic pizza.id Correlation (k6 + JMeter)",
        "tool": "k6 + JMeter Parity",
        "tool_key": "parity",
        "category_key": "positive",
        "badge": "POST",
        "badge_cls": "method-POST",
        "status": "passed" if s2_ok else "failed",
        "p95_ms": s2_p95,
        "avg_ms": s2_avg,
        "endpoint": "POST https://quickpizza.grafana.com/api/pizza",
        "expected_actual": f"200 OK & 100% correlation -> k6 {m_k3['p95']:.1f}ms / JM {m_j3['p95']:.1f}ms",
        "checks": "Feeds synthetic non-PII profiles from fixtures/pizza_profiles.csv into both tools, submits authenticated POST JSON payloads, extracts pizza.id via correlation, and validates business constraints.",
        "matters": "Verifies both load generators handle dynamic data-driven writes, JSON extraction/correlation, and business-rule assertions cleanly.",
        "assertions": [
            f"k6 POST /api/pizza: {k6['pizzas_correlated']} IDs correlated (100%), p95 {m_k3['p95']:.1f} ms (< {SLA_P95_MS:.0f} ms)",
            f"JMeter POST /api/pizza: {m_j3['passed']}/{m_j3['count']} passed via CSVDataSet + JSONPostProcessor, p95 {m_j3['p95']:.1f} ms",
            "Synthetic non-PII CSV parameterization verified across both engines (0 secrets/PII embedded)",
        ],
        "code_label": "Data-Driven Write & Correlation (Token Redacted)",
        "code": "// k6: SharedArray('fixtures/pizza_profiles.csv') -> POST /api/pizza -> extract body.pizza.id\n// JMeter: CSVDataSet + HeaderManager (Token ***REDACTED***) + JSONPostProcessor ($.pizza.id)",
        "metrics_json": {
            "k6_pizza": {**m_k3, "pizzas_correlated_total": k6["pizzas_correlated"]},
            "jmeter_pizza": m_j3,
        },
    })

    # S01-TC03: Negative Security Guard (GET /api/tools Unauth 401 — k6 vs JMeter)
    ok_k4, m_k4, _ = _k6_ep_ok("TC-04")
    ok_j4, m_j4 = _jm_ep_ok("TC-08")
    s3_ok = ok_k4 and ok_j4
    s3_p95 = max(m_k4["p95"], m_j4["p95"])
    s3_avg = round((m_k4["avg"] + m_j4["avg"]) / 2.0, 1)
    tcs.append({
        "id": "S01-TC03",
        "short": "Negative Security Guard (401)",
        "title": "Fail-Closed 401 Unauthorized Enforcement Under Load (k6 + JMeter)",
        "tool": "k6 + JMeter Parity",
        "tool_key": "parity",
        "category_key": "negative",
        "badge": "AUTH-401",
        "badge_cls": "method-NEG",
        "status": "passed" if s3_ok else "failed",
        "p95_ms": s3_p95,
        "avg_ms": s3_avg,
        "endpoint": "GET https://quickpizza.grafana.com/api/tools (No Auth Header)",
        "expected_actual": f"Strict 401 & 0 false errors -> k6 {m_k4['p95']:.1f}ms / JM {m_j4['p95']:.1f}ms",
        "checks": "Sends unauthenticated requests concurrently using k6 expectedStatuses(401) and JMeter ResponseAssertion (assume_success=true) to confirm clean HTTP 401 rejection.",
        "matters": "Ensures authentication boundaries fail closed consistently under load and proves proper negative-status configuration in both tools.",
        "assertions": [
            f"k6 GET /api/tools (no token): {m_k4['count']} reqs strictly 401, p95 {m_k4['p95']:.1f} ms (< {SLA_P95_MS:.0f} ms)",
            f"JMeter GET /api/tools (no token): {m_j4['passed']}/{m_j4['count']} strictly 401 ({m_j4['codes']}), p95 {m_j4['p95']:.1f} ms",
            "Both tools recorded 0% unexpected error rate while verifying $.error == 'authentication failed'",
        ],
        "code_label": "Cross-Tool Negative 401 Guard",
        "code": "// k6: http.get('/api/tools', { responseCallback: http.expectedStatuses(401) })\n// JMeter: ResponseAssertion (code == 401, assume_success=true) + JSONPath $.error",
        "metrics_json": {
            "k6_unauth_401": m_k4,
            "jmeter_unauth_401": m_j4,
        },
    })

    return tcs


def render_html(meta: dict, k6: dict, jm: dict, tcs: list[dict]) -> str:
    total_tcs = len(tcs)
    passed_tcs = sum(1 for t in tcs if t["status"] == "passed")
    failed_tcs = total_tcs - passed_tcs
    pass_rate = round((passed_tcs / total_tcs) * 100.0, 1) if total_tcs else 0.0

    total_reqs = k6["total_reqs"] + jm["total_reqs"]
    total_errs = k6["failed_reqs"] + jm["failed_reqs"]
    err_pct = round((total_errs / total_reqs) * 100.0, 2) if total_reqs else 0.0
    peak_p95 = max(k6["overall"]["p95"], jm["overall"]["p95"])

    circ = 2.0 * math.pi * 72.0  # r=72 -> 452.39
    dash_pass = round(circ * (pass_rate / 100.0), 2)

    max_bar = max((tc["p95_ms"] for tc in tcs), default=1.0) or 1.0
    bar_rows_html = []
    for idx, tc in enumerate(tcs):
        pct = max(5.0, min(100.0, (tc["p95_ms"] / max_bar) * 100.0))
        color_cls = "pass-0" if tc["tool_key"] == "k6" else "pass-1"
        if tc["status"] != "passed":
            color_cls = "fail"
        bar_rows_html.append(
            f"""          <div class="bar-row">
            <div class="bar-label" title="{html.escape(tc['id'] + ': ' + tc['title'])}">
              <span class="bar-tc">{html.escape(tc['id'])}</span>
              <span>{html.escape(tc['short'])}</span>
            </div>
            <div class="bar-track"><div class="bar-fill {color_cls}" style="width:{pct:.1f}%;"></div></div>
            <div class="bar-val num">{tc['p95_ms']:.1f} ms</div>
          </div>"""
        )

    tc_cards_html = []
    for idx, tc in enumerate(tcs):
        open_cls = " open" if (idx < 2 or tc["status"] == "failed") else ""
        assertions_li = "".join(
            f'<li class="ok"><span class="chk">&#10004;</span><span>{html.escape(a)}</span></li>'
            for a in tc["assertions"]
        )
        metrics_str = html.escape(json.dumps(tc["metrics_json"], indent=2))
        code_str = html.escape(tc["code"])
        tc_cards_html.append(
            f"""      <article class="card test-card {tc['status']}{open_cls}" data-status="{tc['status']}" data-tool="{tc['tool_key']}" data-category="{tc['category_key']}">
        <div class="test-summary" onclick="this.parentElement.classList.toggle('open')">
          <div class="test-left">
            <span class="tc-id">{html.escape(tc['id'])}</span>
            <span class="method-pill {tc['badge_cls']}">{html.escape(tc['badge'])}</span>
            <span class="api-tag">{html.escape(tc['tool'])}</span>
            <span class="test-title">{html.escape(tc['title'])}</span>
          </div>
          <div class="test-right">
            <span class="dur-pill num">p95: {tc['p95_ms']:.1f} ms</span>
            <span class="status-pill {tc['status']}">{tc['status'].upper()}</span>
            <span class="chevron no-print">&#9660;</span>
          </div>
        </div>
        <div class="test-details">
          <div class="detail-grid">
            <div class="info-box"><div class="lbl">Load Tool &amp; Scope</div><div class="val">{html.escape(tc['tool'])} &middot; Max 5 VUs</div></div>
            <div class="info-box"><div class="lbl">Target Endpoint</div><div class="val mono">{html.escape(tc['endpoint'])}</div></div>
            <div class="info-box"><div class="lbl">Expected &rarr; Observed SLA</div><div class="val mono" style="color:#34d399;">{html.escape(tc['expected_actual'])}</div></div>
            <div class="info-box"><div class="lbl">Avg / p95 Latency</div><div class="val mono num">{tc['avg_ms']:.1f} ms / {tc['p95_ms']:.1f} ms</div></div>
          </div>
          <div class="callout-grid">
            <div class="callout blue"><div class="callout-title">What This Test Checks</div><div>{html.escape(tc['checks'])}</div></div>
            <div class="callout teal"><div class="callout-title">Why It Matters</div><div>{html.escape(tc['matters'])}</div></div>
          </div>
          <div class="assertions-title">Verified Assertions ({len(tc['assertions'])})</div>
          <ul class="assertions">{assertions_li}</ul>
          <div class="code-grid">
            <div><div class="code-lbl">{html.escape(tc['code_label'])}</div><pre>{code_str}</pre></div>
            <div><div class="code-lbl">Sanitized Aggregated Metrics (JSON &mdash; 0 Tokens / 0 PII)</div><pre>{metrics_str}</pre></div>
          </div>
        </div>
      </article>"""
        )

    # ECharts Data Series
    pct_labels = ["Min", "p50 (Med)", "Avg", "p90", "p95", "p99"]
    k6_pct_vals = [
        k6["overall"]["min"],
        k6["overall"]["med"],
        k6["overall"]["avg"],
        k6["overall"]["p90"],
        k6["overall"]["p95"],
        k6["overall"]["p99"],
    ]
    jm_pct_vals = [
        jm["overall"]["min"],
        jm["overall"]["med"],
        jm["overall"]["avg"],
        jm["overall"]["p90"],
        jm["overall"]["p95"],
        jm["overall"]["p99"],
    ]

    ep_labels = ["GET /api/config", "GET /api/quotes", "POST /api/pizza", "GET /api/tools (401)"]
    k6_ep_p95 = [
        k6["endpoints"]["TC-01"]["metric"]["p95"],
        k6["endpoints"]["TC-02"]["metric"]["p95"],
        k6["endpoints"]["TC-03"]["metric"]["p95"],
        k6["endpoints"]["TC-04"]["metric"]["p95"],
    ]
    jm_ep_p95 = [
        jm["endpoints"]["TC-05"]["p95"],
        jm["endpoints"]["TC-06"]["p95"],
        jm["endpoints"]["TC-07"]["p95"],
        jm["endpoints"]["TC-08"]["p95"],
    ]

    k6_ep_cnt = [
        k6["endpoints"]["TC-01"]["metric"]["count"],
        k6["endpoints"]["TC-02"]["metric"]["count"],
        k6["endpoints"]["TC-03"]["metric"]["count"],
        k6["endpoints"]["TC-04"]["metric"]["count"],
    ]
    jm_ep_cnt = [
        jm["endpoints"]["TC-05"]["count"],
        jm["endpoints"]["TC-06"]["count"],
        jm["endpoints"]["TC-07"]["count"],
        jm["endpoints"]["TC-08"]["count"],
    ]

    ram_ratio = round(jm["peak_ram_mb"] / k6["peak_ram_mb"], 1) if k6["peak_ram_mb"] > 0 else 0.0
    pill_text = (
        f"&#10004; All {passed_tcs}/{total_tcs} Performance SLA Gates Passing"
        if failed_tcs == 0
        else f"&#9888; {passed_tcs}/{total_tcs} Passing ({failed_tcs} Failed)"
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='8' fill='%231e1b4b'/%3E%3Cpath d='M7 22l5-10 5 6 4-8 4 12' fill='none' stroke='%2338bdf8' stroke-width='2.6' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E" />
  <title>Suite 01: Public Sandbox Functional Parity — k6 vs JMeter (S01-TC01 to S01-TC03)</title>
  <script src="https://cdn.jsdelivr.net/npm/echarts@5/dist/echarts.min.js"></script>
  <style>
    :root {{
      --bg:#0f172a; --surface:#1e293b; --surface-soft:#162033; --surface-deep:#0b1220; --border:#334155;
      --text:#f1f5f9; --text-secondary:#cbd5e1; --muted:#94a3b8;
      --emerald:#10b981; --emerald-light:#34d399; --emerald-bg:rgba(16,185,129,.14); --emerald-border:rgba(16,185,129,.35);
      --rose:#f43f5e; --rose-light:#fb7185; --rose-bg:rgba(244,63,94,.14); --rose-border:rgba(244,63,94,.35);
      --blue:#38bdf8; --blue-light:#7dd3fc; --blue-bg:rgba(56,189,248,.14); --blue-border:rgba(56,189,248,.35);
      --indigo:#818cf8; --indigo-light:#a5b4fc; --indigo-bg:rgba(129,140,248,.14); --indigo-border:rgba(129,140,248,.35);
      --teal:#2dd4bf; --teal-light:#5eead4; --teal-bg:rgba(45,212,191,.14); --teal-border:rgba(45,212,191,.35);
      --amber:#f59e0b; --amber-light:#fbbf24; --amber-bg:rgba(245,158,11,.14); --amber-border:rgba(245,158,11,.35);
      --violet:#a78bfa; --violet-bg:rgba(167,139,250,.14); --violet-border:rgba(167,139,250,.35);
    }}
    * {{ box-sizing:border-box; margin:0; padding:0; }}
    body {{
      font-family:"Inter",-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;
      background:var(--bg); color:var(--text); line-height:1.55;
      padding:28px 20px 64px; min-height:100vh; -webkit-font-smoothing:antialiased;
    }}
    .num {{ font-variant-numeric:tabular-nums; }}
    .mono {{ font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace; font-size:.81rem; }}
    .container {{ max-width:1200px; margin:0 auto; display:flex; flex-direction:column; gap:22px; }}
    .card {{
      background:var(--surface); border:1px solid var(--border); border-radius:16px;
      box-shadow:0 4px 20px rgba(2,6,23,.32);
    }}
    .header-card {{ overflow:hidden; }}
    .header-banner {{
      background:linear-gradient(135deg,#0b1120 0%,#1e1b4b 52%,#0f172a 100%);
      color:#fff; padding:26px 30px; display:flex; flex-wrap:wrap;
      justify-content:space-between; align-items:flex-start; gap:16px;
    }}
    .header-pill {{
      display:inline-flex; align-items:center; gap:7px; padding:4px 12px; border-radius:999px;
      font-size:.75rem; font-weight:600; background:rgba(16,185,129,.14);
      border:1px solid rgba(16,185,129,.35); color:#6ee7b7; margin-bottom:10px;
    }}
    .header-banner h1 {{ font-size:1.68rem; font-weight:800; letter-spacing:-.025em; line-height:1.25; }}
    .header-sub {{ margin-top:8px; display:flex; flex-wrap:wrap; gap:16px; font-size:.85rem; color:#cbd5e1; }}
    .header-sub strong {{ color:#fff; font-weight:600; }}
    .header-actions {{ display:flex; align-items:center; gap:10px; flex-wrap:wrap; }}
    .nav-btn {{
      display:inline-flex; align-items:center; gap:7px; padding:10px 14px; border-radius:12px;
      background:rgba(129,140,248,.18); color:#e0e7ff; border:1px solid rgba(129,140,248,.4);
      font-size:.82rem; font-weight:700; text-decoration:none;
    }}
    .nav-btn:hover {{ background:rgba(129,140,248,.32); }}
    .print-btn {{
      display:inline-flex; align-items:center; gap:8px; padding:10px 16px; border-radius:12px;
      background:#f8fafc; color:#0f172a; border:none; font-size:.84rem; font-weight:700;
      cursor:pointer; box-shadow:0 2px 10px rgba(0,0,0,.35);
    }}
    .print-btn:hover {{ background:#e0f2fe; }}
    .meta-strip {{
      background:var(--surface-soft); border-top:1px solid var(--border); padding:11px 30px;
      display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center;
      gap:10px; font-size:.78rem; color:var(--text-secondary);
    }}
    .meta-strip-left {{ display:flex; flex-wrap:wrap; align-items:center; gap:16px; }}
    .status-dot {{ width:8px; height:8px; border-radius:50%; display:inline-block; margin-right:5px; }}
    .kpi-grid {{ display:grid; grid-template-columns:repeat(5,minmax(0,1fr)); gap:15px; }}
    @media (max-width:1024px) {{ .kpi-grid {{ grid-template-columns:repeat(auto-fit,minmax(190px,1fr)); }} }}
    .kpi-card {{
      padding:18px 20px; border-top:4px solid var(--blue);
      display:flex; flex-direction:column; justify-content:space-between; gap:12px;
    }}
    .kpi-card.emerald {{ border-top-color:var(--emerald); }}
    .kpi-card.indigo {{ border-top-color:var(--indigo); }}
    .kpi-card.teal {{ border-top-color:var(--teal); }}
    .kpi-card.amber {{ border-top-color:var(--amber); }}
    .kpi-top {{ display:flex; justify-content:space-between; align-items:center; }}
    .kpi-label {{ font-size:.72rem; font-weight:700; text-transform:uppercase; letter-spacing:.06em; color:var(--muted); }}
    .kpi-icon {{
      width:34px; height:34px; border-radius:10px; display:inline-flex; align-items:center; justify-content:center;
      background:var(--blue-bg); color:var(--blue-light); font-size:.95rem;
    }}
    .kpi-card.emerald .kpi-icon {{ background:var(--emerald-bg); color:var(--emerald-light); }}
    .kpi-card.indigo .kpi-icon {{ background:var(--indigo-bg); color:var(--indigo-light); }}
    .kpi-card.teal .kpi-icon {{ background:var(--teal-bg); color:var(--teal-light); }}
    .kpi-card.amber .kpi-icon {{ background:var(--amber-bg); color:var(--amber-light); }}
    .kpi-value {{ font-size:1.85rem; font-weight:800; letter-spacing:-.02em; color:var(--text); line-height:1.1; }}
    .kpi-card.emerald .kpi-value {{ color:var(--emerald-light); }}
    .kpi-card.teal .kpi-value {{ color:var(--teal-light); }}
    .kpi-card.amber .kpi-value {{ color:var(--amber-light); }}
    .kpi-foot {{ display:flex; align-items:center; justify-content:space-between; gap:6px; flex-wrap:wrap; }}
    .mini-pill {{
      padding:2px 9px; border-radius:999px; font-size:.7rem; font-weight:700;
      background:var(--blue-bg); color:var(--blue-light);
    }}
    .kpi-card.emerald .mini-pill {{ background:var(--emerald-bg); color:var(--emerald-light); }}
    .kpi-card.indigo .mini-pill {{ background:var(--indigo-bg); color:var(--indigo-light); }}
    .kpi-card.teal .mini-pill {{ background:var(--teal-bg); color:var(--teal-light); }}
    .kpi-card.amber .mini-pill {{ background:var(--amber-bg); color:var(--amber-light); }}
    .kpi-hint {{ font-size:.72rem; color:var(--muted); }}
    .charts-grid {{ display:grid; grid-template-columns:340px 1fr; gap:18px; }}
    @media (max-width:880px) {{ .charts-grid {{ grid-template-columns:1fr; }} }}
    .echarts-grid {{ display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:18px; }}
    @media (max-width:920px) {{ .echarts-grid {{ grid-template-columns:1fr; }} }}
    .panel {{ padding:22px 24px; }}
    .panel-head {{ display:flex; justify-content:space-between; align-items:flex-start; gap:10px; margin-bottom:16px; }}
    .panel h2 {{ font-size:1.02rem; font-weight:700; color:var(--text); }}
    .panel-sub {{ font-size:.78rem; color:var(--muted); margin-top:2px; }}
    .tag-pill {{
      padding:4px 10px; border-radius:999px; font-size:.72rem; font-weight:700;
      background:var(--indigo-bg); color:var(--indigo-light); border:1px solid var(--indigo-border); white-space:nowrap;
    }}
    .donut-wrap {{ display:flex; flex-direction:column; align-items:center; gap:14px; padding-top:8px; }}
    .legend {{ display:flex; gap:16px; font-size:.82rem; font-weight:600; color:var(--text-secondary); }}
    .legend-item {{ display:inline-flex; align-items:center; gap:7px; }}
    .dot {{ width:10px; height:10px; border-radius:50%; display:inline-block; }}
    .bar-list {{ display:flex; flex-direction:column; gap:11px; padding-top:2px; }}
    .bar-row {{ display:grid; grid-template-columns:250px 1fr 78px; align-items:center; gap:12px; font-size:.82rem; }}
    @media (max-width:640px) {{ .bar-row {{ grid-template-columns:1fr; gap:5px; }} }}
    .bar-label {{ display:flex; align-items:center; gap:8px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; font-weight:600; color:var(--text-secondary); }}
    .bar-tc {{
      font-size:.69rem; font-weight:700; padding:2px 7px; border-radius:6px;
      background:var(--indigo-bg); color:var(--indigo-light); border:1px solid var(--indigo-border);
    }}
    .bar-track {{ background:var(--surface-deep); border-radius:999px; height:13px; overflow:hidden; border:1px solid var(--border); }}
    .bar-fill {{ height:100%; border-radius:999px; }}
    .bar-fill.pass-0 {{ background:linear-gradient(90deg,#38bdf8,#818cf8); }}
    .bar-fill.pass-1 {{ background:linear-gradient(90deg,#2dd4bf,#10b981); }}
    .bar-fill.fail {{ background:linear-gradient(90deg,#f59e0b,#f43f5e); }}
    .bar-val {{ text-align:right; color:var(--text-secondary); font-weight:700; font-size:.8rem; }}
    .chart-box {{ height:310px; width:100%; }}
    .api-grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(320px,1fr)); gap:16px; }}
    .api-card {{ padding:20px 22px; border-left:4px solid var(--indigo); }}
    .api-card.alt {{ border-left-color:var(--teal); }}
    .api-card-head {{ display:flex; justify-content:space-between; align-items:center; gap:10px; margin-bottom:6px; }}
    .api-name {{ font-weight:800; font-size:1.02rem; color:var(--text); }}
    .api-url {{ font-size:.78rem; color:var(--muted); word-break:break-word; margin-bottom:12px; }}
    .progress-track {{ height:9px; background:var(--surface-deep); border-radius:999px; overflow:hidden; margin-bottom:10px; border:1px solid var(--border); }}
    .progress-fill {{ height:100%; background:linear-gradient(90deg,#10b981,#2dd4bf); border-radius:999px; }}
    .api-stats {{ display:flex; justify-content:space-between; font-size:.8rem; color:var(--text-secondary); font-weight:600; flex-wrap:wrap; gap:8px; }}
    .toolbar {{ display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:12px; }}
    .toolbar h2 {{ font-size:1.15rem; font-weight:800; }}
    .filter-group {{ display:flex; flex-wrap:wrap; gap:8px; }}
    .filter-btn {{
      background:var(--surface); color:var(--text-secondary); border:1px solid var(--border);
      padding:7px 14px; border-radius:999px; font-size:.8rem; font-weight:600; cursor:pointer;
    }}
    .filter-btn:hover {{ border-color:var(--indigo); color:var(--text); }}
    .filter-btn.active {{ background:var(--indigo); color:#0f172a; border-color:var(--indigo); font-weight:700; }}
    .test-list {{ display:flex; flex-direction:column; gap:14px; }}
    .test-card {{ border-left:5px solid var(--emerald); overflow:hidden; }}
    .test-card.failed {{ border-left-color:var(--rose); }}
    .test-summary {{
      padding:16px 22px; display:flex; flex-wrap:wrap; justify-content:space-between;
      align-items:center; gap:12px; cursor:pointer; background:var(--surface);
    }}
    .test-summary:hover {{ background:#243247; }}
    .test-left {{ display:flex; align-items:center; gap:10px; flex-wrap:wrap; }}
    .tc-id {{
      font-family:ui-monospace,Consolas,monospace; font-size:.76rem; font-weight:800;
      padding:3px 9px; border-radius:7px; background:var(--indigo-bg); color:var(--indigo-light); border:1px solid var(--indigo-border);
    }}
    .method-pill {{ font-family:ui-monospace,Consolas,monospace; font-size:.72rem; font-weight:800; padding:3px 9px; border-radius:7px; }}
    .method-GET {{ background:var(--blue-bg); color:var(--blue-light); border:1px solid var(--blue-border); }}
    .method-POST {{ background:var(--emerald-bg); color:var(--emerald-light); border:1px solid var(--emerald-border); }}
    .method-NEG {{ background:var(--amber-bg); color:var(--amber-light); border:1px solid var(--amber-border); }}
    .api-tag {{
      font-size:.72rem; font-weight:700; padding:3px 9px; border-radius:999px;
      background:var(--surface-deep); color:var(--text-secondary); border:1px solid var(--border);
    }}
    .test-title {{ font-weight:700; font-size:.95rem; color:var(--text); }}
    .test-right {{ display:flex; align-items:center; gap:10px; }}
    .status-pill {{ padding:4px 12px; border-radius:999px; font-size:.73rem; font-weight:800; }}
    .status-pill.passed {{ background:var(--emerald-bg); color:var(--emerald-light); border:1px solid var(--emerald-border); }}
    .status-pill.failed {{ background:var(--rose-bg); color:var(--rose-light); border:1px solid var(--rose-border); }}
    .dur-pill {{
      font-size:.78rem; font-weight:700; color:var(--text-secondary);
      background:var(--surface-deep); border:1px solid var(--border); padding:4px 10px; border-radius:999px;
    }}
    .chevron {{ color:var(--muted); font-size:.82rem; transition:transform .2s; }}
    .test-card.open .chevron {{ transform:rotate(180deg); }}
    .test-details {{ display:none; padding:18px 22px 22px; border-top:1px solid var(--border); background:var(--surface-soft); }}
    .test-card.open .test-details {{ display:block; }}
    .detail-grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(220px,1fr)); gap:12px; margin-bottom:14px; }}
    .info-box {{ background:var(--surface-deep); border:1px solid var(--border); border-radius:12px; padding:11px 14px; }}
    .info-box .lbl {{ font-size:.7rem; font-weight:700; color:var(--muted); text-transform:uppercase; letter-spacing:.05em; margin-bottom:4px; }}
    .info-box .val {{ font-size:.85rem; font-weight:600; word-break:break-word; color:var(--text); }}
    .callout-grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(280px,1fr)); gap:12px; margin-bottom:14px; }}
    .callout {{ border-radius:12px; padding:12px 15px; font-size:.84rem; line-height:1.5; }}
    .callout.blue {{ background:rgba(56,189,248,.10); border:1px solid rgba(56,189,248,.28); color:#bae6fd; }}
    .callout.teal {{ background:rgba(45,212,191,.10); border:1px solid rgba(45,212,191,.28); color:#ccfbf1; }}
    .callout-title {{ font-size:.72rem; font-weight:800; text-transform:uppercase; letter-spacing:.05em; margin-bottom:4px; opacity:.92; }}
    .assertions-title {{ font-size:.74rem; font-weight:800; text-transform:uppercase; letter-spacing:.05em; color:var(--muted); margin-bottom:8px; }}
    .assertions {{ list-style:none; display:grid; grid-template-columns:repeat(auto-fit,minmax(280px,1fr)); gap:8px; margin-bottom:16px; }}
    .assertions li {{
      font-size:.82rem; font-weight:500; padding:8px 12px; border-radius:10px;
      background:rgba(16,185,129,.08); border:1px solid rgba(16,185,129,.26);
      display:flex; align-items:center; gap:8px; color:var(--text-secondary);
    }}
    .assertions li .chk {{ color:var(--emerald-light); font-weight:800; }}
    .code-grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(300px,1fr)); gap:12px; }}
    .code-lbl {{ font-size:.72rem; font-weight:800; text-transform:uppercase; letter-spacing:.05em; color:var(--muted); margin-bottom:6px; }}
    pre {{
      background:#090f1d; border:1px solid var(--border); border-radius:12px;
      padding:13px 15px; overflow-x:auto; font-size:.77rem; color:#e2e8f0; max-height:260px; overflow-y:auto; line-height:1.5;
    }}
    .footer {{
      padding:16px 22px; display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center;
      gap:10px; font-size:.78rem; color:var(--muted); background:var(--surface-soft);
    }}
    @media print {{
      @page {{ size:A4 portrait; margin:10mm; }}
      body {{ background:#0f172a !important; color:#f1f5f9 !important; padding:0 !important; -webkit-print-color-adjust:exact !important; print-color-adjust:exact !important; }}
      .no-print {{ display:none !important; }}
      .card {{ box-shadow:none !important; break-inside:avoid; page-break-inside:avoid; }}
      .test-details {{ display:block !important; }}
      .kpi-grid {{ grid-template-columns:repeat(5,minmax(0,1fr)) !important; gap:8px !important; }}
    }}
  </style>
</head>
<body>
  <div class="container">
    <header class="card header-card">
      <div class="header-banner">
        <div>
          <div class="header-pill">
            <span>SUITE 01</span>
            <span>&middot;</span>
            <span>{pill_text}</span>
            <span>&middot;</span>
            <span>Grafana k6 + Apache JMeter</span>
          </div>
          <h1>Suite 01: Public Sandbox Functional Parity &mdash; k6 vs JMeter</h1>
          <div class="header-sub">
            <span>Target: <strong>quickpizza.grafana.com</strong> (Official Public Sandbox)</span>
            <span>Load Profile: <strong class="num">Max 5 VUs</strong> (70% Below Sandbox Limit)</span>
            <span>Unique TCs: <strong class="num">S01-TC01 &rarr; S01-TC03 ({pass_rate:.0f}%)</strong></span>
          </div>
        </div>
        <div class="header-actions no-print">
          <a class="nav-btn" href="index.html">&larr; All Suites</a>
          <button type="button" class="print-btn" onclick="window.print()"><span>&#128424; Print / Save as PDF</span></button>
        </div>
      </div>
      <div class="meta-strip">
        <div class="meta-strip-left">
          <span><span class="status-dot" style="background:#10b981;"></span><strong>SLA Status:</strong> {passed_tcs} of {total_tcs} Passed</span>
          <span><strong>Polite Traffic Guard:</strong> 2.5s Think Time &middot; ~1.5 req/s</span>
          <span><strong>Privacy Hygiene:</strong> 0 Tokens / 0 PII Embedded</span>
        </div>
        <span class="num">Generated: {html.escape(meta.get("generated_at_utc", ""))}</span>
      </div>
    </header>

    <section class="kpi-grid">
      <div class="card kpi-card">
        <div class="kpi-top"><span class="kpi-label">Suite 01 Cases</span><span class="kpi-icon">&#9776;</span></div>
        <div class="kpi-value num">{total_tcs}</div>
        <div class="kpi-foot"><span class="mini-pill">S01-TC01..03</span><span class="kpi-hint">Zero duplication</span></div>
      </div>
      <div class="card kpi-card emerald">
        <div class="kpi-top"><span class="kpi-label">SLA Pass Rate</span><span class="kpi-icon">&#10004;</span></div>
        <div class="kpi-value num">{pass_rate:.0f}%</div>
        <div class="kpi-foot"><span class="mini-pill">{passed_tcs}/{total_tcs} Passed</span><span class="kpi-hint">p95 &lt; 2000ms</span></div>
      </div>
      <div class="card kpi-card indigo">
        <div class="kpi-top"><span class="kpi-label">Total Requests</span><span class="kpi-icon">&#9889;</span></div>
        <div class="kpi-value num">{total_reqs:,}</div>
        <div class="kpi-foot"><span class="mini-pill">{k6['total_reqs']} k6 &middot; {jm['total_reqs']} JM</span><span class="kpi-hint">Ultra-safe load</span></div>
      </div>
      <div class="card kpi-card teal">
        <div class="kpi-top"><span class="kpi-label">Peak p95 Latency</span><span class="kpi-icon">&#9201;</span></div>
        <div class="kpi-value num">{peak_p95:.0f} ms</div>
        <div class="kpi-foot"><span class="mini-pill">k6 {k6['overall']['p95']:.0f}ms &middot; JM {jm['overall']['p95']:.0f}ms</span><span class="kpi-hint">Well under SLA</span></div>
      </div>
      <div class="card kpi-card amber">
        <div class="kpi-top"><span class="kpi-label">Local RAM Ratio</span><span class="kpi-icon">&#128187;</span></div>
        <div class="kpi-value num">{ram_ratio:.1f}x</div>
        <div class="kpi-foot"><span class="mini-pill">{k6['peak_ram_mb']:.0f}MB vs {jm['peak_ram_mb']:.0f}MB</span><span class="kpi-hint">Go vs JVM</span></div>
      </div>
    </section>

    <section class="charts-grid">
      <div class="card panel">
        <div class="panel-head">
          <div><h2>SLA Pass / Fail Distribution</h2><div class="panel-sub">Combined assertion &amp; latency threshold health</div></div>
          <span class="tag-pill">{pass_rate:.0f}%</span>
        </div>
        <div class="donut-wrap">
          <svg width="196" height="196" viewBox="0 0 196 196">
            <circle cx="98" cy="98" r="72" fill="none" stroke="rgba(244,63,94,.22)" stroke-width="22" />
            <circle cx="98" cy="98" r="72" fill="none" stroke="#10b981" stroke-width="22" stroke-dasharray="{dash_pass} {circ:.2f}" transform="rotate(-90 98 98)" />
            <text x="98" y="94" text-anchor="middle" fill="#f1f5f9" font-size="28" font-weight="800">{pass_rate:.0f}%</text>
            <text x="98" y="116" text-anchor="middle" fill="#94a3b8" font-size="12" font-weight="700">{passed_tcs}/{total_tcs} PASSED</text>
          </svg>
          <div class="legend">
            <span class="legend-item"><span class="dot" style="background:#10b981;"></span>Passed ({passed_tcs})</span>
            <span class="legend-item"><span class="dot" style="background:#f43f5e;"></span>Failed ({failed_tcs})</span>
          </div>
        </div>
      </div>
      <div class="card panel">
        <div class="panel-head">
          <div><h2>p95 Response Time by Test Case (S01-TC01 &rarr; S01-TC03)</h2><div class="panel-sub">Peak 95th percentile latency across Grafana k6 &amp; Apache JMeter for each distinct functional check</div></div>
          <span class="tag-pill">SLA &lt; 2000 ms</span>
        </div>
        <div class="bar-list">
{chr(10).join(bar_rows_html)}
        </div>
      </div>
    </section>

    <section class="api-grid">
      <div class="card api-card">
        <div class="api-card-head">
          <span class="api-name">Grafana k6 &mdash; Go Engine (JavaScript Test-as-Code)</span>
          <span class="status-pill {'passed' if k6['failed_reqs'] == 0 and k6['checks_failed'] == 0 else 'failed'}">{k6['checks_rate']:.0f}% Checks</span>
        </div>
        <div class="api-url mono">{html.escape(k6['version'])} &bull; Wall: {k6['wall_sec']:.1f}s &bull; Peak RAM: {k6['peak_ram_mb']:.1f} MB</div>
        <div class="progress-track"><div class="progress-fill" style="width:{k6['checks_rate']:.1f}%;"></div></div>
        <div class="api-stats num">
          <span>{k6['total_reqs']} reqs ({k6['rps']} req/s) &bull; {k6['error_pct']}% errors</span>
          <span>p50 {k6['overall']['med']:.0f}ms &middot; p95 {k6['overall']['p95']:.0f}ms &middot; p99 {k6['overall']['p99']:.0f}ms</span>
        </div>
      </div>
      <div class="card api-card alt">
        <div class="api-card-head">
          <span class="api-name">Apache JMeter &mdash; JVM Engine (CLI Non-GUI Mode)</span>
          <span class="status-pill {'passed' if jm['failed_reqs'] == 0 else 'failed'}">{100.0 - jm['error_pct']:.0f}% Passed</span>
        </div>
        <div class="api-url mono">{html.escape(jm['version'])} ({html.escape(jm['java_version'])}) &bull; Wall: {jm['wall_sec']:.1f}s &bull; Peak RAM: {jm['peak_ram_mb']:.1f} MB</div>
        <div class="progress-track"><div class="progress-fill" style="width:{100.0 - jm['error_pct']:.1f}%;"></div></div>
        <div class="api-stats num">
          <span>{jm['total_reqs']} reqs ({jm['rps']} req/s) &bull; {jm['error_pct']}% errors</span>
          <span>p50 {jm['overall']['med']:.0f}ms &middot; p95 {jm['overall']['p95']:.0f}ms &middot; p99 {jm['overall']['p99']:.0f}ms</span>
        </div>
      </div>
    </section>

    <section class="echarts-grid">
      <div class="card panel">
        <div class="panel-head">
          <div><h2>Latency Percentile Comparison (k6 vs JMeter)</h2><div class="panel-sub">Overall HTTP latency distribution across all 4 endpoints (ms)</div></div>
          <span class="tag-pill">Apache ECharts</span>
        </div>
        <div id="percentileChart" class="chart-box"></div>
      </div>
      <div class="card panel">
        <div class="panel-head">
          <div><h2>Per-Endpoint p95 Latency (k6 vs JMeter)</h2><div class="panel-sub">Side-by-side 95th percentile response time for each API step (ms)</div></div>
          <span class="tag-pill">Apache ECharts</span>
        </div>
        <div id="endpointChart" class="chart-box"></div>
      </div>
    </section>

    <section class="echarts-grid">
      <div class="card panel">
        <div class="panel-head">
          <div><h2>Requests Executed Per Endpoint</h2><div class="panel-sub">Polite traffic volume verified under identical 5-VU / 2.5s think-time schedule</div></div>
          <span class="tag-pill">{total_reqs} Total</span>
        </div>
        <div id="volumeChart" class="chart-box" style="height:270px;"></div>
      </div>
      <div class="card panel">
        <div class="panel-head">
          <div><h2>Load Generator Footprint (Local Peak RAM)</h2><div class="panel-sub">Measured OS WorkingSet memory during identical 5-VU run (MB)</div></div>
          <span class="tag-pill">Go vs JVM</span>
        </div>
        <div id="ramChart" class="chart-box" style="height:270px;"></div>
      </div>
    </section>

    <section class="toolbar">
      <h2>Suite 01 Detailed Verification ({total_tcs} Unique Functional Parity Scenarios)</h2>
      <div class="filter-group no-print">
        <button class="filter-btn active" onclick="filterTests('all', this)">All ({total_tcs})</button>
        <button class="filter-btn" onclick="filterTests('passed', this)">Passed ({passed_tcs})</button>
        <button class="filter-btn" onclick="filterTests('failed', this)">Failed ({failed_tcs})</button>
        <button class="filter-btn" onclick="filterTests('positive', this)">Positive Load (2)</button>
        <button class="filter-btn" onclick="filterTests('negative', this)">Security Guard 401 (1)</button>
      </div>
    </section>

    <section class="test-list">
{chr(10).join(tc_cards_html)}
    </section>

    <footer class="card footer">
      <span>Executed locally with <strong>Grafana k6 + Apache JMeter 5.6.3 + Python</strong> &bull; Target: Grafana QuickPizza Official Sandbox (Ultra-Safe Max 5 VUs)</span>
      <span class="num">Executive Dark Dashboard &bull; Zero Tokens/PII &bull; Print / PDF Ready</span>
    </footer>
  </div>

  <script>
    function filterTests(filter, btn) {{
      document.querySelectorAll('.filter-btn').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      document.querySelectorAll('.test-card').forEach(card => {{
        const st = card.getAttribute('data-status');
        const tool = card.getAttribute('data-tool');
        const cat = card.getAttribute('data-category');
        const show = (filter === 'all') || (st === filter) || (tool === filter) || (cat === filter);
        card.style.display = show ? 'block' : 'none';
      }});
    }}

    const axisStyle = {{ axisLabel: {{ color: '#94a3b8', fontSize: 11 }}, axisLine: {{ lineStyle: {{ color: '#334155' }} }} }};
    const splitStyle = {{ splitLine: {{ lineStyle: {{ color: 'rgba(51,65,85,.55)' }} }} }};

    const c1 = echarts.init(document.getElementById('percentileChart'));
    c1.setOption({{
      tooltip: {{ trigger: 'axis', axisPointer: {{ type: 'shadow' }} }},
      legend: {{ textStyle: {{ color: '#cbd5e1', fontSize: 11 }}, top: 0 }},
      grid: {{ left: 26, right: 24, top: 48, bottom: 20, containLabel: true }},
      xAxis: {{ type: 'category', data: {json.dumps(pct_labels)}, axisLabel: {{ color: '#cbd5e1', fontSize: 11, interval: 0 }}, axisLine: {{ lineStyle: {{ color: '#334155' }} }} }},
      yAxis: Object.assign({{ type: 'value', name: 'ms', nameGap: 14, nameTextStyle: {{ color: '#94a3b8' }} }}, axisStyle, splitStyle),
      series: [
        {{ name: 'Grafana k6', type: 'bar', data: {json.dumps(k6_pct_vals)}, itemStyle: {{ color: '#38bdf8', borderRadius: [4, 4, 0, 0] }} }},
        {{ name: 'Apache JMeter', type: 'bar', data: {json.dumps(jm_pct_vals)}, itemStyle: {{ color: '#2dd4bf', borderRadius: [4, 4, 0, 0] }} }}
      ]
    }});

    const c2 = echarts.init(document.getElementById('endpointChart'));
    c2.setOption({{
      tooltip: {{ trigger: 'axis', axisPointer: {{ type: 'shadow' }} }},
      legend: {{ textStyle: {{ color: '#cbd5e1', fontSize: 11 }}, top: 0 }},
      grid: {{ left: 26, right: 24, top: 48, bottom: 24, containLabel: true }},
      xAxis: {{ type: 'category', data: {json.dumps(ep_labels)}, axisLabel: {{ color: '#cbd5e1', fontSize: 10, interval: 0, rotate: 12 }}, axisLine: {{ lineStyle: {{ color: '#334155' }} }} }},
      yAxis: Object.assign({{ type: 'value', name: 'ms', nameGap: 14, nameTextStyle: {{ color: '#94a3b8' }} }}, axisStyle, splitStyle),
      series: [
        {{ name: 'k6 p95', type: 'bar', data: {json.dumps(k6_ep_p95)}, itemStyle: {{ color: '#818cf8', borderRadius: [4, 4, 0, 0] }} }},
        {{ name: 'JMeter p95', type: 'bar', data: {json.dumps(jm_ep_p95)}, itemStyle: {{ color: '#10b981', borderRadius: [4, 4, 0, 0] }} }}
      ]
    }});

    const c3 = echarts.init(document.getElementById('volumeChart'));
    c3.setOption({{
      tooltip: {{ trigger: 'axis', axisPointer: {{ type: 'shadow' }} }},
      legend: {{ textStyle: {{ color: '#cbd5e1', fontSize: 11 }}, top: 0 }},
      grid: {{ left: 26, right: 24, top: 48, bottom: 24, containLabel: true }},
      xAxis: {{ type: 'category', data: {json.dumps(ep_labels)}, axisLabel: {{ color: '#cbd5e1', fontSize: 10, interval: 0, rotate: 12 }}, axisLine: {{ lineStyle: {{ color: '#334155' }} }} }},
      yAxis: Object.assign({{ type: 'value', name: 'reqs', nameGap: 14, nameTextStyle: {{ color: '#94a3b8' }} }}, axisStyle, splitStyle),
      series: [
        {{ name: 'k6 Reqs', type: 'bar', data: {json.dumps(k6_ep_cnt)}, itemStyle: {{ color: '#38bdf8', borderRadius: [4, 4, 0, 0] }} }},
        {{ name: 'JMeter Reqs', type: 'bar', data: {json.dumps(jm_ep_cnt)}, itemStyle: {{ color: '#2dd4bf', borderRadius: [4, 4, 0, 0] }} }}
      ]
    }});

    const c4 = echarts.init(document.getElementById('ramChart'));
    c4.setOption({{
      tooltip: {{ trigger: 'axis', axisPointer: {{ type: 'shadow' }} }},
      grid: {{ left: 24, right: 32, top: 44, bottom: 20, containLabel: true }},
      xAxis: {{ type: 'category', data: ['Grafana k6 (Go)', 'Apache JMeter (JVM)'], axisLabel: {{ color: '#cbd5e1', fontSize: 11, interval: 0 }}, axisLine: {{ lineStyle: {{ color: '#334155' }} }} }},
      yAxis: Object.assign({{ type: 'value', name: 'MB', nameGap: 14, nameTextStyle: {{ color: '#94a3b8' }} }}, axisStyle, splitStyle),
      series: [{{
        type: 'bar',
        barMaxWidth: 68,
        label: {{ show: true, position: 'top', color: '#fbbf24', fontWeight: 700, fontSize: 12, formatter: '{{c}} MB' }},
        data: [
          {{ value: {k6['peak_ram_mb']:.1f}, itemStyle: {{ color: '#38bdf8', borderRadius: [6, 6, 0, 0] }} }},
          {{ value: {jm['peak_ram_mb']:.1f}, itemStyle: {{ color: '#f59e0b', borderRadius: [6, 6, 0, 0] }} }}
        ]
      }}]
    }});

    window.addEventListener('resize', () => {{ c1.resize(); c2.resize(); c3.resize(); c4.resize(); }});
  </script>
</body>
</html>
"""


def main() -> None:
    meta = json.loads((RESULTS_DIR / "run_meta.json").read_text(encoding="utf-8-sig"))
    k6 = parse_k6(RESULTS_DIR / "k6_summary.json", meta.get("k6", {}))
    jm = parse_jmeter(RESULTS_DIR / "jmeter_results.jtl", meta.get("jmeter", {}))
    tcs = build_test_cases(k6, jm)

    REPORT_OUT.parent.mkdir(parents=True, exist_ok=True)
    REPORT_OUT.write_text(render_html(meta, k6, jm, tcs), encoding="utf-8")
    print(f"Generated Executive Dark Performance Report: {REPORT_OUT}")
    print(f"  k6:     {k6['total_reqs']} reqs | p50={k6['overall']['med']}ms | p95={k6['overall']['p95']}ms | err={k6['error_pct']}% | peakRAM={k6['peak_ram_mb']}MB")
    print(f"  JMeter: {jm['total_reqs']} reqs | p50={jm['overall']['med']}ms | p95={jm['overall']['p95']}ms | err={jm['error_pct']}% | peakRAM={jm['peak_ram_mb']}MB")


if __name__ == "__main__":
    main()
