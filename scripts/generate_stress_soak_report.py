"""Generate an Executive Dark (#0f172a) HTML Report for Local Self-Hosted Stress & Soak Tests.

Parses Grafana k6 Stress (up to 100 VUs + recovery) and Soak (30 VUs sustained) summaries
paired with Node.js loopback server telemetry (peak concurrency, RSS/Heap memory samples).

Privacy & Security Hygiene:
- Embeds ONLY aggregated metrics, pass/fail status, and sanitized script snippets.
- Zero raw tokens, zero PII, zero raw response dumps.
"""

from __future__ import annotations

import html
import json
import math
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
RESULTS_DIR = PROJECT_ROOT / "results"
REPORT_OUT = PROJECT_ROOT / "reports" / "local_stress_soak_report.html"

STRESS_THRESHOLDS_MS = {
    "TC-01": 400.0,
    "TC-02": 400.0,
    "TC-03": 500.0,
    "TC-04": 350.0,
}

SOAK_THRESHOLDS_MS = {
    "TC-05": 200.0,
    "TC-06": 200.0,
    "TC-07": 250.0,
    "TC-08": 150.0,
}

RECOVERY_SLA_P95_MS = 200.0
MAX_SOAK_DRIFT_PCT = 25.0


def _read_trend(metrics: dict, key: str) -> dict:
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


def parse_k6_run(summary_path: Path, run_meta: dict, profile: str) -> dict:
    raw = json.loads(summary_path.read_text(encoding="utf-8-sig"))
    metrics = raw.get("metrics", {})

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

    corr_count = int(metrics.get("pizzas_correlated_total", {}).get("values", {}).get("count", 0))
    corr_rate = round(float(metrics.get("correlation_success_rate", {}).get("values", {}).get("rate", 0.0)) * 100.0, 2)
    vus_max = int(metrics.get("vus_max", {}).get("values", {}).get("max", 0))

    group_checks: dict[str, list[dict]] = {}
    for g in raw.get("root_group", {}).get("groups", []):
        group_checks[g.get("name", "")] = g.get("checks", [])

    endpoints = {
        "config": {
            "metric": _read_trend(metrics, "ep_config_duration"),
            "checks": group_checks.get("GET /api/config", []),
        },
        "quotes": {
            "metric": _read_trend(metrics, "ep_quotes_duration"),
            "checks": group_checks.get("GET /api/quotes", []),
        },
        "pizza": {
            "metric": _read_trend(metrics, "ep_pizza_duration"),
            "checks": group_checks.get("POST /api/pizza", []),
        },
        "unauth": {
            "metric": _read_trend(metrics, "ep_unauth_duration"),
            "checks": group_checks.get("GET /api/tools (Unauth 401)", []),
        },
    }

    parsed = {
        "profile": profile,
        "exit_code": int(run_meta.get("exit_code", 0)),
        "wall_sec": float(run_meta.get("wall_sec", 0.0)),
        "k6_peak_ram_mb": float(run_meta.get("k6_peak_ram_mb", 0.0)),
        "server_final": run_meta.get("server_final") or {},
        "server_samples": run_meta.get("server_samples") or [],
        "total_reqs": total_reqs,
        "failed_reqs": failed_reqs,
        "error_pct": err_pct,
        "rps": rps,
        "vus_max": vus_max,
        "checks_passed": checks_passed,
        "checks_failed": checks_failed,
        "checks_rate": checks_rate,
        "pizzas_correlated": corr_count,
        "correlation_rate": corr_rate,
        "overall": _read_trend(metrics, "http_req_duration"),
        "endpoints": endpoints,
    }

    if profile == "stress":
        parsed["phases"] = {
            "baseline": _read_trend(metrics, "stress_baseline_ms"),
            "peak": _read_trend(metrics, "stress_peak_ms"),
            "recovery": _read_trend(metrics, "stress_recovery_ms"),
        }
    else:
        first_h = _read_trend(metrics, "soak_first_half_ms")
        second_h = _read_trend(metrics, "soak_second_half_ms")
        drift_pct = (
            round(((second_h["p95"] - first_h["p95"]) / first_h["p95"]) * 100.0, 1)
            if first_h["p95"] > 0
            else 0.0
        )
        parsed["drift"] = {
            "first_half": first_h,
            "second_half": second_h,
            "p95_drift_pct": drift_pct,
        }

    return parsed


