/**
 * Grafana k6 Local Self-Hosted Spike, Open-Model Breakpoint & Controlled Defect Detection Suite.
 *
 * Safety Guard:
 * - Strictly refuses to execute against any non-local target URL.
 * - Supports 3 isolated profiles against http://127.0.0.1:8787:
 *   1) PROFILE=spike      : Sudden 15x burst (10 -> 150 -> 10 VUs) + post-spike recovery check
 *   2) PROFILE=breakpoint : Open-model ramping-arrival-rate (40 -> 380 RPS) capacity knee discovery
 *   3) PROFILE=defect     : Controlled fault-injection proof (catches DB slowdown + memory leak)
 */

import { check, sleep, group } from 'k6';
import { SharedArray } from 'k6/data';
import { Rate, Trend, Counter } from 'k6/metrics';
import exec from 'k6/execution';

import { buildSpikeBreakpointOptions } from './config/spike_breakpoint_profiles.js';
import { QuickPizzaClient } from './clients/quickpizzaClient.js';

const TARGET_URL = (__ENV.TARGET_URL || 'http://127.0.0.1:8787').replace(/\/$/, '');
const ACTIVE_PROFILE = (__ENV.PROFILE || 'spike').toLowerCase();

// Hard safety guard: never allow high-VU Spike or high-RPS Breakpoint runs against external/public hosts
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

// Spike phase trends (baseline -> 15x burst -> post-spike recovery)
const spikeBaselineMs = new Trend('spike_baseline_ms', true);
const spikeBurstMs = new Trend('spike_burst_ms', true);
const spikeRecoveryMs = new Trend('spike_recovery_ms', true);

// Open-Model Breakpoint tier latency & saturation trends
const bpTierLowMs = new Trend('bp_tier_low_ms', true);
const bpTierMidMs = new Trend('bp_tier_mid_ms', true);
const bpTierHighMs = new Trend('bp_tier_high_ms', true);
const bpTierOverloadMs = new Trend('bp_tier_overload_ms', true);
const bpCooldownMs = new Trend('bp_cooldown_ms', true);

const bpTierLowErr = new Rate('bp_tier_low_error_rate');
const bpTierMidErr = new Rate('bp_tier_mid_error_rate');
const bpTierHighErr = new Rate('bp_tier_high_error_rate');
const bpTierOverloadErr = new Rate('bp_tier_overload_error_rate');
const bpUnexpected5xx = new Rate('bp_unexpected_5xx_rate');
const bpOverload503 = new Counter('bp_overload_503_total');

// Functional correlation metrics
const correlationSuccess = new Rate('correlation_success_rate');
const pizzasCorrelated = new Counter('pizzas_correlated_total');

export const options = buildSpikeBreakpointOptions(ACTIVE_PROFILE);

const client = new QuickPizzaClient(TARGET_URL);

function recordSpikePhase(durationMs) {
  const elapsedS = (Date.now() - exec.scenario.startTime) / 1000;
  if (elapsedS < 9.5) {
    spikeBaselineMs.add(durationMs);
  } else if (elapsedS >= 15 && elapsedS < 35) {
    spikeBurstMs.add(durationMs);
  } else if (elapsedS >= 42 && elapsedS < 56) {
    spikeRecoveryMs.add(durationMs);
  }
}

function recordBreakpointTier(durationMs, statusCode, expectedOk) {
  const elapsedS = (Date.now() - exec.scenario.startTime) / 1000;
  const is503 = statusCode === 503;
  const isUnexpected5xx = statusCode === 0 || (statusCode >= 500 && statusCode !== 503);
  const isTierError = !expectedOk || is503 || isUnexpected5xx;

  bpUnexpected5xx.add(isUnexpected5xx);
  if (is503) {
    bpOverload503.add(1);
  }

  if (elapsedS < 10) {
    bpTierLowMs.add(durationMs);
    bpTierLowErr.add(isTierError);
  } else if (elapsedS < 22) {
    bpTierMidMs.add(durationMs);
    bpTierMidErr.add(isTierError);
  } else if (elapsedS < 34) {
    bpTierHighMs.add(durationMs);
    bpTierHighErr.add(isTierError);
  } else if (elapsedS < 58) {
    bpTierOverloadMs.add(durationMs);
    bpTierOverloadErr.add(isTierError);
  } else if (elapsedS >= 64) {
    bpCooldownMs.add(durationMs);
  }
}

