/**
 * Centralized SLA thresholds and load profiles for Local Self-Hosted Stress & Soak tests.
 *
 * Strictly intended for local loopback targets (http://127.0.0.1:8787 or http://localhost:8787).
 * Never run high-VU stress or extended soak profiles against shared public sandboxes.
 *
 * Usage:
 *   k6 run -e PROFILE=stress -e TARGET_URL=http://127.0.0.1:8787 k6/local_stress_soak.js
 *   k6 run -e PROFILE=soak   -e TARGET_URL=http://127.0.0.1:8787 k6/local_stress_soak.js
 *   k6 run -e PROFILE=soak -e SOAK_STEADY_S=1800 -e TARGET_URL=http://127.0.0.1:8787 k6/local_stress_soak.js
 */

export const SUMMARY_TREND_STATS = ['avg', 'min', 'med', 'p(90)', 'p(95)', 'p(99)', 'max', 'count'];

export const STRESS_SLA_THRESHOLDS = {
  http_req_failed: ['rate<0.01'],
  http_req_duration: ['p(95)<500'],
  ep_config_duration: ['p(95)<400'],
  ep_quotes_duration: ['p(95)<400'],
  ep_pizza_duration: ['p(95)<500'],
  ep_unauth_duration: ['p(95)<350'],
  stress_recovery_ms: ['p(95)<200'],
  checks: ['rate==1.0'],
  correlation_success_rate: ['rate==1.0'],
};

export const SOAK_SLA_THRESHOLDS = {
  http_req_failed: ['rate<0.01'],
  http_req_duration: ['p(95)<250'],
  ep_config_duration: ['p(95)<200'],
  ep_quotes_duration: ['p(95)<200'],
  ep_pizza_duration: ['p(95)<250'],
  ep_unauth_duration: ['p(95)<150'],
  soak_first_half_ms: ['p(95)<250'],
  soak_second_half_ms: ['p(95)<250'],
  checks: ['rate==1.0'],
  correlation_success_rate: ['rate==1.0'],
};

export function getSoakSteadySeconds() {
  const parsed = Number(__ENV.SOAK_STEADY_S || 90);
  return Number.isFinite(parsed) && parsed >= 20 ? Math.floor(parsed) : 90;
}

export function buildLocalOptions(profileName = 'stress') {
  const key = (profileName || 'stress').toLowerCase();

  if (key === 'soak') {
    const steadyS = getSoakSteadySeconds();
    return {
      stages: [
        { duration: '10s', target: 30 },           // Controlled ramp-up to 30 VUs
        { duration: `${steadyS}s`, target: 30 },   // Sustained endurance steady window
        { duration: '10s', target: 0 },            // Graceful ramp-down
      ],
      thresholds: SOAK_SLA_THRESHOLDS,
      summaryTrendStats: SUMMARY_TREND_STATS,
    };
  }

  // Default: Stepped Stress & Recovery Profile (10 -> 20 -> 50 -> 80 -> 100 -> 20 -> 0 VUs)
  return {
    stages: [
      { duration: '10s', target: 20 },  // Baseline load warm-up
      { duration: '15s', target: 50 },  // Elevated load ramp
      { duration: '20s', target: 80 },  // High stress ramp
      { duration: '15s', target: 100 }, // Peak stress ceiling (100 VUs)
      { duration: '15s', target: 20 },  // Recovery validation phase
      { duration: '5s', target: 0 },    // Graceful shutdown
    ],
    thresholds: STRESS_SLA_THRESHOLDS,
    summaryTrendStats: SUMMARY_TREND_STATS,
  };
}