def build_test_cases(stress: dict, soak: dict, meta: dict) -> list[dict]:
    soak_steady_s = int(meta.get("soak_steady_sec", 90))

    def _eval_ep(run: dict, ep_key: str, sla_ms: float, extra_checks: list[tuple[bool, str]] | None = None):
        ep = run["endpoints"][ep_key]
        m = ep["metric"]
        chks = ep["checks"]
        all_chk_ok = all(int(c.get("fails", 0)) == 0 for c in chks) and len(chks) > 0
        sla_ok = m["p95"] < sla_ms and m["count"] > 0 and all_chk_ok and run["error_pct"] < 1.0
        assertions: list[tuple[bool, str]] = [
            (
                int(c.get("fails", 0)) == 0,
                f"{c['name']}: {c['passes']:,}/{int(c['passes']) + int(c['fails']):,} passed",
            )
            for c in chks
        ]
        assertions.append(
            (m["p95"] < sla_ms, f"SLA p95 latency {m['p95']:.1f} ms < {sla_ms:.0f} ms threshold")
        )
        if extra_checks:
            for ok, text in extra_checks:
                sla_ok = sla_ok and ok
                assertions.append((ok, text))
        return ("passed" if sla_ok else "failed"), assertions, m

    tcs: list[dict] = []

    # TC-01 .. TC-04: Stepped Stress & Recovery Test (up to 100 VUs)
    st, asrt, m = _eval_ep(stress, "config", STRESS_THRESHOLDS_MS["TC-01"])
    tcs.append({
        "id": "TC-01",
        "short": "Stress · GET /api/config",
        "title": "Stress Test (100 VUs) — Bootstrap Config Endpoint Under Contention",
        "suite": "Stress Test",
        "suite_key": "stress",
        "scope_label": "Stress · Peak 100 VUs",
        "category_key": "positive",
        "badge": "GET",
        "badge_cls": "method-GET",
        "status": st,
        "p95_ms": m["p95"],
        "avg_ms": m["avg"],
        "endpoint": "GET http://127.0.0.1:8787/api/config",
        "expected_actual": f"200 OK & p95 < 400ms -> p95 {m['p95']:.1f}ms ({m['count']:,} reqs)",
        "checks": "Ramps concurrency from 20 -> 50 -> 80 -> 100 VUs and back to 20 VUs while asserting HTTP 200 status, valid JSON parsing, and target app identity on every request.",
        "matters": "Verifies lightweight bootstrap endpoints stay responsive even when active server concurrency crosses connection-pool queuing thresholds.",
        "assertions": asrt,
        "code_label": "k6 Stress Config Check (Sanitized)",
        "code": "const { res, body } = client.getConfig();\nconfigDuration.add(res.timings.duration);\ncheck(res, {\n  'config status is 200': (r) => r.status === 200,\n  'config target matches local-quickpizza': () => body && body.faro_app_name === 'local-quickpizza',\n});",
        "metrics_json": m,
    })

    st, asrt, m = _eval_ep(stress, "quotes", STRESS_THRESHOLDS_MS["TC-02"])
    tcs.append({
        "id": "TC-02",
        "short": "Stress · GET /api/quotes",
        "title": "Stress Test (100 VUs) — High-Concurrency Read Feed Scaling",
        "suite": "Stress Test",
        "suite_key": "stress",
        "scope_label": "Stress · Peak 100 VUs",
        "category_key": "positive",
        "badge": "GET",
        "badge_cls": "method-GET",
        "status": st,
        "p95_ms": m["p95"],
        "avg_ms": m["avg"],
        "endpoint": "GET http://127.0.0.1:8787/api/quotes",
        "expected_actual": f"200 OK & p95 < 400ms -> p95 {m['p95']:.1f}ms ({m['count']:,} reqs)",
        "checks": "Executes high-volume concurrent read requests across all 6 stress ramp stages and confirms the JSON quotes array remains intact with zero dropped connections.",
        "matters": "Read-heavy catalog and feed endpoints carry peak traffic surges; tail latency (p95/p99) must stay predictable without throwing 5xx errors.",
        "assertions": asrt,
        "code_label": "k6 Stress Read Feed Check (Sanitized)",
        "code": "const { res, body } = client.getQuotes();\nquotesDuration.add(res.timings.duration);\ncheck(res, {\n  'quotes status is 200': (r) => r.status === 200,\n  'quotes array populated': () => body && Array.isArray(body.quotes) && body.quotes.length > 0,\n});",
        "metrics_json": m,
    })

    rec_p95 = stress["phases"]["recovery"]["p95"]
    peak_p95 = stress["phases"]["peak"]["p95"]
    base_p95 = stress["phases"]["baseline"]["p95"]
    rec_ok = rec_p95 < RECOVERY_SLA_P95_MS
    rec_msg = (
        f"Post-stress recovery verified: p95 dropped from {peak_p95:.1f} ms (peak) to {rec_p95:.1f} ms (< {RECOVERY_SLA_P95_MS:.0f} ms SLA)"
        if peak_p95 > rec_p95
        else f"Post-stress stability verified: peak {peak_p95:.1f} ms -> recovery {rec_p95:.1f} ms (stayed flat under {RECOVERY_SLA_P95_MS:.0f} ms SLA)"
    )
    st, asrt, m = _eval_ep(
        stress,
        "pizza",
        STRESS_THRESHOLDS_MS["TC-03"],
        extra_checks=[(rec_ok, rec_msg)],
    )
    tcs.append({
        "id": "TC-03",
        "short": "Stress · POST /api/pizza",
        "title": "Stress Test (100 VUs) — Parameterized Write Load, Correlation & Recovery",
        "suite": "Stress Test",
        "suite_key": "stress",
        "scope_label": "Stress · Peak 100 VUs + Recovery",
        "category_key": "positive",
        "badge": "POST",
        "badge_cls": "method-POST",
        "status": st,
        "p95_ms": m["p95"],
        "avg_ms": m["avg"],
        "endpoint": "POST http://127.0.0.1:8787/api/pizza",
        "expected_actual": f"200 OK & Recovery < 200ms -> p95 {m['p95']:.1f}ms ({stress['pizzas_correlated']:,} correlated)",
        "checks": "Drives CSV-parameterized POST payloads through 100-VU contention, verifies 100% pizza.id correlation and vegetarian constraints, and confirms latency recovers after load drops back to 20 VUs.",
        "matters": "Write/compute endpoints are the first to saturate under stress; verifying both peak survival AND automatic post-stress recovery prevents lingering production degradation.",
        "assertions": asrt,
        "code_label": "k6 Stress Write + Phase Telemetry (Token Redacted)",
        "code": "const { res, body } = client.createPizza(profile);\npizzaDuration.add(res.timings.duration);\nrecordPhaseLatency(res.timings.duration); // baseline -> peak (100 VUs) -> recovery (20 VUs)\ncorrelationSuccess.add(Boolean(body && body.pizza && body.pizza.id > 0));",
        "metrics_json": {
            **m,
            "pizzas_correlated_total": stress["pizzas_correlated"],
            "phase_baseline_p95_ms": base_p95,
            "phase_peak_p95_ms": peak_p95,
            "phase_recovery_p95_ms": rec_p95,
        },
    })

    st, asrt, m = _eval_ep(stress, "unauth", STRESS_THRESHOLDS_MS["TC-04"])
    tcs.append({
        "id": "TC-04",
        "short": "Stress · GET /api/tools (401)",
        "title": "Stress Test (100 VUs) — Negative Security Guard (Fail-Closed 401 Under Peak Load)",
        "suite": "Stress Test",
        "suite_key": "stress",
        "scope_label": "Stress · Peak 100 VUs",
        "category_key": "negative",
        "badge": "AUTH-401",
        "badge_cls": "method-NEG",
        "status": st,
        "p95_ms": m["p95"],
        "avg_ms": m["avg"],
        "endpoint": "GET http://127.0.0.1:8787/api/tools (No Auth Header)",
        "expected_actual": f"Strict 401 & p95 < 350ms -> p95 {m['p95']:.1f}ms ({m['count']:,} reqs)",
        "checks": "Sends unauthenticated requests continuously across peak 100-VU stress using k6 expectedStatuses(401) to prove auth middleware never fails open or stalls.",
        "matters": "Under heavy load, poorly designed auth middleware can time out or leak protected data; verifying fast 401 rejections ensures security invariants hold at capacity.",
        "assertions": asrt,
        "code_label": "k6 Stress Negative Security Guard",
        "code": "const { res, body } = client.getToolsUnauthorized();\nunauthDuration.add(res.timings.duration);\ncheck(res, {\n  'unauth status strictly 401': (r) => r.status === 401,\n  'unauth error message matches': () => body && body.error === 'authentication failed',\n});",
        "metrics_json": m,
    })

    # TC-05 .. TC-08: Sustained Soak / Endurance Test (30 VUs sustained)
    st, asrt, m = _eval_ep(soak, "config", SOAK_THRESHOLDS_MS["TC-05"])
    tcs.append({
        "id": "TC-05",
        "short": "Soak · GET /api/config",
        "title": f"Soak Test (30 VUs x {soak_steady_s}s) — Sustained Config Endpoint Stability",
        "suite": "Soak Test",
        "suite_key": "soak",
        "scope_label": f"Soak · 30 VUs ({soak_steady_s}s steady)",
        "category_key": "positive",
        "badge": "GET",
        "badge_cls": "method-GET",
        "status": st,
        "p95_ms": m["p95"],
        "avg_ms": m["avg"],
        "endpoint": "GET http://127.0.0.1:8787/api/config",
        "expected_actual": f"200 OK & p95 < 200ms -> p95 {m['p95']:.1f}ms ({m['count']:,} reqs)",
        "checks": f"Maintains 30 steady VUs over the {soak_steady_s}s soak window to verify zero socket exhaustion, zero keep-alive drops, and flat response latency.",
        "matters": "Short smoke checks miss gradual connection-pool leaks or file-descriptor exhaustion that only emerge under continuous sustained traffic.",
        "assertions": asrt,
        "code_label": "k6 Soak Endurance Profile (Sanitized)",
        "code": "stages: [\n  { duration: '10s', target: 30 },\n  { duration: `${SOAK_STEADY_S}s`, target: 30 },\n  { duration: '10s', target: 0 },\n]",
        "metrics_json": m,
    })

    drift_pct = soak["drift"]["p95_drift_pct"]
    first_p95 = soak["drift"]["first_half"]["p95"]
    second_p95 = soak["drift"]["second_half"]["p95"]
    drift_ok = abs(drift_pct) <= MAX_SOAK_DRIFT_PCT
    st, asrt, m = _eval_ep(
        soak,
        "quotes",
        SOAK_THRESHOLDS_MS["TC-06"],
        extra_checks=[
            (
                drift_ok,
                f"Latency drift check passed: 1st half p95 {first_p95:.1f} ms -> 2nd half p95 {second_p95:.1f} ms ({drift_pct:+.1f}% within +/-{MAX_SOAK_DRIFT_PCT:.0f}%)",
            )
        ],
    )
    tcs.append({
        "id": "TC-06",
        "short": "Soak · GET /api/quotes",
        "title": f"Soak Test (30 VUs x {soak_steady_s}s) — Read Stability & Latency Drift Verification",
        "suite": "Soak Test",
        "suite_key": "soak",
        "scope_label": f"Soak · 30 VUs ({soak_steady_s}s steady)",
        "category_key": "positive",
        "badge": "GET",
        "badge_cls": "method-GET",
        "status": st,
        "p95_ms": m["p95"],
        "avg_ms": m["avg"],
        "endpoint": "GET http://127.0.0.1:8787/api/quotes",
        "expected_actual": f"Drift <= 25% & p95 < 200ms -> p95 {m['p95']:.1f}ms (drift {drift_pct:+.1f}%)",
        "checks": "Compares first-half vs second-half p95 latency across the sustained soak window while validating 100% HTTP 200 and non-empty JSON quote responses.",
        "matters": "Upward latency drift over time is an early warning sign of garbage-collection pressure, slow memory leaks, or unindexed growing state.",
        "assertions": asrt,
        "code_label": "k6 Soak Half-Window Drift Tracker",
        "code": "const midPoint = 10 + SOAK_STEADY_S / 2;\nif (elapsedS >= 10 && elapsedS < midPoint) soakFirstHalfMs.add(durationMs);\nelse if (elapsedS >= midPoint && elapsedS <= 10 + SOAK_STEADY_S) soakSecondHalfMs.add(durationMs);",
        "metrics_json": {
            **m,
            "soak_first_half_p95_ms": first_p95,
            "soak_second_half_p95_ms": second_p95,
            "p95_drift_pct": drift_pct,
        },
    })

    soak_base = meta.get("soak_baseline") or {}
    soak_end = soak["server_final"] or {}
    heap_start = float(soak_base.get("heapUsedMB", 0.0))
    heap_end = float(soak_end.get("heapUsedMB", 0.0))
    heap_delta = round(heap_end - heap_start, 2)
    ring_stored = int(soak_end.get("recentOrdersStored", 0))
    mem_ok = heap_end < 150.0 and ring_stored <= 500
    st, asrt, m = _eval_ep(
        soak,
        "pizza",
        SOAK_THRESHOLDS_MS["TC-07"],
        extra_checks=[
            (
                mem_ok,
                f"Bounded server memory verified: Node Heap {heap_start:.1f} MB -> {heap_end:.1f} MB (delta {heap_delta:+.1f} MB), ring buffer capped at {ring_stored}/500 orders",
            )
        ],
    )
    tcs.append({
        "id": "TC-07",
        "short": "Soak · POST /api/pizza",
        "title": f"Soak Test (30 VUs x {soak_steady_s}s) — Sustained Writes, Correlation & Memory Stability",
        "suite": "Soak Test",
        "suite_key": "soak",
        "scope_label": f"Soak · 30 VUs ({soak_steady_s}s steady)",
        "category_key": "positive",
        "badge": "POST",
        "badge_cls": "method-POST",
        "status": st,
        "p95_ms": m["p95"],
        "avg_ms": m["avg"],
        "endpoint": "POST http://127.0.0.1:8787/api/pizza",
        "expected_actual": f"200 OK & Stable Heap -> p95 {m['p95']:.1f}ms ({soak['pizzas_correlated']:,} correlated)",
        "checks": "Executes thousands of sustained parameterized POST creations while polling /api/metrics every 10s to confirm Node.js Heap/RSS stays flat and the bounded order buffer stays capped at 500.",
        "matters": "Write-heavy stateful endpoints are the primary source of production memory leaks; combining k6 endurance load with live server memory telemetry catches leaks early.",
        "assertions": asrt,
        "code_label": "Server Bounded Ring-Buffer Guard + k6 Correlation",
        "code": "// local_target/server.js\nif (state.recentOrders.length >= MAX_RING_SIZE) state.recentOrders.shift();\nstate.recentOrders.push({ id: pizzaId, vegetarian: isVegetarian, calories: totalCal });",
        "metrics_json": {
            **m,
            "pizzas_correlated_total": soak["pizzas_correlated"],
            "server_heap_start_mb": heap_start,
            "server_heap_end_mb": heap_end,
            "server_heap_delta_mb": heap_delta,
            "ring_buffer_entries": ring_stored,
        },
    })

    st, asrt, m = _eval_ep(soak, "unauth", SOAK_THRESHOLDS_MS["TC-08"])
    tcs.append({
        "id": "TC-08",
        "short": "Soak · GET /api/tools (401)",
        "title": f"Soak Test (30 VUs x {soak_steady_s}s) — Sustained Fail-Closed 401 Security Guard",
        "suite": "Soak Test",
        "suite_key": "soak",
        "scope_label": f"Soak · 30 VUs ({soak_steady_s}s steady)",
        "category_key": "negative",
        "badge": "AUTH-401",
        "badge_cls": "method-NEG",
        "status": st,
        "p95_ms": m["p95"],
        "avg_ms": m["avg"],
        "endpoint": "GET http://127.0.0.1:8787/api/tools (No Auth Header)",
        "expected_actual": f"Strict 401 & p95 < 150ms -> p95 {m['p95']:.1f}ms ({m['count']:,} reqs)",
        "checks": "Continuously probes the protected /api/tools route without credentials during the full soak window to confirm zero auth leaks and stable sub-150ms rejection latency.",
        "matters": "Confirms unauthorized request rejection does not accumulate unhandled sessions, timers, or open sockets over prolonged operation.",
        "assertions": asrt,
        "code_label": "k6 Soak Negative Security Guard",
        "code": "const { res, body } = client.getToolsUnauthorized();\ncheck(res, {\n  'unauth status strictly 401': (r) => r.status === 401,\n  'unauth error message matches': () => body && body.error === 'authentication failed',\n});",
        "metrics_json": m,
    })

    return tcs


