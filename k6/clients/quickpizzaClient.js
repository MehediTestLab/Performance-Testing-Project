/**
 * Reusable Endpoint Client Layer for Grafana QuickPizza (k6).
 * Centralizes BASE_URL, auth headers, expected negative statuses, and safe JSON parsing.
 */
import http from 'k6/http';

const expect401 = http.expectedStatuses(401);

export function parseJsonSafe(res) {
  try {
    return res.json();
  } catch (_) {
    return null;
  }
}

export class QuickPizzaClient {
  constructor(
    baseUrl = __ENV.TARGET_URL || 'https://quickpizza.grafana.com',
    demoToken = __ENV.QUICKPIZZA_TOKEN || 'abcdef0123456789'
  ) {
    this.baseUrl = baseUrl.replace(/\/$/, '');
    this.demoToken = demoToken;
  }

  getConfig() {
    const res = http.get(`${this.baseUrl}/api/config`, {
      tags: { endpoint: 'GET /api/config', tc: 'TC-01' },
    });
    return { res, body: parseJsonSafe(res) };
  }

  getQuotes() {
    const res = http.get(`${this.baseUrl}/api/quotes`, {
      tags: { endpoint: 'GET /api/quotes', tc: 'TC-02' },
    });
    return { res, body: parseJsonSafe(res) };
  }

  createPizza(profile) {
    const payload = JSON.stringify({
      maxCaloriesPerSlice: profile.maxCaloriesPerSlice,
      mustBeVegetarian: profile.mustBeVegetarian,
      excludedIngredients: [],
      excludedTools: [],
      maxNumberOfToppings: profile.maxNumberOfToppings,
      minNumberOfToppings: profile.minNumberOfToppings,
      customName: '',
    });

    const res = http.post(`${this.baseUrl}/api/pizza`, payload, {
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Token ${this.demoToken}`,
      },
      tags: { endpoint: 'POST /api/pizza', tc: 'TC-03', profile: profile.profileLabel },
    });
    return { res, body: parseJsonSafe(res) };
  }

  getToolsUnauthorized() {
    const res = http.get(`${this.baseUrl}/api/tools`, {
      responseCallback: expect401,
      tags: { endpoint: 'GET /api/tools (401)', tc: 'TC-04' },
    });
    return { res, body: parseJsonSafe(res) };
  }
}
