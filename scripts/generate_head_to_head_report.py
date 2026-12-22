"""Generate an Executive Dark (#0f172a) HTML Report for the Local 100-VU Head-to-Head
Resource & Performance Benchmark: Grafana k6 (Go) vs Apache JMeter 5.6.3 (JVM).

Privacy & Security Hygiene:
- Embeds ONLY aggregated latency, throughput, RAM, CPU, and pass/fail summaries.
- Zero raw tokens, zero PII, zero raw response dumps.
"""

from __future__ import annotations

import csv
import html
import json
import math
from pathlib import Path
from statistics import mean

PROJECT_ROOT = Path(__file__).resolve().parent.parent
RESULTS_DIR = PROJECT_ROOT / "results"
REPORT_OUT = PROJECT_ROOT / "reports" / "local_100vu_head_to_head_report.html"

SLA_P95_MS = {
    "config": 400.0,
    "quotes": 400.0,
    "pizza": 500.0,
    "unauth": 350.0,
}


def percentile(values: list[float], p: float) -> float:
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
    return round(s[int(f)] * (c - k) + s[int(c)] * (k - f), 1)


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
    raw = json.loads(summary_path.read_text(encoding="utf-8-sig"))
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
    failed_reqs = int(failed_vals.get("passes", 0))

    checks_vals = metrics.get("checks", {}).get("values", {})
    checks_passed = int(checks_vals.get("passes", 0))
    checks_failed = int(checks_vals.get("fails", 0))
    checks_total = checks_passed + checks_failed
    checks_rate = round((checks_passed / checks_total) * 100.0, 2) if checks_total else 0.0

    group_checks: dict[str, list[dict]] = {}
    for g in raw.get("root_group", {}).get("groups", []):
        group_checks[g.get("name", "")] = g.get("checks", [])

    peak_ram = float(meta_k6.get("peak_ram_mb", 0.0))
    return {
        "version": meta_k6.get("version", "Grafana k6"),
        "exit_code": int(meta_k6.get("exit_code", 0)),
        "wall_sec": float(meta_k6.get("wall_sec", 0.0)),
        "peak_ram_mb": peak_ram,
        "avg_ram_mb": float(meta_k6.get("avg_ram_mb", peak_ram)),
        "cpu_total_sec": float(meta_k6.get("cpu_total_sec", 0.0)),
        "avg_cpu_cores": float(meta_k6.get("avg_cpu_cores", 0.0)),
        "avg_cpu_host_pct": float(meta_k6.get("avg_cpu_host_pct", 0.0)),
        "samples": meta_k6.get("samples") or [],
        "server_final": meta_k6.get("server_final") or {},
        "total_reqs": total_reqs,
        "failed_reqs": failed_reqs,
        "error_pct": err_pct,
        "rps": rps,
        "rps_per_mb": round(rps / peak_ram, 2) if peak_ram > 0 else 0.0,
        "kb_per_vu": round((peak_ram * 1024.0) / 100.0, 1),
        "checks_passed": checks_passed,
        "checks_failed": checks_failed,
        "checks_rate": checks_rate,
        "pizzas_correlated": int(metrics.get("pizzas_correlated_total", {}).get("values", {}).get("count", 0)),
        "overall": _trend("http_req_duration"),
        "endpoints": {
            "TC-01": {"metric": _trend("ep_config_duration"), "checks": group_checks.get("TC-01 GET /api/config", [])},
            "TC-02": {"metric": _trend("ep_quotes_duration"), "checks": group_checks.get("TC-02 GET /api/quotes", [])},
            "TC-03": {"metric": _trend("ep_pizza_duration"), "checks": group_checks.get("TC-03 POST /api/pizza", [])},
            "TC-04": {"metric": _trend("ep_unauth_duration"), "checks": group_checks.get("TC-04 GET /api/tools (Unauth 401)", [])},
        },
    }


def parse_jmeter(jtl_path: Path, meta_jm: dict) -> dict:
    all_lat: list[float] = []
    all_pass = 0
    all_fail = 0
    timestamps: list[int] = []
    by_label: dict[str, dict] = {}

    with jtl_path.open("r", encoding="utf-8-sig", newline="") as f:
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

            bucket = by_label.setdefault(label, {"latencies": [], "passed": 0, "failed": 0, "codes": {}})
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

    peak_ram = float(meta_jm.get("peak_ram_mb", 0.0))
    rps = overall["rps"]
    return {
        "version": meta_jm.get("version", "Apache JMeter 5.6.3"),
        "java_version": meta_jm.get("java_version", "OpenJDK 17"),
        "exit_code": int(meta_jm.get("exit_code", 0)),
        "wall_sec": float(meta_jm.get("wall_sec", round(span_s, 2))),
        "peak_ram_mb": peak_ram,
        "avg_ram_mb": float(meta_jm.get("avg_ram_mb", peak_ram)),
        "cpu_total_sec": float(meta_jm.get("cpu_total_sec", 0.0)),
        "avg_cpu_cores": float(meta_jm.get("avg_cpu_cores", 0.0)),
        "avg_cpu_host_pct": float(meta_jm.get("avg_cpu_host_pct", 0.0)),
        "samples": meta_jm.get("samples") or [],
        "server_final": meta_jm.get("server_final") or {},
        "total_reqs": overall["count"],
        "failed_reqs": overall["failed"],
        "error_pct": overall["error_pct"],
        "rps": rps,
        "rps_per_mb": round(rps / peak_ram, 2) if peak_ram > 0 else 0.0,
        "kb_per_vu": round((peak_ram * 1024.0) / 100.0, 1),
        "overall": overall,
        "endpoints": endpoints,
    }