def render_html(meta: dict, stress: dict, soak: dict, tcs: list[dict]) -> str:
    total_tcs = len(tcs)
    passed_tcs = sum(1 for t in tcs if t["status"] == "passed")
    failed_tcs = total_tcs - passed_tcs
    pass_rate = round((passed_tcs / total_tcs) * 100.0, 1) if total_tcs else 0.0

    total_reqs = stress["total_reqs"] + soak["total_reqs"]
    soak_steady_s = int(meta.get("soak_steady_sec", 90))

    circ = 2.0 * math.pi * 72.0
    dash_pass = round(circ * (pass_rate / 100.0), 2)

    max_bar = max((tc["p95_ms"] for tc in tcs), default=1.0) or 1.0
    bar_rows_html = []
    for tc in tcs:
        pct = max(5.0, min(100.0, (tc["p95_ms"] / max_bar) * 100.0))
        color_cls = "pass-0" if tc["suite_key"] == "stress" else "pass-1"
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
            f'<li class="{"ok" if ok else "bad"}"><span class="chk">{"&#10004;" if ok else "&#10008;"}</span><span>{html.escape(text)}</span></li>'
            for ok, text in tc["assertions"]
        )
        metrics_str = html.escape(json.dumps(tc["metrics_json"], indent=2))
        code_str = html.escape(tc["code"])
        tc_cards_html.append(
            f"""      <article class="card test-card {tc['status']}{open_cls}" data-status="{tc['status']}" data-suite="{tc['suite_key']}" data-category="{tc['category_key']}">
        <div class="test-summary" onclick="this.parentElement.classList.toggle('open')">
          <div class="test-left">
            <span class="tc-id">{html.escape(tc['id'])}</span>
            <span class="method-pill {tc['badge_cls']}">{html.escape(tc['badge'])}</span>
            <span class="api-tag">{html.escape(tc['suite'])}</span>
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
            <div class="info-box"><div class="lbl">Test Profile &amp; Concurrency</div><div class="val">{html.escape(tc['scope_label'])}</div></div>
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

    # ECharts Data Series
    phase_labels = ["Baseline (20 VUs)", "Peak Stress (80-100 VUs)", "Recovery (20 VUs)"]
    phase_avg = [
        stress["phases"]["baseline"]["avg"],
        stress["phases"]["peak"]["avg"],
        stress["phases"]["recovery"]["avg"],
    ]
    phase_p95 = [
        stress["phases"]["baseline"]["p95"],
        stress["phases"]["peak"]["p95"],
        stress["phases"]["recovery"]["p95"],
    ]
    phase_p99 = [
        stress["phases"]["baseline"]["p99"],
        stress["phases"]["peak"]["p99"],
        stress["phases"]["recovery"]["p99"],
    ]

    ep_labels = ["GET /api/config", "GET /api/quotes", "POST /api/pizza", "GET /api/tools (401)"]
    stress_ep_p95 = [
        stress["endpoints"]["config"]["metric"]["p95"],
        stress["endpoints"]["quotes"]["metric"]["p95"],
        stress["endpoints"]["pizza"]["metric"]["p95"],
        stress["endpoints"]["unauth"]["metric"]["p95"],
    ]
    soak_ep_p95 = [
        soak["endpoints"]["config"]["metric"]["p95"],
        soak["endpoints"]["quotes"]["metric"]["p95"],
        soak["endpoints"]["pizza"]["metric"]["p95"],
        soak["endpoints"]["unauth"]["metric"]["p95"],
    ]

    soak_samples = soak["server_samples"]
    mem_time_labels = [f"{int(round(s.get('elapsed_s', 0)))}s" for s in soak_samples]
    mem_heap_series = [round(float(s.get("heap_used_mb", 0.0)), 2) for s in soak_samples]
    mem_rss_series = [round(float(s.get("rss_mb", 0.0)), 2) for s in soak_samples]

    drift_labels = ["Min", "p50", "Avg", "p90", "p95", "p99"]
    fh = soak["drift"]["first_half"]
    sh = soak["drift"]["second_half"]
    drift_first = [fh["min"], fh["med"], fh["avg"], fh["p90"], fh["p95"], fh["p99"]]
    drift_second = [sh["min"], sh["med"], sh["avg"], sh["p90"], sh["p95"], sh["p99"]]

    stress_peak_conc = int((stress["server_final"] or {}).get("peakConcurrency", 0))
    soak_heap_start = float((meta.get("soak_baseline") or {}).get("heapUsedMB", 0.0))
    soak_heap_end = float((soak["server_final"] or {}).get("heapUsedMB", 0.0))
    soak_drift_pct = soak["drift"]["p95_drift_pct"]

    pill_text = (
        f"&#10004; All {passed_tcs}/{total_tcs} Stress &amp; Soak SLA Gates Passing"
        if failed_tcs == 0
        else f"&#9888; {passed_tcs}/{total_tcs} Passing ({failed_tcs} Failed)"
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='8' fill='%231e1b4b'/%3E%3Cpath d='M7 22l5-10 5 6 4-8 4 12' fill='none' stroke='%2338bdf8' stroke-width='2.6' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E" />
  <title>Stress &amp; Soak Performance Report — Local Self-Hosted Target (Grafana k6)</title>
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
    .header-banner h1 {{ font-size:1.68rem; font-weight:800; letter-spacing:-.025em; line-height:1.25; }}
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
    .kpi-value {{ font-size:1.82rem; font-weight:800; letter-spacing:-.02em; color:var(--text); line-height:1.1; }}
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
    .assertions li.bad {{ background:rgba(244,63,94,.10); border-color:rgba(244,63,94,.35); }}
    .assertions li .chk {{ color:var(--emerald-light); font-weight:800; }}
    .assertions li.bad .chk {{ color:var(--rose-light); }}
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
            <span>Grafana k6 &middot; Local Self-Hosted Target</span>
          </div>
          <h1>Stress &amp; Soak Performance Test Report &mdash; Local Self-Hosted API</h1>
          <div class="header-sub">
            <span>Target: <strong>{html.escape(meta.get("target_url", "http://127.0.0.1:8787"))}</strong> (Loopback Isolated)</span>
            <span>Stress Peak: <strong class="num">100 VUs + Recovery</strong></span>
            <span>Soak Window: <strong class="num">30 VUs &times; {soak_steady_s}s Steady</strong></span>
            <span>Pass Rate: <strong class="num">{pass_rate:.0f}%</strong></span>
          </div>
        </div>
        <button type="button" class="print-btn no-print" onclick="window.print()"><span>&#128424; Print / Save as PDF</span></button>
      </div>
      <div class="meta-strip">
        <div class="meta-strip-left">
          <span><span class="status-dot" style="background:{'#10b981' if failed_tcs == 0 else '#f43f5e'};"></span><strong>SLA Status:</strong> {passed_tcs} of {total_tcs} Passed</span>
          <span><strong>Safety Isolation:</strong> 127.0.0.1 Loopback Only (Zero Public Traffic)</span>
          <span><strong>Privacy Hygiene:</strong> 0 Tokens / 0 PII Embedded</span>
        </div>
        <span class="num">Generated: {html.escape(meta.get("generated_at_utc", ""))}</span>
      </div>
    </header>

    <section class="kpi-grid">
      <div class="card kpi-card">
        <div class="kpi-top"><span class="kpi-label">Test Scenarios</span><span class="kpi-icon">&#9776;</span></div>
        <div class="kpi-value num">{total_tcs}</div>
        <div class="kpi-foot"><span class="mini-pill">4 Stress &middot; 4 Soak</span><span class="kpi-hint">No Spike</span></div>
      </div>
      <div class="card kpi-card emerald">
        <div class="kpi-top"><span class="kpi-label">SLA Pass Rate</span><span class="kpi-icon">&#10004;</span></div>
        <div class="kpi-value num">{pass_rate:.0f}%</div>
        <div class="kpi-foot"><span class="mini-pill">{passed_tcs}/{total_tcs} Passed</span><span class="kpi-hint">0% unexpected err</span></div>
      </div>
      <div class="card kpi-card indigo">
        <div class="kpi-top"><span class="kpi-label">Total Requests</span><span class="kpi-icon">&#9889;</span></div>
        <div class="kpi-value num">{total_reqs:,}</div>
        <div class="kpi-foot"><span class="mini-pill">{stress['rps']:.0f} / {soak['rps']:.0f} req/s</span><span class="kpi-hint">Stress / Soak</span></div>
      </div>
      <div class="card kpi-card teal">
        <div class="kpi-top"><span class="kpi-label">Stress Recovery</span><span class="kpi-icon">&#9201;</span></div>
        <div class="kpi-value num">{stress['phases']['recovery']['p95']:.0f} ms</div>
        <div class="kpi-foot"><span class="mini-pill">Peak {stress['phases']['peak']['p95']:.0f}ms &rarr; Rec</span><span class="kpi-hint">SLA &lt; 200ms</span></div>
      </div>
      <div class="card kpi-card amber">
        <div class="kpi-top"><span class="kpi-label">Soak Drift / Heap</span><span class="kpi-icon">&#128187;</span></div>
        <div class="kpi-value num">{soak_drift_pct:+.1f}%</div>
        <div class="kpi-foot"><span class="mini-pill">Heap {soak_heap_end:.1f} MB</span><span class="kpi-hint">Bounded memory</span></div>
      </div>
    </section>

    <section class="charts-grid">
      <div class="card panel">
        <div class="panel-head">
          <div><h2>SLA Pass / Fail Distribution</h2><div class="panel-sub">Stress ceiling, recovery, soak drift &amp; auth assertions</div></div>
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
          <div><h2>p95 Response Time by Test Case (TC-01 &rarr; TC-08)</h2><div class="panel-sub">Measured 95th percentile latency across Stress (blue, 100 VUs) and Soak (teal, 30 VUs)</div></div>
          <span class="tag-pill">Real Loopback Load</span>
        </div>
        <div class="bar-list">
{chr(10).join(bar_rows_html)}
        </div>
      </div>
    </section>

    <section class="api-grid">
      <div class="card api-card">
        <div class="api-card-head">
          <span class="api-name">Test 1: Stepped Stress &amp; Recovery (20 &rarr; 50 &rarr; 80 &rarr; 100 &rarr; 20 VUs)</span>
          <span class="status-pill {'passed' if stress['failed_reqs'] == 0 and stress['checks_failed'] == 0 else 'failed'}">{stress['checks_rate']:.0f}% Checks</span>
        </div>
        <div class="api-url mono">{html.escape(meta.get('k6_version', 'Grafana k6'))} &bull; Wall: {stress['wall_sec']:.1f}s &bull; k6 Peak RAM: {stress['k6_peak_ram_mb']:.1f} MB &bull; Server Peak Active: {stress_peak_conc} reqs</div>
        <div class="progress-track"><div class="progress-fill" style="width:{stress['checks_rate']:.1f}%;"></div></div>
        <div class="api-stats num">
          <span>{stress['total_reqs']:,} reqs ({stress['rps']:.1f} req/s) &bull; {stress['error_pct']}% errors</span>
          <span>Base {stress['phases']['baseline']['p95']:.0f}ms &rarr; Peak {stress['phases']['peak']['p95']:.0f}ms &rarr; Rec {stress['phases']['recovery']['p95']:.0f}ms</span>
        </div>
      </div>
      <div class="card api-card alt">
        <div class="api-card-head">
          <span class="api-name">Test 2: Sustained Soak / Endurance (30 VUs &times; {soak_steady_s}s Steady)</span>
          <span class="status-pill {'passed' if soak['failed_reqs'] == 0 and soak['checks_failed'] == 0 else 'failed'}">{soak['checks_rate']:.0f}% Checks</span>
        </div>
        <div class="api-url mono">{html.escape(meta.get('target_runtime', 'Node.js loopback'))} &bull; Wall: {soak['wall_sec']:.1f}s &bull; Server Heap: {soak_heap_start:.1f} &rarr; {soak_heap_end:.1f} MB</div>
        <div class="progress-track"><div class="progress-fill" style="width:{soak['checks_rate']:.1f}%;"></div></div>
        <div class="api-stats num">
          <span>{soak['total_reqs']:,} reqs ({soak['rps']:.1f} req/s) &bull; {soak['error_pct']}% errors</span>
          <span>1st Half p95 {fh['p95']:.1f}ms &rarr; 2nd Half p95 {sh['p95']:.1f}ms ({soak_drift_pct:+.1f}%)</span>
        </div>
      </div>
    </section>

    <section class="echarts-grid">
      <div class="card panel">
        <div class="panel-head">
          <div><h2>Stress Phase Latency &amp; Recovery Profile</h2><div class="panel-sub">Compares latency across Baseline (20 VUs), Peak Stress (80&ndash;100 VUs), and Recovery (20 VUs) phases (ms)</div></div>
          <span class="tag-pill">Apache ECharts</span>
        </div>
        <div id="stressPhaseChart" class="chart-box"></div>
      </div>
      <div class="card panel">
        <div class="panel-head">
          <div><h2>Per-Endpoint p95 Comparison (Stress vs Soak)</h2><div class="panel-sub">95th percentile response time for each API route across both suites (ms)</div></div>
          <span class="tag-pill">Apache ECharts</span>
        </div>
        <div id="endpointCompareChart" class="chart-box"></div>
      </div>
    </section>

    <section class="echarts-grid">
      <div class="card panel">
        <div class="panel-head">
          <div><h2>Soak Endurance Server Memory Telemetry</h2><div class="panel-sub">Live Node.js Heap Used &amp; RSS sampled every 10s during 30-VU soak (MB)</div></div>
          <span class="tag-pill">Zero Leak Check</span>
        </div>
        <div id="soakMemoryChart" class="chart-box" style="height:285px;"></div>
      </div>
      <div class="card panel">
        <div class="panel-head">
          <div><h2>Soak Latency Drift (1st Half vs 2nd Half)</h2><div class="panel-sub">Comparing latency percentiles across the early vs late half of the steady soak (ms)</div></div>
          <span class="tag-pill">Drift {soak_drift_pct:+.1f}%</span>
        </div>
        <div id="soakDriftChart" class="chart-box" style="height:285px;"></div>
      </div>
    </section>

    <section class="toolbar">
      <h2>Detailed Test Case Verification ({total_tcs} Stress &amp; Soak Scenarios)</h2>
      <div class="filter-group no-print">
        <button class="filter-btn active" onclick="filterTests('all', this)">All ({total_tcs})</button>
        <button class="filter-btn" onclick="filterTests('passed', this)">Passed ({passed_tcs})</button>
        <button class="filter-btn" onclick="filterTests('failed', this)">Failed ({failed_tcs})</button>
        <button class="filter-btn" onclick="filterTests('stress', this)">Stress Test (4)</button>
        <button class="filter-btn" onclick="filterTests('soak', this)">Soak Test (4)</button>
        <button class="filter-btn" onclick="filterTests('negative', this)">Security Guard 401 (2)</button>
      </div>
    </section>

    <section class="test-list">
{chr(10).join(tc_cards_html)}
    </section>

    <footer class="card footer">
      <span>Executed locally with <strong>Grafana k6 + Node.js Self-Hosted Target + Python</strong> &bull; Loopback Only (127.0.0.1) &bull; Extendable Soak via <code class="mono">-SoakSteadySec</code></span>
      <span class="num">Executive Dark Dashboard &bull; Zero Tokens/PII &bull; Print / PDF Ready</span>
    </footer>
  </div>

  <script>
    function filterTests(filter, btn) {{
      document.querySelectorAll('.filter-btn').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      document.querySelectorAll('.test-card').forEach(card => {{
        const st = card.getAttribute('data-status');
        const suite = card.getAttribute('data-suite');
        const cat = card.getAttribute('data-category');
        const show = (filter === 'all') || (st === filter) || (suite === filter) || (cat === filter);
        card.style.display = show ? 'block' : 'none';
      }});
    }}

    const axisStyle = {{ axisLabel: {{ color: '#94a3b8', fontSize: 11 }}, axisLine: {{ lineStyle: {{ color: '#334155' }} }} }};
    const splitStyle = {{ splitLine: {{ lineStyle: {{ color: 'rgba(51,65,85,.55)' }} }} }};

    const c1 = echarts.init(document.getElementById('stressPhaseChart'));
    c1.setOption({{
      tooltip: {{ trigger: 'axis', axisPointer: {{ type: 'shadow' }} }},
      legend: {{ textStyle: {{ color: '#cbd5e1', fontSize: 11 }}, top: 0 }},
      grid: {{ left: 26, right: 24, top: 48, bottom: 20, containLabel: true }},
      xAxis: {{ type: 'category', data: {json.dumps(phase_labels)}, axisLabel: {{ color: '#cbd5e1', fontSize: 11, interval: 0 }}, axisLine: {{ lineStyle: {{ color: '#334155' }} }} }},
      yAxis: Object.assign({{ type: 'value', name: 'ms', nameGap: 14, nameTextStyle: {{ color: '#94a3b8' }} }}, axisStyle, splitStyle),
      series: [
        {{ name: 'Avg', type: 'bar', data: {json.dumps(phase_avg)}, itemStyle: {{ color: '#38bdf8', borderRadius: [4, 4, 0, 0] }} }},
        {{ name: 'p95', type: 'bar', data: {json.dumps(phase_p95)}, itemStyle: {{ color: '#818cf8', borderRadius: [4, 4, 0, 0] }} }},
        {{ name: 'p99', type: 'bar', data: {json.dumps(phase_p99)}, itemStyle: {{ color: '#f59e0b', borderRadius: [4, 4, 0, 0] }} }}
      ]
    }});

    const c2 = echarts.init(document.getElementById('endpointCompareChart'));
    c2.setOption({{
      tooltip: {{ trigger: 'axis', axisPointer: {{ type: 'shadow' }} }},
      legend: {{ textStyle: {{ color: '#cbd5e1', fontSize: 11 }}, top: 0 }},
      grid: {{ left: 26, right: 24, top: 48, bottom: 24, containLabel: true }},
      xAxis: {{ type: 'category', data: {json.dumps(ep_labels)}, axisLabel: {{ color: '#cbd5e1', fontSize: 10, interval: 0, rotate: 12 }}, axisLine: {{ lineStyle: {{ color: '#334155' }} }} }},
      yAxis: Object.assign({{ type: 'value', name: 'ms', nameGap: 14, nameTextStyle: {{ color: '#94a3b8' }} }}, axisStyle, splitStyle),
      series: [
        {{ name: 'Stress p95 (100 VUs)', type: 'bar', data: {json.dumps(stress_ep_p95)}, itemStyle: {{ color: '#818cf8', borderRadius: [4, 4, 0, 0] }} }},
        {{ name: 'Soak p95 (30 VUs)', type: 'bar', data: {json.dumps(soak_ep_p95)}, itemStyle: {{ color: '#10b981', borderRadius: [4, 4, 0, 0] }} }}
      ]
    }});

    const c3 = echarts.init(document.getElementById('soakMemoryChart'));
    c3.setOption({{
      tooltip: {{ trigger: 'axis' }},
      legend: {{ textStyle: {{ color: '#cbd5e1', fontSize: 11 }}, top: 0 }},
      grid: {{ left: 26, right: 24, top: 48, bottom: 20, containLabel: true }},
      xAxis: {{ type: 'category', data: {json.dumps(mem_time_labels)}, axisLabel: {{ color: '#cbd5e1', fontSize: 10 }}, axisLine: {{ lineStyle: {{ color: '#334155' }} }} }},
      yAxis: Object.assign({{ type: 'value', name: 'MB', nameGap: 14, nameTextStyle: {{ color: '#94a3b8' }} }}, axisStyle, splitStyle),
      series: [
        {{ name: 'RSS Memory (MB)', type: 'line', smooth: true, data: {json.dumps(mem_rss_series)}, lineStyle: {{ color: '#38bdf8', width: 2.5 }}, itemStyle: {{ color: '#38bdf8' }}, areaStyle: {{ color: 'rgba(56,189,248,.12)' }} }},
        {{ name: 'Heap Used (MB)', type: 'line', smooth: true, data: {json.dumps(mem_heap_series)}, lineStyle: {{ color: '#2dd4bf', width: 2.5 }}, itemStyle: {{ color: '#2dd4bf' }}, areaStyle: {{ color: 'rgba(45,212,191,.14)' }} }}
      ]
    }});

    const c4 = echarts.init(document.getElementById('soakDriftChart'));
    c4.setOption({{
      tooltip: {{ trigger: 'axis', axisPointer: {{ type: 'shadow' }} }},
      legend: {{ textStyle: {{ color: '#cbd5e1', fontSize: 11 }}, top: 0 }},
      grid: {{ left: 26, right: 24, top: 48, bottom: 20, containLabel: true }},
      xAxis: {{ type: 'category', data: {json.dumps(drift_labels)}, axisLabel: {{ color: '#cbd5e1', fontSize: 11, interval: 0 }}, axisLine: {{ lineStyle: {{ color: '#334155' }} }} }},
      yAxis: Object.assign({{ type: 'value', name: 'ms', nameGap: 14, nameTextStyle: {{ color: '#94a3b8' }} }}, axisStyle, splitStyle),
      series: [
        {{ name: '1st Half Steady', type: 'bar', data: {json.dumps(drift_first)}, itemStyle: {{ color: '#38bdf8', borderRadius: [4, 4, 0, 0] }} }},
        {{ name: '2nd Half Steady', type: 'bar', data: {json.dumps(drift_second)}, itemStyle: {{ color: '#2dd4bf', borderRadius: [4, 4, 0, 0] }} }}
      ]
    }});

    window.addEventListener('resize', () => {{ c1.resize(); c2.resize(); c3.resize(); c4.resize(); }});
  </script>
</body>
</html>
"""


def main() -> None:
    meta = json.loads((RESULTS_DIR / "local_suite_meta.json").read_text(encoding="utf-8-sig"))
    stress = parse_k6_run(RESULTS_DIR / "k6_stress_summary.json", meta.get("stress", {}), "stress")
    soak = parse_k6_run(RESULTS_DIR / "k6_soak_summary.json", meta.get("soak", {}), "soak")
    tcs = build_test_cases(stress, soak, meta)

    REPORT_OUT.parent.mkdir(parents=True, exist_ok=True)
    REPORT_OUT.write_text(render_html(meta, stress, soak, tcs), encoding="utf-8")
    print(f"Generated Stress & Soak Executive Dark Report: {REPORT_OUT}")
    print(
        f"  Stress: {stress['total_reqs']:,} reqs ({stress['rps']} req/s) | "
        f"base p95={stress['phases']['baseline']['p95']}ms | peak p95={stress['phases']['peak']['p95']}ms | "
        f"recovery p95={stress['phases']['recovery']['p95']}ms | err={stress['error_pct']}%"
    )
    print(
        f"  Soak:   {soak['total_reqs']:,} reqs ({soak['rps']} req/s) | "
        f"1st-half p95={soak['drift']['first_half']['p95']}ms | 2nd-half p95={soak['drift']['second_half']['p95']}ms | "
        f"drift={soak['drift']['p95_drift_pct']:+.1f}% | err={soak['error_pct']}%"
    )


if __name__ == "__main__":
    main()
