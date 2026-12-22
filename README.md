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
│   │   └── profiles.js                 # Centralized SLA thresholds & smoke/load profiles
│   ├── clients/
│   │   └── quickpizzaClient.js         # Reusable QuickPizza HTTP endpoint client layer
│   └── quickpizza_benchmark.js         # Modular Grafana k6 scenario runner
├── reports/
│   └── performance_benchmark_report.html # Executive Dark (#0f172a) visual dashboard
├── scripts/
│   ├── run_benchmarks.ps1              # Runs both tools sequentially & captures peak OS RAM
│   └── generate_perf_report.py         # Parses k6 JSON + JMeter JTL into sanitized HTML report
└── .gitignore                          # Excludes raw run outputs (results/, *.jtl, *.json, *.log)
```

## How to Run Locally
```powershell
# Quick 1-VU smoke check via modular k6 profile
k6 run -e PROFILE=smoke k6/quickpizza_benchmark.js

# 1. Execute both ultra-safe 5-VU benchmarks (k6 followed by JMeter with 5s cooldown)
powershell -ExecutionPolicy Bypass -File .\scripts\run_benchmarks.ps1

# 2. Generate the sanitized Executive Dark HTML comparison dashboard
python .\scripts\generate_perf_report.py
```

## Privacy & Security Hygiene
- Raw run outputs (`results/`, `*.jtl`, `*.json`, `*.log`) are excluded via `.gitignore`.
- No secrets, credentials, raw tokens, or PII are embedded in the HTML report—only aggregated latency/throughput/RAM metrics and sanitized test snippets.
