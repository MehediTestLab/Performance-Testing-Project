/**
 * Centralized SLA thresholds and load profiles for Local Self-Hosted
 * Spike, Open-Model Breakpoint (Capacity), and Controlled Defect Detection tests.
 *
 * Strictly intended for local loopback targets (http://127.0.0.1:8787 or http://localhost:8787).
 * Never run high-VU Spike or high-RPS Breakpoint profiles against shared public sandboxes.
 */

export const SUMMARY_TREND_STATS = ['avg', 'min', 'med', 'p(90)', 'p(95)', 'p(99)', 'max', 'count'];

export const SPIKE_SLA_THRESHOLDS = {
  http_req_failed: ['rate<0.01'],
  http_req_duration: ['p(95)<500'],
  ep_config_duration: ['p(95)<400'],
  ep_quotes_duration: ['p(95)<400'],
  ep_pizza_duration: ['p(95)<500'],
  ep_unauth_duration: ['p(95)<350'],
  spike_recovery_ms: ['p(95)<150'],
  checks: ['rate==1.0'],
  correlation_success_rate: ['rate==1.0'],
};

// Open-Model Breakpoint validates healthy SLA compliance in sustainable RPS tiers
// while safely discovering the saturation knee & graceful 503 load-shedding ceiling.
export const BREAKPOINT_SLA_THRESHOLDS = {
  bp_tier_low_ms: ['p(95)<150'],
  bp_tier_mid_ms: ['p(95)<180'],
  bp_tier_low_error_rate: ['rate==0'],
  bp_tier_mid_error_rate: ['rate==0'],
  bp_unexpected_5xx_rate: ['rate==0'],
  bp_cooldown_ms: ['p(95)<200'],
};

// Strict production SLA gate used during Controlled Fault Injection (expected to catch regression -> exit 99)
export const DEFECT_SLA_THRESHOLDS = {
  http_req_failed: ['rate<0.01'],
  http_req_duration: ['p(95)<250'],
  ep_pizza_duration: ['p(95)<200'],
  checks: ['rate==1.0'],
};

export function buildSpikeBreakpointOptions(profileName = 'spike') {
  const key = (profileName || 'spike').toLowerCase();

  if (key === 'breakpoint') {
    return {
      scenarios: {
        open_model_breakpoint: {
          executor: 'ramping-arrival-rate',
          startRate: 40,
          timeUnit: '1s',
          preAllocatedVUs: 80,
          maxVUs: 260,
          stages: [
            { duration: '10s', target: 40 },  // Tier 1: Sustainable baseline (40 RPS)
            { duration: '12s', target: 100 }, // Tier 2: Moderate sustainable ramp (40 -> 100 RPS)
            { duration: '12s', target: 180 }, // Tier 3: Approaching capacity knee (100 -> 180 RPS)
            { duration: '12s', target: 280 }, // Tier 4: Saturation zone (180 -> 280 RPS)
            { duration: '12s', target: 380 }, // Tier 5: Breakpoint overload (280 -> 380 RPS)
            { duration: '4s', target: 40 },   // Ramp-down back to sustainable 40 RPS
            { duration: '10s', target: 40 },  // Tier 6: Steady cooldown recovery check (40 RPS)
          ],
        },
      },
      thresholds: BREAKPOINT_SLA_THRESHOLDS,
      summaryTrendStats: SUMMARY_TREND_STATS,
    };
  }

  if (key === 'defect') {
    return {
      stages: [
        { duration: '5s', target: 25 },  // Warm-up against defect-injected target
        { duration: '22s', target: 25 }, // Steady traffic to trigger latency breach & heap growth
        { duration: '3s', target: 0 },   // Drain
      ],
      thresholds: DEFECT_SLA_THRESHOLDS,
      summaryTrendStats: SUMMARY_TREND_STATS,
    };
  }

  // Default: Sudden 15x Traffic Spike & Post-Spike Recovery (10 -> 150 -> 10 VUs)
  return {
    stages: [
      { duration: '10s', target: 10 },  // Baseline steady state (10 VUs)
      { duration: '5s', target: 150 },  // Sudden 15x vertical traffic spike!
      { duration: '20s', target: 150 }, // Hold burst peak (150 VUs)
      { duration: '5s', target: 10 },   // Abrupt drop back to baseline
      { duration: '15s', target: 10 },  // Recovery stabilization check (10 VUs)
      { duration: '5s', target: 0 },    // Graceful drain
    ],
    thresholds: SPIKE_SLA_THRESHOLDS,
    summaryTrendStats: SUMMARY_TREND_STATS,
  };
}
