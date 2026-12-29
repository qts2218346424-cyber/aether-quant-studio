import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { webcrypto } from 'node:crypto';
import vm from 'node:vm';

const chart = readFileSync(new URL('../static/js/02-chart-and-indicators.js', import.meta.url), 'utf8');
const workbench = readFileSync(new URL('../static/js/03-ws-orders-diagnostics.js', import.meta.url), 'utf8');

const keys = [];
const order = vm.createContext({
  crypto: webcrypto,
  fetch: async (_path, options) => {
    keys.push(options.headers['Idempotency-Key']);
    if (keys.length === 1) throw new Error('synthetic lost response');
    return new Response(JSON.stringify({ok: true}), {headers: {'Content-Type': 'application/json'}});
  },
});
const helperStart = chart.indexOf('const pendingOrderIntentKeys');
const helperEnd = chart.indexOf('async function submitChartLimitOrder', helperStart);
vm.runInContext(chart.slice(helperStart, helperEnd), order);
const first = () => order.fetchOrderIntent('/api/close', {symbol: 'BTCUSDT'});
await assert.rejects(first, /lost response/);
await first();
await first();
assert.equal(keys[0], keys[1]);
assert.notEqual(keys[1], keys[2]);

const state = { dataset: {runtimeState: 'connected'}, textContent: '' };
const dot = { className: 'conn-dot on' };
const context = vm.createContext({
  document: {
    getElementById: name => {
      if (name === 'ws-text') return state;
      if (name === 'ws-dot') return dot;
      throw new Error('stale snapshot must not rewrite account fields');
    },
  },
});
const updateStart = workbench.indexOf('function updateUI(d)');
const updateEnd = workbench.indexOf('  // Stats', updateStart);
vm.runInContext(workbench.slice(updateStart, updateEnd) + '}', context);
context.updateUI({error: 'fixture 403', balance: 0, positions: []});
assert.equal(state.dataset.runtimeState, 'disconnected');
assert.match(state.textContent, /last snapshot/);
assert.equal(dot.className, 'conn-dot');