function runBreakpointIteration(profile) {
  // Weighted single-request dispatch so arrival rate == exact HTTP requests/sec:
  // 30% GET /api/config, 25% GET /api/quotes, 35% POST /api/pizza, 10% GET /api/tools (401)
  const slot = (exec.scenario.iterationInTest) % 20;

  if (slot < 6) {
    const { res } = client.getConfig();
    configDuration.add(res.timings.duration);
    recordBreakpointTier(res.timings.duration, res.status, res.status === 200);
    return;
  }

  if (slot < 11) {
    const { res } = client.getQuotes();
    quotesDuration.add(res.timings.duration);
    recordBreakpointTier(res.timings.duration, res.status, res.status === 200);
    return;
  }

  if (slot < 18) {
    const { res, body } = client.createPizza(profile);
    pizzaDuration.add(res.timings.duration);
    const ok = res.status === 200 && Boolean(body && body.pizza && body.pizza.id > 0);
    if (res.status === 200) {
      correlationSuccess.add(ok);
      if (ok) pizzasCorrelated.add(1);
    }
    recordBreakpointTier(res.timings.duration, res.status, ok);
    return;
  }

  const { res } = client.getToolsUnauthorized();
  unauthDuration.add(res.timings.duration);
  recordBreakpointTier(res.timings.duration, res.status, res.status === 401);
}

function runFullJourney(profile) {
  const thinkS = ACTIVE_PROFILE === 'spike' ? 0.15 : 0.12;

  group('GET /api/config', function () {
    const { res, body } = client.getConfig();
    configDuration.add(res.timings.duration);
    if (ACTIVE_PROFILE === 'spike') recordSpikePhase(res.timings.duration);

    check(res, {
      'config status is 200': (r) => r.status === 200,
      'config valid JSON payload': () => body !== null,
      'config target matches local-quickpizza': () => body && body.faro_app_name === 'local-quickpizza',
    });
  });

  sleep(thinkS);

  group('GET /api/quotes', function () {
    const { res, body } = client.getQuotes();
    quotesDuration.add(res.timings.duration);
    if (ACTIVE_PROFILE === 'spike') recordSpikePhase(res.timings.duration);

    check(res, {
      'quotes status is 200': (r) => r.status === 200,
      'quotes array populated': () => body && Array.isArray(body.quotes) && body.quotes.length > 0,
    });
  });

  sleep(thinkS);

  group('POST /api/pizza', function () {
    const { res, body } = client.createPizza(profile);
    pizzaDuration.add(res.timings.duration);
    if (ACTIVE_PROFILE === 'spike') recordSpikePhase(res.timings.duration);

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

  sleep(thinkS);

  group('GET /api/tools (Unauth 401)', function () {
    const { res, body } = client.getToolsUnauthorized();
    unauthDuration.add(res.timings.duration);
    if (ACTIVE_PROFILE === 'spike') recordSpikePhase(res.timings.duration);

    check(res, {
      'unauth status strictly 401': (r) => r.status === 401,
      'unauth error message matches': () => body && body.error === 'authentication failed',
    });
  });

  sleep(thinkS);
}

export default function () {
  const profile = profiles[(__VU + __ITER) % profiles.length];
  if (ACTIVE_PROFILE === 'breakpoint') {
    runBreakpointIteration(profile);
  } else {
    runFullJourney(profile);
  }
}

export function handleSummary(data) {
  const fileMap = {
    spike: 'results/k6_spike_summary.json',
    breakpoint: 'results/k6_breakpoint_summary.json',
    defect: 'results/k6_defect_summary.json',
  };
  const outFile = fileMap[ACTIVE_PROFILE] || 'results/k6_spike_summary.json';
  return {
    [outFile]: JSON.stringify(data, null, 2),
  };
}
