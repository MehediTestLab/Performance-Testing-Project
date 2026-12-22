/**
 * Centralized SLA thresholds and load profiles for Grafana QuickPizza k6 tests.
 *
 * Switch profiles via CLI without editing test code:
 *   k6 run -e PROFILE=smoke k6/quickpizza_benchmark.js   (1 VU, quick 1-iteration check)
 *   k6 run -e PROFILE=load  k6/quickpizza_benchmark.js   (5 VUs, ultra-safe 70s benchmark — default)
 */

export const SLA_THRESHOLDS = {
  http_req_failed: ['rate<0.01'],
  http_req_duration: ['p(95)<2000'],
  ep_config_duration: ['p(95)<2000'],
  ep_quotes_duration: ['p(95)<2000'],
  ep_pizza_duration: ['p(95)<2000'],
  ep_unauth_duration: ['p(95)<2000'],
  checks: ['rate==1.0'],
  correlation_success_rate: ['rate==1.0'],
};

export const SUMMARY_TREND_STATS = ['avg', 'min', 'med', 'p(90)', 'p(95)', 'p(99)', 'max', 'count'];

export const LOAD_PROFILES = {
  // Fast functional sanity check (1 VU, 1 full iteration)
  smoke: {
    vus: 1,
    iterations: 1,
  },
  // Ultra-safe load profile: 70% below polite public sandbox limit (~15-20 VUs) -> Max 5 VUs
  load: {
    stages: [
      { duration: '15s', target: 5 }, // Gentle ramp-up to 5 VUs
      { duration: '45s', target: 5 }, // Steady state at 5 VUs
      { duration: '10s', target: 0 }, // Graceful ramp-down
    ],
  },
};

export function buildOptions(profileName = 'load') {
  const key = (profileName || 'load').toLowerCase();
  const profile = LOAD_PROFILES[key] || LOAD_PROFILES.load;
  return {
    ...profile,
    thresholds: SLA_THRESHOLDS,
    summaryTrendStats: SUMMARY_TREND_STATS,
  };
}
