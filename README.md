# Side-by-Side Performance Benchmark — Grafana k6 vs Apache JMeter

Controlled, ultra-safe performance benchmark executing an **identical 4-endpoint user journey** against **Grafana QuickPizza** (`https://quickpizza.grafana.com`, Grafana Labs' official public load-testing sandbox) using both **Grafana k6 (Go engine)** and **Apache JMeter 5.6.3 (JVM engine)**.

## Responsible / Ultra-Safe Load Design
To avoid overloading a shared public learning environment, both tools run at **70% below a typical polite public-sandbox limit (~15–20 VUs)**:
- **Max Concurrency:** `5 Virtual Users / Threads`
- **Schedule:** `15s` ramp-up → `45s` steady state → `10s` graceful completion (~`1.5–2.0 req/s` total)
- **Polite Think Time:** `2.5s` between every request
- **SLA Thresholds:** `p95 < 2000 ms`, `Unexpected Error Rate < 1%`, `100% Functional & Correlation Assertions`

## Test Matrix (`TC-01` – `TC-08`)
| Tool | Test Cases | Coverage |
| :--- | :--- | :--- |
| **Grafana k6** (`k6/quickpizza_benchmark.js`) | `TC-01` – `TC-04` | `GET /api/config`, `GET /api/quotes`, CSV-parameterized `POST /api/pizza` + JSON correlation (`pizza.id`), negative auth guard `GET /api/tools` (`HTTP 401`) |
| **Apache JMeter** (`jmeter/quickpizza_benchmark.jmx`) | `TC-05` – `TC-08` | Identical 4-step API journey via `CSV Data Set Config`, `JSONPostProcessor`, `JSONPathAssertion`, and `ResponseAssertion` (`assume_success=true` for expected `401`) |

## Project Structure
```text
Performance Test/
├── fixtures/
│   └── pizza_profiles.csv              # Synthetic non-PII payload parameterization fixture
├── jmeter/
│   └── quickpizza_benchmark.jmx        # Apache JMeter 5.6.3 CLI test plan
├── k6/
│   ├── config/
│   │   ├── profiles.js                 # Public sandbox SLA thresholds & smoke/load profiles
│   │   └── local_profiles.js           # Local self-hosted Stress (100 VUs) & Soak (30 VUs) profiles
│   ├── clients/
│   │   └── quickpizzaClient.js         # Reusable QuickPizza HTTP endpoint client layer
│   ├── quickpizza_benchmark.js         # Public sandbox Grafana k6 benchmark runner
│   └── local_stress_soak.js            # Localhost-only Stress & Soak suite (with loopback safety guard)
├── local_target/
│   └── server.js                       # Zero-dependency Node.js self-hosted API target (127.0.0.1)
├── reports/
│   ├── performance_benchmark_report.html # Public k6 vs JMeter Executive Dark HTML dashboard
│   └── local_stress_soak_report.html     # Local Stress & Soak Executive Dark HTML dashboard
├── scripts/
│   ├── run_benchmarks.ps1              # Runs public k6 + JMeter sequentially & captures peak OS RAM
│   ├── generate_perf_report.py         # Parses public k6 JSON + JMeter JTL into sanitized HTML report
│   ├── run_local_stress_soak.ps1       # Launches local target, runs Stress + Soak & captures server RAM
│   └── generate_stress_soak_report.py  # Generates Stress & Soak Executive Dark HTML report
└── .gitignore                          # Excludes raw run outputs (results/, *.jtl, *.json, *.log)
```

## Suite 2: Local Self-Hosted Stress & Soak Suite (`127.0.0.1`)
High-concurrency **Stress** and sustained **Soak / Endurance** tests are strictly isolated to a zero-dependency local Node.js API server (`local_target/server.js` bound to `127.0.0.1:8787`) with a hard loopback guard in `k6/local_stress_soak.js` so heavy traffic never touches shared public sandboxes:
- **Test 1 — Stepped Stress & Recovery (`PROFILE=stress`):** Ramps `20 → 50 → 80 → 100 → 20 → 0 VUs` (~80s) to validate peak concurrency survival, zero unexpected errors, and post-stress latency recovery.
- **Test 2 — Sustained Soak / Endurance (`PROFILE=soak`):** Holds `30 VUs` steady (default `90s`, extendable via `-SoakSteadySec 1800` for 30-minute+ endurance runs) while polling live Node.js `Heap` & `RSS` telemetry every 10s to verify flat memory and latency drift (`<= 25%`).

## How to Run Locally
```powershell
# --- Suite 1: Public Sandbox Benchmark (Ultra-Safe Max 5 VUs) ---
# Quick 1-VU smoke check via modular k6 profile
k6 run -e PROFILE=smoke k6/quickpizza_benchmark.js

# 1. Execute both ultra-safe 5-VU benchmarks (k6 followed by JMeter with 5s cooldown)
powershell -ExecutionPolicy Bypass -File .\scripts\run_benchmarks.ps1

# 2. Generate the sanitized Executive Dark HTML comparison dashboard
python .\scripts\generate_perf_report.py

# --- Suite 2: Local Self-Hosted Stress (100 VUs) & Soak (30 VUs) ---
# 1. Auto-start local Node.js target, execute Stress + Soak tests, capture server memory & stop server
powershell -ExecutionPolicy Bypass -File .\scripts\run_local_stress_soak.ps1

# 2. Generate the Stress & Soak Executive Dark HTML dashboard
python .\scripts\generate_stress_soak_report.py
```

## Privacy & Security Hygiene
- Raw run outputs (`results/`, `*.jtl`, `*.json`, `*.log`) are excluded via `.gitignore`.
- No secrets, credentials, raw tokens, or PII are embedded in the HTML report—only aggregated latency/throughput/RAM metrics and sanitized test snippets.
