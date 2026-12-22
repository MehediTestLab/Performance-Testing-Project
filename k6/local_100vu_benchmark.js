/**
 * Grafana k6 Local 100-VU Head-to-Head Benchmark (Paired with Apache JMeter 5.6.3).
 *
 * Parity Design (100% identical workload to jmeter/local_100vu_benchmark.jmx):
 * - Target: http://127.0.0.1:8787 (strictly loopback-guarded)
 * - Concurrency: 100 VUs (10s ramp-up -> 50s steady state = 60s total)
 * - Think time: 150ms between each of the 4 API endpoints
 * - Assertions: HTTP status, JSON schema, CSV parameterization, pizza.id correlation, negative 401 guard
 */

import { check, sleep, group } from 'k6';
import { SharedArray } from 'k6/data';
import { Rate, Trend, Counter } from 'k6/metrics';

import { QuickPizzaClient } from './clients/quickpizzaClient.js';

const TARGET_URL = (__ENV.TARGET_URL || 'http://127.0.0.1:8787').replace(/\/$/, '');

// Hard loopback safety guard: never allow 100-VU load runs against external/public hosts
if (!/^https?:\/\/(127\.0\.0\.1|localhost)(:\d+)?$/i.test(TARGET_URL)) {
  throw new Error(
    `SAFETY BLOCK: Refusing to run 100-VU head-to-head benchmark against non-local target '${TARGET_URL}'.`
  );
}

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

const configDuration = new Trend('ep_config_duration', true);
const quotesDuration = new Trend('ep_quotes_duration', true);
const pizzaDuration = new Trend('ep_pizza_duration', true);
const unauthDuration = new Trend('ep_unauth_duration', true);

const correlationSuccess = new Rate('correlation_success_rate');
const pizzasCorrelated = new Counter('pizzas_correlated_total');

export const options = {
  scenarios: {
    local_100vu: {
      executor: 'ramping-vus',
      startVUs: 0,
      stages: [
        { duration: '10s', target: 100 }, // Ramp up 0 -> 100 VUs (matches JMeter ramp_time=10s)
        { duration: '50s', target: 100 }, // Steady state at 100 VUs (total 60s, matches JMeter duration=60s)
      ],
      gracefulRampDown: '5s',
      gracefulStop: '5s',
    },
  },
  thresholds: {
    http_req_failed: ['rate<0.01'],
    http_req_duration: ['p(95)<500'],
    ep_config_duration: ['p(95)<400'],
    ep_quotes_duration: ['p(95)<400'],
    ep_pizza_duration: ['p(95)<500'],
    ep_unauth_duration: ['p(95)<350'],
    checks: ['rate==1.0'],
    correlation_success_rate: ['rate==1.0'],
  },
  summaryTrendStats: ['avg', 'min', 'med', 'p(90)', 'p(95)', 'p(99)', 'max', 'count'],
};

const client = new QuickPizzaClient(TARGET_URL);
const THINK_TIME_S = 0.15;

export default function () {
  const profile = profiles[(__VU + __ITER) % profiles.length];

  group('TC-01 GET /api/config', function () {
    const { res, body } = client.getConfig();
    configDuration.add(res.timings.duration);

    check(res, {
      'config status is 200': (r) => r.status === 200,
      'config valid JSON payload': () => body !== null,
      'config target matches local-quickpizza': () => body && body.faro_app_name === 'local-quickpizza',
    });
  });

  sleep(THINK_TIME_S);

  group('TC-02 GET /api/quotes', function () {
    const { res, body } = client.getQuotes();
    quotesDuration.add(res.timings.duration);

    check(res, {
      'quotes status is 200': (r) => r.status === 200,
      'quotes array populated': () => body && Array.isArray(body.quotes) && body.quotes.length > 0,
    });
  });

  sleep(THINK_TIME_S);

  group('TC-03 POST /api/pizza', function () {
    const { res, body } = client.createPizza(profile);
    pizzaDuration.add(res.timings.duration);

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

  group('TC-04 GET /api/tools (Unauth 401)', function () {
    const { res, body } = client.getToolsUnauthorized();
    unauthDuration.add(res.timings.duration);

    check(res, {
      'unauth status strictly 401': (r) => r.status === 401,
      'unauth error message matches': () => body && body.error === 'authentication failed',
    });
  });

  sleep(THINK_TIME_S);
}

export function handleSummary(data) {
  return {
    'results/k6_100vu_summary.json': JSON.stringify(data, null, 2),
  };
}
