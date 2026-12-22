/**
 * Local Self-Hosted REST API Target for Controlled Stress & Soak Performance Testing.
 *
 * Security & Safety:
 * - Zero external dependencies (Node.js built-in http module only).
 * - Strictly binds to loopback 127.0.0.1 so it is never exposed to external networks.
 * - Uses a bounded ring buffer (max 500 records) so healthy runs exhibit zero memory leak.
 * - Simulates realistic backend I/O latency + concurrency backpressure above 35 active requests.
 */

'use strict';

const http = require('http');

const HOST = '127.0.0.1';
const PORT = Number(process.env.PORT || 8787);
const DEMO_TOKEN = process.env.LOCAL_DEMO_TOKEN || 'abcdef0123456789';
const MAX_RING_SIZE = 500;

const QUOTES = [
  'Consistent tail latency beats peak benchmarks every single day.',
  'Measure p95 and p99 before trusting average response times.',
  'Always validate recovery after peak stress subsides.',
  'Bounded buffers keep long-running soak tests memory-stable.',
  'Auth middleware must fail closed cleanly under heavy concurrency.',
  'Self-hosted loopback targets make high-VU load testing 100% safe.',
];

const VEG_TOPPINGS = [
  { name: 'Mozzarella', calories: 90, vegetarian: true },
  { name: 'Basil', calories: 15, vegetarian: true },
  { name: 'Mushrooms', calories: 40, vegetarian: true },
  { name: 'Bell Peppers', calories: 35, vegetarian: true },
  { name: 'Black Olives', calories: 65, vegetarian: true },
  { name: 'Spinach', calories: 25, vegetarian: true },
  { name: 'Roasted Garlic', calories: 30, vegetarian: true },
];

const MEAT_TOPPINGS = [
  { name: 'Pepperoni', calories: 140, vegetarian: false },
  { name: 'Italian Sausage', calories: 155, vegetarian: false },
  { name: 'Grilled Chicken', calories: 110, vegetarian: false },
];

const DOUGHS = ['Thin Crust', 'Artisan Sourdough', 'Neapolitan', 'Whole Wheat'];

const startedAtMs = Date.now();
let nextPizzaId = 1000;
let activeRequests = 0;

function createMetricsState() {
  return {
    totalRequests: 0,
    peakConcurrency: 0,
    statusCounts: {},
    recentOrders: [],
  };
}

let state = createMetricsState();

function recordStatus(code) {
  const key = String(code);
  state.statusCounts[key] = (state.statusCounts[key] || 0) + 1;
}

function getMemoryTelemetry() {
  const mem = process.memoryUsage();
  return {
    rssMB: Number((mem.rss / (1024 * 1024)).toFixed(2)),
    heapUsedMB: Number((mem.heapUsed / (1024 * 1024)).toFixed(2)),
    heapTotalMB: Number((mem.heapTotal / (1024 * 1024)).toFixed(2)),
  };
}

function sendJson(res, statusCode, payload) {
  recordStatus(statusCode);
  const body = JSON.stringify(payload);
  res.writeHead(statusCode, {
    'Content-Type': 'application/json; charset=utf-8',
    'Content-Length': Buffer.byteLength(body),
    'X-Target-Mode': 'self-hosted-localhost',
  });
  res.end(body);
}

function readJsonBody(req) {
  return new Promise((resolve, reject) => {
    let raw = '';
    req.on('data', (chunk) => {
      raw += chunk;
      if (raw.length > 65536) {
        reject(new Error('Payload too large'));
      }
    });
    req.on('end', () => {
      if (!raw) {
        resolve({});
        return;
      }
      try {
        resolve(JSON.parse(raw));
      } catch (err) {
        reject(new Error('Invalid JSON payload'));
      }
    });
    req.on('error', reject);
  });
}

function computeDelayMs(baseMin, jitter, weight = 1.0) {
  const base = baseMin + Math.floor(Math.random() * jitter);
  // Simulate realistic connection-pool queuing when concurrent active requests exceed 35
  const queueOverload = Math.max(0, activeRequests - 35);
  const backpressure = Math.min(180, Math.round(queueOverload * 2.4 * weight));
  return base + backpressure;
}