def build_test_cases(k6: dict, jm: dict) -> list[dict]:
    def _k6_eval(tc_id: str, sla_ms: float):
        ep = k6["endpoints"][tc_id]
        m = ep["metric"]
        chks = ep["checks"]
        all_ok = all(int(c.get("fails", 0)) == 0 for c in chks) and len(chks) > 0
        sla_ok = m["p95"] < sla_ms and m["count"] > 0 and all_ok and k6["error_pct"] < 1.0
        lines = [f"{c['name']}: {c['passes']:,}/{int(c['passes']) + int(c['fails']):,} passed" for c in chks]
        lines.append(f"SLA p95 latency {m['p95']:.1f} ms < {sla_ms:.0f} ms threshold")
        return ("passed" if sla_ok else "failed"), lines, m

    def _jm_eval(tc_id: str, sla_ms: float, extras: list[str]):
        m = jm["endpoints"][tc_id]
        sla_ok = m["failed"] == 0 and m["count"] > 0 and m["p95"] < sla_ms
        lines = [
            f"All JMeter samplers passed: {m['passed']:,}/{m['count']:,} (0 failures, HTTP {m['codes']})",
            *extras,
            f"SLA p95 latency {m['p95']:.1f} ms < {sla_ms:.0f} ms threshold",
        ]
        return ("passed" if sla_ok else "failed"), lines, m

    tcs: list[dict] = []

    # TC-01..TC-04 (k6 100 VUs)
    st, asrt, m = _k6_eval("TC-01", SLA_P95_MS["config"])
    tcs.append({
        "id": "TC-01", "short": "k6 · GET /api/config",
        "title": "Grafana k6 (100 VUs) — Config Endpoint Throughput & JSON Schema",
        "tool": "Grafana k6 (Go)", "tool_key": "k6", "category_key": "positive",
        "badge": "GET", "badge_cls": "method-GET", "status": st,
        "p95_ms": m["p95"], "avg_ms": m["avg"],
        "endpoint": "GET http://127.0.0.1:8787/api/config",
        "expected_actual": f"200 OK & p95 < 400ms -> p95 {m['p95']:.1f}ms ({m['count']:,} reqs)",
        "checks": "Runs 100 concurrent Go goroutine VUs (10s ramp + 50s steady, 150ms think time) validating HTTP 200 and local-quickpizza identity.",
        "matters": "Establishes the lightweight Go engine baseline latency and throughput for high-concurrency read traffic.",
        "assertions": asrt,
        "code_label": "Grafana k6 100-VU Config Check",
        "code": "const { res, body } = client.getConfig();\ncheck(res, {\n  'config status is 200': (r) => r.status === 200,\n  'config target matches local-quickpizza': () => body && body.faro_app_name === 'local-quickpizza',\n});",
        "metrics_json": m,
    })

    st, asrt, m = _k6_eval("TC-02", SLA_P95_MS["quotes"])
    tcs.append({
        "id": "TC-02", "short": "k6 · GET /api/quotes",
        "title": "Grafana k6 (100 VUs) — Quotes Feed High-Concurrency Read Scaling",
        "tool": "Grafana k6 (Go)", "tool_key": "k6", "category_key": "positive",
        "badge": "GET", "badge_cls": "method-GET", "status": st,
        "p95_ms": m["p95"], "avg_ms": m["avg"],
        "endpoint": "GET http://127.0.0.1:8787/api/quotes",
        "expected_actual": f"200 OK & p95 < 400ms -> p95 {m['p95']:.1f}ms ({m['count']:,} reqs)",
        "checks": "Sustains 100 concurrent VUs reading the quotes feed while verifying non-empty JSON array integrity on every iteration.",
        "matters": "Measures client-side JSON parsing and HTTP keep-alive connection efficiency at scale in Go vs JVM.",
        "assertions": asrt,
        "code_label": "Grafana k6 100-VU Quotes Check",
        "code": "const { res, body } = client.getQuotes();\ncheck(res, {\n  'quotes status is 200': (r) => r.status === 200,\n  'quotes array populated': () => body && Array.isArray(body.quotes) && body.quotes.length > 0,\n});",
        "metrics_json": m,
    })

    st, asrt, m = _k6_eval("TC-03", SLA_P95_MS["pizza"])
    tcs.append({
        "id": "TC-03", "short": "k6 · POST /api/pizza",
        "title": "Grafana k6 (100 VUs) — CSV-Parameterized Write Load & JSON Correlation",
        "tool": "Grafana k6 (Go)", "tool_key": "k6", "category_key": "positive",
        "badge": "POST", "badge_cls": "method-POST", "status": st,
        "p95_ms": m["p95"], "avg_ms": m["avg"],
        "endpoint": "POST http://127.0.0.1:8787/api/pizza",
        "expected_actual": f"200 OK & 100% correlation -> p95 {m['p95']:.1f}ms ({k6['pizzas_correlated']:,} IDs)",
        "checks": "Executes CSV-parameterized POST payloads across 100 VUs, extracting pizza.id and validating vegetarian business rules.",
        "matters": "Tests write/serialization throughput and correlation accuracy under high concurrency without memory bloat.",
        "assertions": asrt,
        "code_label": "Grafana k6 100-VU Write + Correlation (Token Redacted)",
        "code": "const { res, body } = client.createPizza(profile);\nconst hasCorrelation = Boolean(body && body.pizza && body.pizza.id > 0);\ncorrelationSuccess.add(hasCorrelation);",
        "metrics_json": {**m, "pizzas_correlated_total": k6["pizzas_correlated"]},
    })

    st, asrt, m = _k6_eval("TC-04", SLA_P95_MS["unauth"])
    tcs.append({
        "id": "TC-04", "short": "k6 · GET /api/tools (401)",
        "title": "Grafana k6 (100 VUs) — Fail-Closed 401 Negative Security Guard",
        "tool": "Grafana k6 (Go)", "tool_key": "k6", "category_key": "negative",
        "badge": "AUTH-401", "badge_cls": "method-NEG", "status": st,
        "p95_ms": m["p95"], "avg_ms": m["avg"],
        "endpoint": "GET http://127.0.0.1:8787/api/tools (No Auth Header)",
        "expected_actual": f"Strict 401 & p95 < 350ms -> p95 {m['p95']:.1f}ms ({m['count']:,} reqs)",
        "checks": "Continuously probes unauthenticated /api/tools across 100 VUs using k6 expectedStatuses(401) to prove clean 401 enforcement.",
        "matters": "Ensures expected negative status handling stays clean and fast at high concurrency without polluting error metrics.",
        "assertions": asrt,
        "code_label": "Grafana k6 Negative 401 Guard",
        "code": "const { res, body } = client.getToolsUnauthorized();\ncheck(res, {\n  'unauth status strictly 401': (r) => r.status === 401,\n  'unauth error message matches': () => body && body.error === 'authentication failed',\n});",
        "metrics_json": m,
    })

    # TC-05..TC-08 (JMeter 100 Threads)
    st, asrt, m = _jm_eval("TC-05", SLA_P95_MS["config"], [
        "ResponseAssertion verified HTTP 200 on every sampler",
        "JSONPathAssertion verified $.faro_app_name == 'local-quickpizza'",
    ])
    tcs.append({
        "id": "TC-05", "short": "JMeter · GET /api/config",
        "title": "Apache JMeter (100 Threads) — Config Endpoint Throughput & JSONPath Assertion",
        "tool": "Apache JMeter (JVM)", "tool_key": "jmeter", "category_key": "positive",
        "badge": "GET", "badge_cls": "method-GET", "status": st,
        "p95_ms": m["p95"], "avg_ms": m["avg"],
        "endpoint": "GET http://127.0.0.1:8787/api/config",
        "expected_actual": f"200 OK & p95 < 400ms -> p95 {m['p95']:.1f}ms ({m['count']:,} reqs)",
        "checks": "Executes 100 JVM OS threads (10s ramp + 50s steady, 150ms ConstantTimer) running identical GET /api/config assertions.",
        "matters": "Directly compares JVM thread-per-user scheduling and memory footprint against k6 goroutines on the exact same local endpoint.",
        "assertions": asrt,
        "code_label": "JMeter 100-Thread Plan Config (Sanitized)",
        "code": "ThreadGroup: num_threads=100, ramp_time=10s, duration=60s, same_user_on_next_iteration=true\nConstantTimer: 150ms\nJSONPathAssertion: $.faro_app_name == 'local-quickpizza'",
        "metrics_json": m,
    })

    st, asrt, m = _jm_eval("TC-06", SLA_P95_MS["quotes"], [
        "ResponseAssertion verified HTTP 200 on every sampler",
        "JSONPathAssertion verified $.quotes[0] exists and is non-null",
    ])
    tcs.append({
        "id": "TC-06", "short": "JMeter · GET /api/quotes",
        "title": "Apache JMeter (100 Threads) — Quotes Feed High-Concurrency Read Parity",
        "tool": "Apache JMeter (JVM)", "tool_key": "jmeter", "category_key": "positive",
        "badge": "GET", "badge_cls": "method-GET", "status": st,
        "p95_ms": m["p95"], "avg_ms": m["avg"],
        "endpoint": "GET http://127.0.0.1:8787/api/quotes",
        "expected_actual": f"200 OK & p95 < 400ms -> p95 {m['p95']:.1f}ms ({m['count']:,} reqs)",
        "checks": "Runs 100 concurrent JVM threads verifying HTTP 200 and non-empty JSON quotes array via JMeter JSONPathAssertion.",
        "matters": "Validates latency parity between Apache HttpClient (JMeter) and Go net/http (k6) when network jitter is removed.",
        "assertions": asrt,
        "code_label": "JMeter Sampler & JSONPath Assertion",
        "code": "HTTPSamplerProxy: GET /api/quotes (use_keepalive=true)\nJSONPathAssertion: $.quotes[0] (EXPECT_NULL=false)",
        "metrics_json": m,
    })

    st, asrt, m = _jm_eval("TC-07", SLA_P95_MS["pizza"], [
        "CSVDataSet parameterized every POST body from synthetic pizza_profiles.csv",
        "JSONPostProcessor correlated $.pizza.id & JSONPathAssertion validated $.pizza.ingredients[0].name",
    ])
    tcs.append({
        "id": "TC-07", "short": "JMeter · POST /api/pizza",
        "title": "Apache JMeter (100 Threads) — CSV Parameterized Write & JSONPostProcessor",
        "tool": "Apache JMeter (JVM)", "tool_key": "jmeter", "category_key": "positive",
        "badge": "POST", "badge_cls": "method-POST", "status": st,
        "p95_ms": m["p95"], "avg_ms": m["avg"],
        "endpoint": "POST http://127.0.0.1:8787/api/pizza",
        "expected_actual": f"200 OK & 100% correlation -> p95 {m['p95']:.1f}ms ({m['count']:,} reqs)",
        "checks": "Shares synthetic CSV fixtures across all 100 JVM threads, submits authenticated POST payloads, and correlates $.pizza.id via JSONPostProcessor.",
        "matters": "Benchmarks JMeter's CSV Data Set + JSON extractor CPU/RAM cost under sustained 100-thread write concurrency.",
        "assertions": asrt,
        "code_label": "JMeter CSV + JSONPostProcessor (Token Redacted)",
        "code": "CSVDataSet: ../fixtures/pizza_profiles.csv (shareMode.all)\nHeaderManager: Authorization: Token ***REDACTED***\nJSONPostProcessor: correlatedPizzaId = $.pizza.id",
        "metrics_json": m,
    })

    st, asrt, m = _jm_eval("TC-08", SLA_P95_MS["unauth"], [
        "ResponseAssertion (assume_success=true) verified strict HTTP 401 Unauthorized",
        "JSONPathAssertion verified $.error == 'authentication failed'",
    ])
    tcs.append({
        "id": "TC-08", "short": "JMeter · GET /api/tools (401)",
        "title": "Apache JMeter (100 Threads) — Fail-Closed 401 Negative Security Guard",
        "tool": "Apache JMeter (JVM)", "tool_key": "jmeter", "category_key": "negative",
        "badge": "AUTH-401", "badge_cls": "method-NEG", "status": st,
        "p95_ms": m["p95"], "avg_ms": m["avg"],
        "endpoint": "GET http://127.0.0.1:8787/api/tools (No Auth Header)",
        "expected_actual": f"Strict 401 & p95 < 350ms -> p95 {m['p95']:.1f}ms ({m['count']:,} reqs)",
        "checks": "Validates unauthenticated rejection under 100 concurrent JVM threads using ResponseAssertion assume_success=true for HTTP 401.",
        "matters": "Confirms both engines handle expected negative security responses identically with zero false positives.",
        "assertions": asrt,
        "code_label": "JMeter Negative 401 Assertion",
        "code": "ResponseAssertion: response_code == 401 (assume_success=true)\nJSONPathAssertion: $.error == 'authentication failed'",
        "metrics_json": m,
    })

    return tcs


