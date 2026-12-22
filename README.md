# Side-by-Side Performance Benchmark — Grafana k6 vs Apache JMeter

Controlled, ultra-safe performance benchmark executing an **identical 4-endpoint user journey** against **Grafana QuickPizza** (`https://quickpizza.grafana.com`, Grafana Labs' official public load-testing sandbox) using both **Grafana k6 (Go engine)** and **Apache JMeter 5.6.3 (JVM engine)**.

## Responsible / Ultra-Safe Load Design
To avoid overloading a shared public learning environment, both tools run at **70% below a typical polite public-sandbox limit (~15–20 VUs)**:
- **Max Concurrency:** `5 Virtual Users / Threads`
- **Schedule:** `15s` ramp-up → `45s` steady state → `10s` graceful completion (~`1.5–2.0 req/s` total)
- **Polite Think Time:** `2.5s` between every request
- **SLA Thresholds:** `p95 < 2000 ms`, `Unexpected Error Rate < 1%`, `100% Functional & Correlation Assertions`

## Suite-Scoped Test Matrix (4 Suites · 15 Unique Test Cases, Zero Duplication)
| Suite | Unique TC IDs | Scope & Focus | Report |
| :--- | :--- | :--- | :--- |
| **Suite 01 — Public Sandbox Parity** | `S01-TC01` – `S01-TC03` | Public Read baseline, CSV-parameterized `POST /api/pizza` + `pizza.id` correlation, negative `401` guard (k6 + JMeter, Max 5 VUs) | `reports/performance_benchmark_report.html` |
| **Suite 02 — Local Stress & Soak** | `S02-TC01` – `S02-TC04` | Stepped Stress ceiling (`100 VUs`), post-stress recovery, sustained Soak latency drift (`30 VUs`), live V8 Heap & bounded ring-buffer check | `reports/local_stress_soak_report.html` |
| **Suite 03 — Spike, Breakpoint & Fault Proof** | `S03-TC01` – `S03-TC05` | 15x vertical Spike (`150 VUs`), Open-Model sustainable RPS (`40–100`), Breakpoint knee + graceful `503` cooldown (`380 RPS`), Fault-Injection CI Gate (`exit 99`) & live Heap leak proof | `reports/local_spike_breakpoint_report.html` |
| **Suite 04 — 100-VU Engine Benchmark** | `S04-TC01` – `S04-TC03` | k6 (Go) vs JMeter (JVM) OS RAM footprint (`3.2x` lighter), CPU & startup overhead trade-off, 100-VU throughput & tail latency parity | `reports/local_100vu_head_to_head_report.html` |

Open **`reports/index.html`** for the Master Portfolio Hub linking all 4 suites and all 15 unique test cases (`S01-TC01` – `S04-TC03`).

## Project Structure
```text
Performance Test/
├── fixtures/
│   └── pizza_profiles.csv              # Synthetic non-PII payload parameterization fixture
├── jmeter/
│   ├── quickpizza_benchmark.jmx          # Public sandbox Apache JMeter 5.6.3 plan (Max 5 Threads)
│   └── local_100vu_benchmark.jmx         # Local 100-Thread Head-to-Head JMeter plan (127.0.0.1)
├── k6/
│   ├── config/
│   │   ├── profiles.js                   # Public sandbox SLA thresholds & smoke/load profiles
│   │   ├── local_profiles.js             # Local self-hosted Stress (100 VUs) & Soak (30 VUs) profiles
│   │   └── spike_breakpoint_profiles.js  # Local Spike (150 VUs), Open-Model Breakpoint & Fault profiles
│   ├── clients/
│   │   └── quickpizzaClient.js           # Reusable QuickPizza HTTP endpoint client layer
│   ├── quickpizza_benchmark.js           # Public sandbox Grafana k6 benchmark runner
│   ├── local_stress_soak.js              # Localhost-only Stress & Soak suite (with loopback safety guard)
│   ├── local_spike_breakpoint.js         # Localhost-only Spike, Breakpoint (RPS) & Fault-Injection suite
│   └── local_100vu_benchmark.js          # Local 100-VU Head-to-Head k6 runner (paired with JMeter)
├── local_target/
│   └── server.js                         # Zero-dependency Node.js target (normal, capacity & defect modes)
├── reports/
│   ├── index.html                           # Master Portfolio Hub linking Suites 01-04 (15 unique TCs)
│   ├── performance_benchmark_report.html    # Suite 01: Public k6 vs JMeter (S01-TC01..03)
│   ├── local_stress_soak_report.html        # Suite 02: Local Stress & Soak (S02-TC01..04)
│   ├── local_spike_breakpoint_report.html   # Suite 03: Spike, Breakpoint & Fault Proof (S03-TC01..05)
│   └── local_100vu_head_to_head_report.html # Suite 04: 100-VU k6 vs JMeter (S04-TC01..03)
├── scripts/
│   ├── run_benchmarks.ps1                   # Runs public k6 + JMeter sequentially & captures peak OS RAM
│   ├── generate_perf_report.py              # Generates Suite 01 Executive Dark HTML report
│   ├── run_local_stress_soak.ps1            # Launches local target, runs Stress + Soak & captures server RAM
│   ├── generate_stress_soak_report.py       # Generates Suite 02 Executive Dark HTML report
│   ├── run_local_spike_breakpoint.ps1       # Runs Spike, Open-Model Breakpoint & Fault-Injection Gate Proof
│   ├── generate_spike_breakpoint_report.py  # Generates Suite 03 Executive Dark HTML report
│   ├── run_local_head_to_head.ps1           # Runs identical 100-VU k6 vs JMeter with 2s RAM/CPU telemetry
│   ├── generate_head_to_head_report.py      # Generates Suite 04 Executive Dark HTML report
│   └── generate_portfolio_index.py          # Generates Master Portfolio Hub (reports/index.html)
└── .gitignore                          # Excludes raw run outputs (results/, *.jtl, *.json, *.log)
```

## Suite 2: Local Self-Hosted Stress & Soak Suite (`127.0.0.1`)
High-concurrency **Stress** and sustained **Soak / Endurance** tests are strictly isolated to a zero-dependency local Node.js API server (`local_target/server.js` bound to `127.0.0.1:8787`) with a hard loopback guard in `k6/local_stress_soak.js` so heavy traffic never touches shared public sandboxes:
- **Test 1 — Stepped Stress & Recovery (`PROFILE=stress`):** Ramps `20 → 50 → 80 → 100 → 20 → 0 VUs` (~80s) to validate peak concurrency survival, zero unexpected errors, and post-stress latency recovery.
- **Test 2 — Sustained Soak / Endurance (`PROFILE=soak`):** Holds `30 VUs` steady (default `90s`, extendable via `-SoakSteadySec 1800` for 30-minute+ endurance runs) while polling live Node.js `Heap` & `RSS` telemetry every 10s to verify flat memory and latency drift (`<= 25%`).

## Suite 3: Local Spike, Open-Model Breakpoint & Fault-Injection Proof (`127.0.0.1`)
Extends local loopback testing with abrupt traffic shock, open-model throughput discovery (`ramping-arrival-rate`), and controlled defect detection:
- **Test 1 — Sudden 15x Spike & Recovery (`PROFILE=spike`):** Jumps vertically `10 → 150 → 10 VUs` to validate burst survival, 100% JSON correlation, and post-spike latency recovery (`p95 < 150 ms`).
- **Test 2 — Open-Model Breakpoint Capacity (`PROFILE=breakpoint`, `mode=capacity`):** Ramps arrival rate `40 → 100 → 180 → 280 → 380 → 40 req/s` to locate the exact saturation knee, verify graceful `HTTP 503` load-shedding (`0%` crashes), and confirm cooldown recovery.
- **Test 3 — Controlled Fault-Injection Gate (`PROFILE=defect`, `mode=defect`):** Injects a simulated unindexed DB query slowdown (`POST /api/pizza` `+240–325 ms`) plus an unbounded V8 heap leak to prove the k6 CI gate reliably exits `99` and server telemetry flags live heap growth.

## Suite 4: Local 100-VU Head-to-Head Resource Benchmark — k6 vs JMeter (`127.0.0.1`)
Eliminates public-sandbox concurrency caps by executing an **identical 100-VU / 100-Thread workload** (`10s` ramp-up + `50s` steady, `150ms` think time) sequentially on **Grafana k6 (Go)** and **Apache JMeter 5.6.3 (JVM)** against `http://127.0.0.1:8787`, sampling live OS `WorkingSet64` RAM and `TotalProcessorTime` CPU every 2 seconds to quantify real-world Go vs JVM efficiency at scale.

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

# --- Suite 3: Local Spike (150 VUs), Open-Model Breakpoint (380 RPS) & Fault-Injection Proof ---
# 1. Auto-start local target, run Spike + Breakpoint + Fault-Injection proofs & capture telemetry
powershell -ExecutionPolicy Bypass -File .\scripts\run_local_spike_breakpoint.ps1

# 2. Generate the Spike, Breakpoint & Fault-Injection Executive Dark HTML dashboard
python .\scripts\generate_spike_breakpoint_report.py

# --- Suite 4: Local 100-VU Head-to-Head Resource Benchmark (k6 vs JMeter) ---
# 1. Auto-start local target, run identical 100-VU k6 & 100-Thread JMeter with live RAM/CPU sampling
powershell -ExecutionPolicy Bypass -File .\scripts\run_local_head_to_head.ps1

# 2. Generate the 100-VU Head-to-Head Resource Comparison HTML dashboard
python .\scripts\generate_head_to_head_report.py

# --- Master Portfolio Hub (reports/index.html) ---
python .\scripts\generate_portfolio_index.py
```

## Privacy & Security Hygiene
- Raw run outputs (`results/`, `*.jtl`, `*.json`, `*.log`) are excluded via `.gitignore`.
- No secrets, credentials, raw tokens, or PII are embedded in the HTML report—only aggregated latency/throughput/RAM metrics and sanitized test snippets.