function buildPizza(reqBody) {
  const mustBeVeg = Boolean(reqBody.mustBeVegetarian);
  const minTop = Math.max(1, Number(reqBody.minNumberOfToppings) || 2);
  const maxTop = Math.max(minTop, Number(reqBody.maxNumberOfToppings) || 4);
  const maxCal = Math.max(300, Number(reqBody.maxCaloriesPerSlice) || 1000);

  const pool = mustBeVeg ? VEG_TOPPINGS : VEG_TOPPINGS.concat(MEAT_TOPPINGS);
  const desiredCount = Math.min(pool.length, minTop + Math.floor(Math.random() * (maxTop - minTop + 1)));

  const ingredients = [];
  const startIdx = nextPizzaId % pool.length;
  for (let i = 0; i < desiredCount; i += 1) {
    ingredients.push(pool[(startIdx + i) % pool.length]);
  }

  const baseDoughCal = 220;
  const toppingCal = ingredients.reduce((acc, item) => acc + item.calories, 0);
  const totalCal = Math.min(maxCal, baseDoughCal + toppingCal);
  const isVegetarian = ingredients.every((item) => item.vegetarian);

  nextPizzaId += 1;
  const pizzaId = nextPizzaId;
  const dough = DOUGHS[pizzaId % DOUGHS.length];
  const name = reqBody.customName && String(reqBody.customName).trim()
    ? String(reqBody.customName).trim()
    : `${isVegetarian ? 'Garden' : 'Artisan'} Pie #${pizzaId}`;

  // Bounded ring buffer prevents unbounded heap growth during extended soak runs
  if (state.recentOrders.length >= MAX_RING_SIZE) {
    state.recentOrders.shift();
  }
  state.recentOrders.push({ id: pizzaId, vegetarian: isVegetarian, calories: totalCal });

  return {
    pizza: {
      id: pizzaId,
      name,
      dough: { name: dough },
      ingredients,
    },
    calories: totalCal,
    vegetarian: isVegetarian,
  };
}

function hasValidAuth(req) {
  const header = req.headers.authorization || '';
  return header === `Token ${DEMO_TOKEN}`;
}

const server = http.createServer(async (req, res) => {
  const urlPath = (req.url || '/').split('?')[0];

  // Control/telemetry routes do not add artificial workload delay
  if (req.method === 'GET' && urlPath === '/health') {
    const body = JSON.stringify({
      status: 'ok',
      host: HOST,
      port: PORT,
      activeRequests,
      uptimeSec: Number(((Date.now() - startedAtMs) / 1000).toFixed(1)),
    });
    res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8' });
    res.end(body);
    return;
  }

  if (req.method === 'GET' && urlPath === '/api/metrics') {
    const body = JSON.stringify({
      totalRequests: state.totalRequests,
      activeRequests,
      peakConcurrency: state.peakConcurrency,
      statusCounts: state.statusCounts,
      recentOrdersStored: state.recentOrders.length,
      uptimeSec: Number(((Date.now() - startedAtMs) / 1000).toFixed(1)),
      ...getMemoryTelemetry(),
    });
    res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8' });
    res.end(body);
    return;
  }

  if (req.method === 'POST' && urlPath === '/api/metrics/reset') {
    state = createMetricsState();
    const body = JSON.stringify({ status: 'reset', ...getMemoryTelemetry() });
    res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8' });
    res.end(body);
    return;
  }

  activeRequests += 1;
  state.totalRequests += 1;
  if (activeRequests > state.peakConcurrency) {
    state.peakConcurrency = activeRequests;
  }

  const finish = (statusCode, payload) => {
    activeRequests = Math.max(0, activeRequests - 1);
    if (!res.writableEnded) {
      sendJson(res, statusCode, payload);
    }
  };

  try {
    if (req.method === 'GET' && urlPath === '/api/config') {
      const delay = computeDelayMs(4, 6, 0.7);
      setTimeout(() => {
        finish(200, {
          faro_app_name: 'local-quickpizza',
          environment: 'self-hosted-localhost',
          version: '1.0.0',
          max_ring_size: MAX_RING_SIZE,
        });
      }, delay);
      return;
    }

    if (req.method === 'GET' && urlPath === '/api/quotes') {
      const delay = computeDelayMs(6, 7, 0.8);
      setTimeout(() => {
        finish(200, { quotes: QUOTES });
      }, delay);
      return;
    }

    if (req.method === 'POST' && urlPath === '/api/pizza') {
      if (!hasValidAuth(req)) {
        const delay = computeDelayMs(2, 4, 0.4);
        setTimeout(() => finish(401, { error: 'authentication failed' }), delay);
        return;
      }
      const body = await readJsonBody(req);
      const delay = computeDelayMs(12, 10, 1.2);
      setTimeout(() => {
        const result = buildPizza(body);
        finish(200, result);
      }, delay);
      return;
    }

    if (req.method === 'GET' && urlPath === '/api/tools') {
      const delay = computeDelayMs(2, 4, 0.5);
      if (!hasValidAuth(req)) {
        setTimeout(() => finish(401, { error: 'authentication failed' }), delay);
        return;
      }
      setTimeout(() => finish(200, { tools: ['oven', 'pizza-cutter', 'peel'] }), delay);
      return;
    }

    finish(404, { error: 'not found' });
  } catch (err) {
    finish(400, { error: err.message || 'bad request' });
  }
});

server.keepAliveTimeout = 65000;
server.headersTimeout = 66000;

server.listen(PORT, HOST, () => {
  console.log(`Local QuickPizza performance target listening on http://${HOST}:${PORT}`);
});

function shutdown() {
  server.close(() => process.exit(0));
  setTimeout(() => process.exit(0), 2000).unref();
}

process.on('SIGINT', shutdown);
process.on('SIGTERM', shutdown);