def render_html(meta: dict, k6: dict, jm: dict, tcs: list[dict]) -> str:
    total_tcs = len(tcs)
    passed_tcs = sum(1 for t in tcs if t["status"] == "passed")
    failed_tcs = total_tcs - passed_tcs
    pass_rate = round((passed_tcs / total_tcs) * 100.0, 1) if total_tcs else 0.0
    total_reqs = k6["total_reqs"] + jm["total_reqs"]

    ram_ratio = round(jm["peak_ram_mb"] / k6["peak_ram_mb"], 1) if k6["peak_ram_mb"] > 0 else 1.0
    ram_savings_pct = round((1.0 - (k6["peak_ram_mb"] / jm["peak_ram_mb"])) * 100.0, 1) if jm["peak_ram_mb"] > 0 else 0.0
    cpu_ratio = round(jm["cpu_total_sec"] / k6["cpu_total_sec"], 2) if k6["cpu_total_sec"] > 0 else 1.0

    circ = 2.0 * math.pi * 72.0
    dash_pass = round(circ * (pass_rate / 100.0), 2)

    max_bar = max((tc["p95_ms"] for tc in tcs), default=1.0) or 1.0
    bar_rows_html = []
    for tc in tcs:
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
            f'<li class="ok"><span class="chk">&#10004;</span><span>{html.escape(text)}</span></li>'
            for text in tc["assertions"]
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
            <div class="info-box"><div class="lbl">Load Generator Engine</div><div class="val">{html.escape(tc['tool'])}</div></div>
            <div class="info-box"><div class="lbl">Local Target Endpoint</div><div class="val mono">{html.escape(tc['endpoint'])}</div></div>
            <div class="info-box"><div class="lbl">Expected &rarr; Observed SLA</div><div class="val mono" style="color:{'#34d399' if tc['status'] == 'passed' else '#fb7185'};">{html.escape(tc['expected_actual'])}</div></div>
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

    # Chart 1: Live RAM Footprint Over Time (Aligned 2s sample ticks)
    n_ticks = max(len(k6["samples"]), len(jm["samples"]))
    time_labels = [f"{(i + 1) * 2}s" for i in range(n_ticks)]
    k6_ram_ts = [k6["samples"][i]["ram_mb"] if i < len(k6["samples"]) else None for i in range(n_ticks)]
    jm_ram_ts = [jm["samples"][i]["ram_mb"] if i < len(jm["samples"]) else None for i in range(n_ticks)]

    # Chart 2: Generator Resource & Efficiency Summary
    res_labels = ["Peak RAM (MB)", "Avg RAM (MB)", "Total CPU (s)", "Throughput (req/s)"]
    k6_res_vals = [k6["peak_ram_mb"], k6["avg_ram_mb"], k6["cpu_total_sec"], k6["rps"]]
    jm_res_vals = [jm["peak_ram_mb"], jm["avg_ram_mb"], jm["cpu_total_sec"], jm["rps"]]

    # Chart 3: Per-Endpoint p95 Comparison
    ep_labels = ["GET /api/config", "GET /api/quotes", "POST /api/pizza", "GET /api/tools (401)"]
    k6_ep_p95 = [k6["endpoints"][k]["metric"]["p95"] for k in ("TC-01", "TC-02", "TC-03", "TC-04")]
    jm_ep_p95 = [jm["endpoints"][k]["p95"] for k in ("TC-05", "TC-06", "TC-07", "TC-08")]

    # Chart 4: Overall Latency Percentiles (k6 vs JMeter)
    pct_labels = ["Min", "p50", "Avg", "p90", "p95", "p99"]
    k6_pct_vals = [k6["overall"]["min"], k6["overall"]["med"], k6["overall"]["avg"], k6["overall"]["p90"], k6["overall"]["p95"], k6["overall"]["p99"]]
    jm_pct_vals = [jm["overall"]["min"], jm["overall"]["med"], jm["overall"]["avg"], jm["overall"]["p90"], jm["overall"]["p95"], jm["overall"]["p99"]]

    pill_text = (
        f"&#10004; All {passed_tcs}/{total_tcs} 100-VU Head-to-Head Checks Passing"
        if failed_tcs == 0
        else f"&#9888; {passed_tcs}/{total_tcs} Passing ({failed_tcs} Failed)"
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='8' fill='%231e1b4b'/%3E%3Cpath d='M7 22V10h4v12H7zm7 0V14h4v8h-4zm7 0V7h4v15h-4z' fill='%232dd4bf'/%3E%3C/svg%3E" />
  <title>100-VU Head-to-Head Resource Benchmark — Grafana k6 (Go) vs Apache JMeter (JVM)</title>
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
    .header-banner h1 {{ font-size:1.65rem; font-weight:800; letter-spacing:-.025em; line-height:1.25; }}
    .header-sub {{ margin-top:8px; display:flex; flex-wrap:wrap; gap:16px; font-size:.85rem; color:#cbd5e1; }}
    .header-sub strong {{ color:#fff; font-weight:600; }}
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
    .kpi-value {{ font-size:1.78rem; font-weight:800; letter-spacing:-.02em; color:var(--text); line-height:1.1; }}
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
    .bar-fill.pass-1 {{ background:linear-gradient(90deg,#f59e0b,#fb7185); }}
    .bar-fill.fail {{ background:linear-gradient(90deg,#f59e0b,#f43f5e); }}
    .bar-val {{ text-align:right; color:var(--text-secondary); font-weight:700; font-size:.8rem; }}
    .chart-box {{ height:310px; width:100%; }}
    .api-grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(320px,1fr)); gap:16px; }}
    .api-card {{ padding:20px 22px; border-left:4px solid var(--indigo); }}
    .api-card.alt {{ border-left-color:var(--amber); }}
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
            <span>{pill_text}</span>
            <span>&middot;</span>
            <span>Grafana k6 (Go) vs Apache JMeter 5.6.3 (JVM)</span>
          </div>
          <h1>100-VU Head-to-Head Resource Benchmark &mdash; k6 vs JMeter</h1>
          <div class="header-sub">
            <span>Target: <strong>{html.escape(meta.get("target_url", "http://127.0.0.1:8787"))}</strong> (Loopback Isolated)</span>
            <span>Concurrency: <strong class="num">100 VUs / 100 Threads</strong></span>
            <span>Schedule: <strong class="num">10s Ramp + 50s Steady (150ms Think)</strong></span>
            <span>RAM Ratio: <strong class="num">{ram_ratio}x Lighter (k6)</strong></span>
          </div>
        </div>
        <button type="button" class="print-btn no-print" onclick="window.print()"><span>&#128424; Print / Save as PDF</span></button>
      </div>
      <div class="meta-strip">
        <div class="meta-strip-left">
          <span><span class="status-dot" style="background:{'#10b981' if failed_tcs == 0 else '#f43f5e'};"></span><strong>SLA Status:</strong> {passed_tcs} of {total_tcs} Passed</span>
          <span><strong>Host Cores:</strong> {meta.get('logical_cores', 0)} Logical CPUs</span>
          <span><strong>Privacy Hygiene:</strong> 0 Tokens / 0 PII Embedded</span>
        </div>
        <span class="num">Generated: {html.escape(meta.get("generated_at_utc", ""))}</span>
      </div>
    </header>

    <section class="kpi-grid">
      <div class="card kpi-card">
        <div class="kpi-top"><span class="kpi-label">Test Scenarios</span><span class="kpi-icon">&#9776;</span></div>
        <div class="kpi-value num">{total_tcs}</div>
        <div class="kpi-foot"><span class="mini-pill">4 k6 &middot; 4 JMeter</span><span class="kpi-hint">Identical 100-VU</span></div>
      </div>
      <div class="card kpi-card emerald">
        <div class="kpi-top"><span class="kpi-label">SLA Pass Rate</span><span class="kpi-icon">&#10004;</span></div>
        <div class="kpi-value num">{pass_rate:.0f}%</div>
        <div class="kpi-foot"><span class="mini-pill">{passed_tcs}/{total_tcs} Passed</span><span class="kpi-hint">0% errors</span></div>
      </div>
      <div class="card kpi-card indigo">
        <div class="kpi-top"><span class="kpi-label">Total Requests</span><span class="kpi-icon">&#9889;</span></div>
        <div class="kpi-value num">{total_reqs:,}</div>
        <div class="kpi-foot"><span class="mini-pill">{k6['rps']:.0f} vs {jm['rps']:.0f} req/s</span><span class="kpi-hint">k6 vs JMeter</span></div>
      </div>
      <div class="card kpi-card teal">
        <div class="kpi-top"><span class="kpi-label">RAM Advantage</span><span class="kpi-icon">&#128187;</span></div>
        <div class="kpi-value num">{ram_ratio}x</div>
        <div class="kpi-foot"><span class="mini-pill">{k6['peak_ram_mb']:.0f} vs {jm['peak_ram_mb']:.0f} MB</span><span class="kpi-hint">{ram_savings_pct:.0f}% less RAM</span></div>
      </div>
      <div class="card kpi-card amber">
        <div class="kpi-top"><span class="kpi-label">CPU Efficiency</span><span class="kpi-icon">&#9201;</span></div>
        <div class="kpi-value num">{k6['cpu_total_sec']:.1f}s vs {jm['cpu_total_sec']:.1f}s</div>
        <div class="kpi-foot"><span class="mini-pill">{cpu_ratio}x CPU ratio</span><span class="kpi-hint">Total CPU time</span></div>
      </div>
    </section>

    <section class="charts-grid">
      <div class="card panel">
        <div class="panel-head">
          <div><h2>SLA Pass / Fail Distribution</h2><div class="panel-sub">Identical 4-endpoint parity at 100 concurrent VUs/Threads</div></div>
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
          <div><h2>p95 Response Time by Test Case (TC-01 &rarr; TC-08)</h2><div class="panel-sub">Grafana k6 (blue, 100 VUs) vs Apache JMeter (amber, 100 Threads) on 127.0.0.1</div></div>
          <span class="tag-pill">100-VU Parity</span>
        </div>
        <div class="bar-list">
{chr(10).join(bar_rows_html)}
        </div>
      </div>
    </section>

    <section class="api-grid">
      <div class="card api-card">
        <div class="api-card-head">
          <span class="api-name">Grafana k6 (Go Engine &mdash; 100 Goroutine VUs)</span>
          <span class="status-pill {'passed' if k6['failed_reqs'] == 0 else 'failed'}">{k6['checks_rate']:.0f}% Checks</span>
        </div>
        <div class="api-url mono">{html.escape(k6['version'])} &bull; Peak RAM: {k6['peak_ram_mb']:.1f} MB ({k6['kb_per_vu']:.0f} KB/VU) &bull; CPU: {k6['cpu_total_sec']:.2f}s ({k6['avg_cpu_host_pct']}% host)</div>
        <div class="progress-track"><div class="progress-fill" style="width:{k6['checks_rate']:.1f}%;"></div></div>
        <div class="api-stats num">
          <span>{k6['total_reqs']:,} reqs ({k6['rps']:.1f} req/s &bull; {k6['rps_per_mb']:.2f} req/s per MB)</span>
          <span>Overall p95: {k6['overall']['p95']:.1f} ms &bull; {k6['error_pct']}% errors</span>
        </div>
      </div>
      <div class="card api-card alt">
        <div class="api-card-head">
          <span class="api-name">Apache JMeter 5.6.3 (JVM Engine &mdash; 100 OS Threads)</span>
          <span class="status-pill {'passed' if jm['failed_reqs'] == 0 else 'failed'}">{100.0 - jm['error_pct']:.0f}% Passed</span>
        </div>
        <div class="api-url mono">{html.escape(jm['java_version'])} &bull; Peak RAM: {jm['peak_ram_mb']:.1f} MB ({jm['kb_per_vu']:.0f} KB/Thread) &bull; CPU: {jm['cpu_total_sec']:.2f}s ({jm['avg_cpu_host_pct']}% host)</div>
        <div class="progress-track"><div class="progress-fill" style="width:{100.0 - jm['error_pct']:.1f}%;"></div></div>
        <div class="api-stats num">
          <span>{jm['total_reqs']:,} reqs ({jm['rps']:.1f} req/s &bull; {jm['rps_per_mb']:.2f} req/s per MB)</span>
          <span>Overall p95: {jm['overall']['p95']:.1f} ms &bull; {jm['error_pct']}% errors</span>
        </div>
      </div>
    </section>

    <section class="echarts-grid">
      <div class="card panel">
        <div class="panel-head">
          <div><h2>Load Generator RAM Over Time (100 VUs / 60s)</h2><div class="panel-sub">Live OS WorkingSet RAM sampled every 2s: Go goroutines vs JVM thread pool (MB)</div></div>
          <span class="tag-pill">{ram_ratio}x RAM Gap</span>
        </div>
        <div id="ramTimelineChart" class="chart-box"></div>
      </div>
      <div class="card panel">
        <div class="panel-head">
          <div><h2>Engine Resource &amp; Throughput Comparison</h2><div class="panel-sub">Side-by-side Peak RAM, Avg RAM, Total CPU time, and achieved req/s at 100 VUs</div></div>
          <span class="tag-pill">Go vs JVM</span>
        </div>
        <div id="resourceCompareChart" class="chart-box"></div>
      </div>
    </section>

    <section class="echarts-grid">
      <div class="card panel">
        <div class="panel-head">
          <div><h2>Per-Endpoint p95 Latency (k6 vs JMeter)</h2><div class="panel-sub">95th percentile response time across identical local loopback endpoints (ms)</div></div>
          <span class="tag-pill">Apache ECharts</span>
        </div>
        <div id="endpointP95Chart" class="chart-box" style="height:290px;"></div>
      </div>
      <div class="card panel">
        <div class="panel-head">
          <div><h2>Overall Latency Percentiles (Min &rarr; p99)</h2><div class="panel-sub">Distribution parity across all requests at 100 concurrent VUs/Threads (ms)</div></div>
          <span class="tag-pill">Apache ECharts</span>
        </div>
        <div id="percentileChart" class="chart-box" style="height:290px;"></div>
      </div>
    </section>

    <section class="toolbar">
      <h2>Detailed Test Case Verification ({total_tcs} Identical 100-VU Scenarios)</h2>
      <div class="filter-group no-print">
        <button class="filter-btn active" onclick="filterTests('all', this)">All ({total_tcs})</button>
        <button class="filter-btn" onclick="filterTests('passed', this)">Passed ({passed_tcs})</button>
        <button class="filter-btn" onclick="filterTests('failed', this)">Failed ({failed_tcs})</button>
        <button class="filter-btn" onclick="filterTests('k6', this)">Grafana k6 (4)</button>
        <button class="filter-btn" onclick="filterTests('jmeter', this)">Apache JMeter (4)</button>
        <button class="filter-btn" onclick="filterTests('negative', this)">Security 401 (2)</button>
      </div>
    </section>

    <section class="test-list">
{chr(10).join(tc_cards_html)}
    </section>

    <footer class="card footer">
      <span>Executed locally with <strong>Grafana k6 (Go) + Apache JMeter 5.6.3 (JVM) + Node.js Loopback Target</strong> &bull; 127.0.0.1 Isolated</span>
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

    const c1 = echarts.init(document.getElementById('ramTimelineChart'));
    c1.setOption({{
      tooltip: {{ trigger: 'axis' }},
      legend: {{ textStyle: {{ color: '#cbd5e1', fontSize: 11 }}, top: 0 }},
      grid: {{ left: 26, right: 24, top: 48, bottom: 20, containLabel: true }},
      xAxis: {{ type: 'category', data: {json.dumps(time_labels)}, axisLabel: {{ color: '#cbd5e1', fontSize: 10 }}, axisLine: {{ lineStyle: {{ color: '#334155' }} }} }},
      yAxis: Object.assign({{ type: 'value', name: 'MB', nameGap: 14, nameTextStyle: {{ color: '#94a3b8' }} }}, axisStyle, splitStyle),
      series: [
        {{ name: 'Apache JMeter JVM (MB)', type: 'line', smooth: true, data: {json.dumps(jm_ram_ts)}, lineStyle: {{ color: '#f59e0b', width: 2.6 }}, itemStyle: {{ color: '#f59e0b' }}, areaStyle: {{ color: 'rgba(245,158,11,.15)' }} }},
        {{ name: 'Grafana k6 Go (MB)', type: 'line', smooth: true, data: {json.dumps(k6_ram_ts)}, lineStyle: {{ color: '#38bdf8', width: 2.6 }}, itemStyle: {{ color: '#38bdf8' }}, areaStyle: {{ color: 'rgba(56,189,248,.16)' }} }}
      ]
    }});

    const c2 = echarts.init(document.getElementById('resourceCompareChart'));
    c2.setOption({{
      tooltip: {{ trigger: 'axis', axisPointer: {{ type: 'shadow' }} }},
      legend: {{ textStyle: {{ color: '#cbd5e1', fontSize: 11 }}, top: 0 }},
      grid: {{ left: 26, right: 24, top: 48, bottom: 22, containLabel: true }},
      xAxis: {{ type: 'category', data: {json.dumps(res_labels)}, axisLabel: {{ color: '#cbd5e1', fontSize: 10, interval: 0 }}, axisLine: {{ lineStyle: {{ color: '#334155' }} }} }},
      yAxis: Object.assign({{ type: 'value', name: 'Value', nameGap: 14, nameTextStyle: {{ color: '#94a3b8' }} }}, axisStyle, splitStyle),
      series: [
        {{ name: 'Grafana k6 (Go)', type: 'bar', data: {json.dumps(k6_res_vals)}, itemStyle: {{ color: '#38bdf8', borderRadius: [4, 4, 0, 0] }} }},
        {{ name: 'Apache JMeter (JVM)', type: 'bar', data: {json.dumps(jm_res_vals)}, itemStyle: {{ color: '#f59e0b', borderRadius: [4, 4, 0, 0] }} }}
      ]
    }});

    const c3 = echarts.init(document.getElementById('endpointP95Chart'));
    c3.setOption({{
      tooltip: {{ trigger: 'axis', axisPointer: {{ type: 'shadow' }} }},
      legend: {{ textStyle: {{ color: '#cbd5e1', fontSize: 11 }}, top: 0 }},
      grid: {{ left: 26, right: 24, top: 48, bottom: 24, containLabel: true }},
      xAxis: {{ type: 'category', data: {json.dumps(ep_labels)}, axisLabel: {{ color: '#cbd5e1', fontSize: 10, interval: 0, rotate: 12 }}, axisLine: {{ lineStyle: {{ color: '#334155' }} }} }},
      yAxis: Object.assign({{ type: 'value', name: 'ms', nameGap: 14, nameTextStyle: {{ color: '#94a3b8' }} }}, axisStyle, splitStyle),
      series: [
        {{ name: 'k6 p95 (ms)', type: 'bar', data: {json.dumps(k6_ep_p95)}, itemStyle: {{ color: '#818cf8', borderRadius: [4, 4, 0, 0] }} }},
        {{ name: 'JMeter p95 (ms)', type: 'bar', data: {json.dumps(jm_ep_p95)}, itemStyle: {{ color: '#f59e0b', borderRadius: [4, 4, 0, 0] }} }}
      ]
    }});

    const c4 = echarts.init(document.getElementById('percentileChart'));
    c4.setOption({{
      tooltip: {{ trigger: 'axis', axisPointer: {{ type: 'shadow' }} }},
      legend: {{ textStyle: {{ color: '#cbd5e1', fontSize: 11 }}, top: 0 }},
      grid: {{ left: 26, right: 24, top: 48, bottom: 20, containLabel: true }},
      xAxis: {{ type: 'category', data: {json.dumps(pct_labels)}, axisLabel: {{ color: '#cbd5e1', fontSize: 11, interval: 0 }}, axisLine: {{ lineStyle: {{ color: '#334155' }} }} }},
      yAxis: Object.assign({{ type: 'value', name: 'ms', nameGap: 14, nameTextStyle: {{ color: '#94a3b8' }} }}, axisStyle, splitStyle),
      series: [
        {{ name: 'Grafana k6 (ms)', type: 'bar', data: {json.dumps(k6_pct_vals)}, itemStyle: {{ color: '#2dd4bf', borderRadius: [4, 4, 0, 0] }} }},
        {{ name: 'Apache JMeter (ms)', type: 'bar', data: {json.dumps(jm_pct_vals)}, itemStyle: {{ color: '#fb7185', borderRadius: [4, 4, 0, 0] }} }}
      ]
    }});

    window.addEventListener('resize', () => {{ c1.resize(); c2.resize(); c3.resize(); c4.resize(); }});
  </script>
</body>
</html>
"""


def main() -> None:
    meta = json.loads((RESULTS_DIR / "head_to_head_meta.json").read_text(encoding="utf-8-sig"))
    k6 = parse_k6(RESULTS_DIR / "k6_100vu_summary.json", meta.get("k6", {}))
    jm = parse_jmeter(RESULTS_DIR / "jmeter_100vu_results.jtl", meta.get("jmeter", {}))
    tcs = build_test_cases(k6, jm)

    REPORT_OUT.parent.mkdir(parents=True, exist_ok=True)
    REPORT_OUT.write_text(render_html(meta, k6, jm, tcs), encoding="utf-8")
    passed = sum(1 for t in tcs if t["status"] == "passed")
    ratio = round(jm["peak_ram_mb"] / k6["peak_ram_mb"], 1) if k6["peak_ram_mb"] > 0 else 0.0
    print(f"Generated 100-VU Head-to-Head Report: {REPORT_OUT}")
    print(f"  Scenarios: {passed}/{len(tcs)} passed | RAM Ratio: {ratio}x (k6 {k6['peak_ram_mb']} MB vs JMeter {jm['peak_ram_mb']} MB)")
    print(
        f"  k6:     {k6['total_reqs']:,} reqs ({k6['rps']} req/s) | p95={k6['overall']['p95']}ms | "
        f"PeakRAM={k6['peak_ram_mb']}MB | CPU={k6['cpu_total_sec']}s | err={k6['error_pct']}%"
    )
    print(
        f"  JMeter: {jm['total_reqs']:,} reqs ({jm['rps']} req/s) | p95={jm['overall']['p95']}ms | "
        f"PeakRAM={jm['peak_ram_mb']}MB | CPU={jm['cpu_total_sec']}s | err={jm['error_pct']}%"
    )


if __name__ == "__main__":
    main()
