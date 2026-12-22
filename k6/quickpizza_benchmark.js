import { check, sleep, group } from 'k6';
import { SharedArray } from 'k6/data';
import { Rate, Trend, Counter } from 'k6/metrics';

import { buildOptions } from './config/profiles.js';
import { QuickPizzaClient } from './clients/quickpizzaClient.js';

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

const ACTIVE_PROFILE = (__ENV.PROFILE || 'load').toLowerCase();
const THINK_TIME_S = ACTIVE_PROFILE === 'smoke' ? 0.5 : 2.5;

export const options = buildOptions(ACTIVE_PROFILE);

const client = new QuickPizzaClient();

export default function () {
  const profile = profiles[(__VU + __ITER) % profiles.length];

  // TC-01: GET /api/config
  group('TC-01 GET /api/config', function () {
    const { res, body } = client.getConfig();
    configDuration.add(res.timings.duration);

    check(res, {
      'TC-01 status is 200': (r) => r.status === 200,
      'TC-01 valid JSON config': () => body !== null,
      'TC-01 app name matches quickpizza': () => body && body.faro_app_name === 'quickpizza.grafana.com',
    });
  });

  sleep(THINK_TIME_S);

  // TC-02: GET /api/quotes
  group('TC-02 GET /api/quotes', function () {
    const { res, body } = client.getQuotes();
    quotesDuration.add(res.timings.duration);

    check(res, {
      'TC-02 status is 200': (r) => r.status === 200,
      'TC-02 quotes array present': () => body && Array.isArray(body.quotes) && body.quotes.length > 0,
    });
  });

  sleep(THINK_TIME_S);

  // TC-03: POST /api/pizza (CSV parameterized + JSON correlation)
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
      'TC-03 status is 200': (r) => r.status === 200,
      'TC-03 correlated pizza.id > 0': () => hasCorrelation,
      'TC-03 ingredients array populated': () => ingCount > 0,
      'TC-03 vegetarian constraint honored': () =>
        !profile.mustBeVegetarian || (body && body.vegetarian === true),
    });
  });

  sleep(THINK_TIME_S);

  // TC-04: GET /api/tools without token (Negative Security Guard under concurrent load)
  group('TC-04 GET /api/tools (Unauth 401)', function () {
    const { res, body } = client.getToolsUnauthorized();
    unauthDuration.add(res.timings.duration);

    check(res, {
      'TC-04 status strictly 401': (r) => r.status === 401,
      'TC-04 returns authentication failed error': () =>
        body && body.error === 'authentication failed',
    });
  });

  sleep(THINK_TIME_S);
}

export function handleSummary(data) {
  const outFile = ACTIVE_PROFILE === 'smoke' ? 'results/k6_smoke_summary.json' : 'results/k6_summary.json';
  return {
    [outFile]: JSON.stringify(data, null, 2),
  };
}
