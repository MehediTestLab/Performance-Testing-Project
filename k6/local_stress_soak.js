/**
 * Grafana k6 Local Self-Hosted Stress & Soak Performance Suite.
 *
 * Safety Guard:
 * - Strictly refuses to execute against any non-local target URL.
 * - Executes the same 4-endpoint API user journey (config, quotes, CSV-parameterized POST pizza
 *   with JSON correlation, and unauthorized 401 security guard) against http://127.0.0.1:8787.
 * - Captures Stress phase latency (baseline vs peak vs recovery) and Soak endurance drift
 *   (first half vs second half) for quantitative reporting.
 */

import { check, sleep, group } from 'k6';
import { SharedArray } from 'k6/data';
import { Rate, Trend, Counter } from 'k6/metrics';
import exec from 'k6/execution';

import { buildLocalOptions, getSoakSteadySeconds } from './config/local_profiles.js';
import { QuickPizzaClient } from './clients/quickpizzaClient.js';

const TARGET_URL = (__ENV.TARGET_URL || 'http://127.0.0.1:8787').replace(/\/$/, '');
const ACTIVE_PROFILE = (__ENV.PROFILE || 'stress').toLowerCase();

// Hard safety guard: never allow high-VU Stress or Soak runs against external/public hosts
if (!/^https?:\/\/(127\.0\.0\.1|localhost)(:\d+)?$/i.test(TARGET_URL)) {
  throw new Error(
    `SAFETY BLOCK: Refusing to run '${ACTIVE_PROFILE}' test against non-local target '${TARGET_URL}'. Use http://127.0.0.1:8787 or http://localhost.`
  );
}

// Synthetic parameterized profiles (0 PII, 0 production user data)
const profiles = new SharedArray('pizza_profiles', function () {
  const lines = open('../fixtures/pizza_profiles.csv').trim().split(/\r?\n/);
  const headers = lines[0].split(',');
  return lines.slice(1).map((line) => {
    const vals = line.split(',');
    const obj = {};
    headers.forEach((h, i) => {
      obj[h.trim()] = vals[i].trim();
    });
    return {
      maxCaloriesPerSlice: Number(obj.maxCaloriesPerSlice),
      minNumberOfToppings: Number(obj.minNumberOfToppings),
      maxNumberOfToppings: Number(obj.maxNumberOfToppings),
      mustBeVegetarian: obj.mustBeVegetarian === 'true',
      profileLabel: obj.profileLabel,
    };
  });
});

// Per-endpoint latency trends
const configDuration = new Trend('ep_config_duration', true);
const quotesDuration = new Trend('ep_quotes_duration', true);
const pizzaDuration = new Trend('ep_pizza_duration', true);
const unauthDuration = new Trend('ep_unauth_duration', true);

// Stress phase trends (baseline -> peak -> recovery)
const stressBaselineMs = new Trend('stress_baseline_ms', true);
const stressPeakMs = new Trend('stress_peak_ms', true);
const stressRecoveryMs = new Trend('stress_recovery_ms', true);

// Soak drift trends (first half vs second half of steady window)
const soakFirstHalfMs = new Trend('soak_first_half_ms', true);
const soakSecondHalfMs = new Trend('soak_second_half_ms', true);

// Functional correlation metrics
const correlationSuccess = new Rate('correlation_success_rate');
const pizzasCorrelated = new Counter('pizzas_correlated_total');

const SOAK_STEADY_S = getSoakSteadySeconds();
const THINK_TIME_S = ACTIVE_PROFILE === 'soak' ? 0.25 : 0.15;

export const options = buildLocalOptions(ACTIVE_PROFILE);

const client = new QuickPizzaClient(TARGET_URL);

function recordPhaseLatency(durationMs) {
  const elapsedS = (Date.now() - exec.scenario.startTime) / 1000;

  if (ACTIVE_PROFILE === 'stress') {
    if (elapsedS < 14) {
      stressBaselineMs.add(durationMs);
    } else if (elapsedS >= 30 && elapsedS < 60) {
      stressPeakMs.add(durationMs);
    } else if (elapsedS >= 63) {
      stressRecoveryMs.add(durationMs);
    }
  } else if (ACTIVE_PROFILE === 'soak') {
    const steadyStart = 10;
    const midPoint = steadyStart + SOAK_STEADY_S / 2;
    const steadyEnd = steadyStart + SOAK_STEADY_S;
    if (elapsedS >= steadyStart && elapsedS < midPoint) {
      soakFirstHalfMs.add(durationMs);
    } else if (elapsedS >= midPoint && elapsedS <= steadyEnd) {
      soakSecondHalfMs.add(durationMs);
    }
  }
}

export default function () {
  const profile = profiles[(__VU + __ITER) % profiles.length];

  // Step 1: GET /api/config
  group('GET /api/config', function () {
    const { res, body } = client.getConfig();
    configDuration.add(res.timings.duration);
    recordPhaseLatency(res.timings.duration);

    check(res, {
      'config status is 200': (r) => r.status === 200,
      'config valid JSON payload': () => body !== null,
      'config target matches local-quickpizza': () => body && body.faro_app_name === 'local-quickpizza',
    });
  });

  sleep(THINK_TIME_S);

  // Step 2: GET /api/quotes
  group('GET /api/quotes', function () {
    const { res, body } = client.getQuotes();
    quotesDuration.add(res.timings.duration);
    recordPhaseLatency(res.timings.duration);

    check(res, {
      'quotes status is 200': (r) => r.status === 200,
      'quotes array populated': () => body && Array.isArray(body.quotes) && body.quotes.length > 0,
    });
  });

  sleep(THINK_TIME_S);

  // Step 3: POST /api/pizza (CSV parameterized + JSON correlation)
  group('POST /api/pizza', function () {
    const { res, body } = client.createPizza(profile);
    pizzaDuration.add(res.timings.duration);
    recordPhaseLatency(res.timings.duration);

    const correlatedId = body && body.pizza ? body.pizza.id : null;
    const correlatedName = body && body.pizza ? body.pizza.name : null;
    const ingCount = body && body.pizza && Array.isArray(body.pizza.ingredients) ? body.pizza.ingredients.length : 0;
    const hasCorrelation = Boolean(correlatedId && correlatedId > 0 && correlatedName);

    correlationSuccess.add(hasCorrelation);
    if (hasCorrelation) {
      pizzasCorrelated.add(1);
    }

    check(res, {
      'pizza status is 200': (r) => r.status === 200,
      'pizza correlated id > 0': () => hasCorrelation,
      'pizza ingredients populated': () => ingCount > 0,
      'pizza vegetarian constraint honored': () =>
        !profile.mustBeVegetarian || (body && body.vegetarian === true),
    });
  });

  sleep(THINK_TIME_S);

  // Step 4: GET /api/tools without auth token (Negative Security Guard)
  group('GET /api/tools (Unauth 401)', function () {
    const { res, body } = client.getToolsUnauthorized();
    unauthDuration.add(res.timings.duration);
    recordPhaseLatency(res.timings.duration);

    check(res, {
      'unauth status strictly 401': (r) => r.status === 401,
      'unauth error message matches': () => body && body.error === 'authentication failed',
    });
  });

  sleep(THINK_TIME_S);
}

export function handleSummary(data) {
  const outFile = ACTIVE_PROFILE === 'soak' ? 'results/k6_soak_summary.json' : 'results/k6_stress_summary.json';
  return {
    [outFile]: JSON.stringify(data, null, 2),
  };
}
