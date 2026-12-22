import http from 'k6/http';
import { check, sleep, group } from 'k6';
import { SharedArray } from 'k6/data';
import { Rate, Trend, Counter } from 'k6/metrics';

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

// Custom per-endpoint metrics for apples-to-apples comparison with Apache JMeter
const configDuration = new Trend('ep_config_duration', true);
const quotesDuration = new Trend('ep_quotes_duration', true);
const pizzaDuration = new Trend('ep_pizza_duration', true);
const unauthDuration = new Trend('ep_unauth_duration', true);
const correlationSuccess = new Rate('correlation_success_rate');
const pizzasCorrelated = new Counter('pizzas_correlated_total');

const BASE_URL = __ENV.TARGET_URL || 'https://quickpizza.grafana.com';
// Official QuickPizza public sandbox demo token (override via QUICKPIZZA_TOKEN env var)
const DEMO_TOKEN = __ENV.QUICKPIZZA_TOKEN || 'abcdef0123456789';

// Ultra-safe load profile: 70% below polite public sandbox limit (~15-20 VUs) -> Max 5 VUs
export const options = {
  stages: [
    { duration: '15s', target: 5 }, // Gentle ramp-up to 5 VUs
    { duration: '45s', target: 5 }, // Steady state at 5 VUs
    { duration: '10s', target: 0 }, // Graceful ramp-down
  ],
  thresholds: {
    http_req_failed: ['rate<0.01'],
    http_req_duration: ['p(95)<2000'],
    ep_config_duration: ['p(95)<2000'],
    ep_quotes_duration: ['p(95)<2000'],
    ep_pizza_duration: ['p(95)<2000'],
    ep_unauth_duration: ['p(95)<2000'],
    checks: ['rate==1.0'],
    correlation_success_rate: ['rate==1.0'],
  },
  summaryTrendStats: ['avg', 'min', 'med', 'p(90)', 'p(95)', 'p(99)', 'max', 'count'],
};

const expect401 = http.expectedStatuses(401);

export default function () {
  const profile = profiles[(__VU + __ITER) % profiles.length];

  // TC-01: GET /api/config
  group('TC-01 GET /api/config', function () {
    const res = http.get(`${BASE_URL}/api/config`, {
      tags: { endpoint: 'GET /api/config', tc: 'TC-01' },
    });
    configDuration.add(res.timings.duration);

    let body = null;
    try {
      body = res.json();
    } catch (_) {
      body = null;
    }

    check(res, {
      'TC-01 status is 200': (r) => r.status === 200,
      'TC-01 valid JSON config': () => body !== null,
      'TC-01 app name matches quickpizza': () => body && body.faro_app_name === 'quickpizza.grafana.com',
    });
  });

  sleep(2.5);

  // TC-02: GET /api/quotes
  group('TC-02 GET /api/quotes', function () {
    const res = http.get(`${BASE_URL}/api/quotes`, {
      tags: { endpoint: 'GET /api/quotes', tc: 'TC-02' },
    });
    quotesDuration.add(res.timings.duration);

    let body = null;
    try {
      body = res.json();
    } catch (_) {
      body = null;
    }

    check(res, {
      'TC-02 status is 200': (r) => r.status === 200,
      'TC-02 quotes array present': () => body && Array.isArray(body.quotes) && body.quotes.length > 0,
    });
  });

  sleep(2.5);

  // TC-03: POST /api/pizza (CSV parameterized + JSON correlation)
  group('TC-03 POST /api/pizza', function () {
    const payload = JSON.stringify({
      maxCaloriesPerSlice: profile.maxCaloriesPerSlice,
      mustBeVegetarian: profile.mustBeVegetarian,
      excludedIngredients: [],
      excludedTools: [],
      maxNumberOfToppings: profile.maxNumberOfToppings,
      minNumberOfToppings: profile.minNumberOfToppings,
      customName: '',
    });

    const res = http.post(`${BASE_URL}/api/pizza`, payload, {
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Token ${DEMO_TOKEN}`,
      },
      tags: { endpoint: 'POST /api/pizza', tc: 'TC-03', profile: profile.profileLabel },
    });
    pizzaDuration.add(res.timings.duration);

    let body = null;
    try {
      body = res.json();
    } catch (_) {
      body = null;
    }

    const correlatedId = body && body.pizza ? body.pizza.id : null;
    const correlatedName = body && body.pizza ? body.pizza.name : null;
    const ingCount = body && body.pizza && Array.isArray(body.pizza.ingredients) ? body.pizza.ingredients.length : 0;
    const hasCorrelation = Boolean(correlatedId && correlatedId > 0 && correlatedName);

    correlationSuccess.add(hasCorrelation);
    if (hasCorrelation) {
      pizzasCorrelated.add(1);
    }

    check(res, {
      'TC-03 status is 200': (r) => r.status === 200,
      'TC-03 correlated pizza.id > 0': () => hasCorrelation,
      'TC-03 ingredients array populated': () => ingCount > 0,
      'TC-03 vegetarian constraint honored': () =>
        !profile.mustBeVegetarian || (body && body.vegetarian === true),
    });
  });

  sleep(2.5);

  // TC-04: GET /api/tools without token (Negative Security Guard under concurrent load)
  group('TC-04 GET /api/tools (Unauth 401)', function () {
    const res = http.get(`${BASE_URL}/api/tools`, {
      responseCallback: expect401,
      tags: { endpoint: 'GET /api/tools (401)', tc: 'TC-04' },
    });
    unauthDuration.add(res.timings.duration);

    let body = null;
    try {
      body = res.json();
    } catch (_) {
      body = null;
    }

    check(res, {
      'TC-04 status strictly 401': (r) => r.status === 401,
      'TC-04 returns authentication failed error': () =>
        body && body.error === 'authentication failed',
    });
  });

  sleep(2.5);
}

export function handleSummary(data) {
  return {
    'results/k6_summary.json': JSON.stringify(data, null, 2),
  };
}
