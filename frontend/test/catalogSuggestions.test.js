import assert from 'node:assert/strict'
import test from 'node:test'
import { createSuggestionController, normalizeSuggestions, suggestionDestination, suggestionQuery } from '../src/utils/catalogSuggestions.js'
import { soldQuantity, soldQuantityLabel } from '../src/utils/storefrontProduct.js'

const item = label => ({ type: 'flower', label, query: label })
const settle = () => new Promise(resolve => setImmediate(resolve))
function harness(options = {}) {
  const timers = new Map(), states = [], requests = []
  let next = 0
  const controller = createSuggestionController({
    cache: new Map(), onState: value => states.push(value),
    schedule(fn) { timers.set(++next, fn); return next }, cancel(id) { timers.delete(id) },
    fetchSuggestions(query, signal) { return new Promise((resolve, reject) => requests.push({ query, signal, resolve, reject })) },
    ...options,
  })
  return { controller, timers, states, requests, run() { const job = timers.values().next().value; timers.clear(); return job?.() } }
}

test('Debounce sends only the latest catalog query and clear aborts an outstanding request', async () => {
  const h = harness()
  h.controller.search('hoa'); h.controller.search('hoa hong'); h.controller.search('hoa hồng')
  assert.equal(h.timers.size, 1)
  const pending = h.run()
  assert.equal(h.requests.length, 1)
  assert.equal(h.requests[0].query, 'hoa hồng')
  h.controller.search('')
  assert.equal(h.requests[0].signal.aborted, true)
  assert.deepEqual(h.states.at(-1), { query: '', status: 'idle', items: [] })
  h.requests[0].resolve({ query: 'hoa hồng', items: [item('Hoa hồng')] })
  await pending
  assert.equal(h.states.at(-1).status, 'idle')
})

test('Out of order responses and unmounted components cannot overwrite a newer query', async () => {
  const h = harness()
  h.controller.search('hồng'); const old = h.run()
  h.controller.search('ly'); const current = h.run()
  h.requests[1].resolve({ query: 'ly', items: [item('Ly trắng')] }); await current
  h.requests[0].resolve({ query: 'hồng', items: [item('Hồng đỏ')] }); await old
  assert.equal(h.states.at(-1).query, 'ly')
  assert.equal(h.states.at(-1).items[0].label, 'Ly trắng')
  h.controller.search('tulip'); const disposed = h.run(); const count = h.states.length
  h.controller.dispose()
  assert.equal(h.requests[2].signal.aborted, true)
  h.requests[2].resolve({ query: 'tulip', items: [item('Tulip')] }); await disposed
  assert.equal(h.states.length, count)
})

test('Catalog cache has finite TTL and LRU capacity including empty results', async () => {
  let now = 0, calls = 0
  const cache = new Map()
  const h = harness({ cache, now: () => now, ttl: 100, capacity: 2,
    fetchSuggestions: async query => { calls++; return { query, items: query === 'empty' ? [] : [item(query)] } } })
  for (const query of ['rose', 'empty']) { h.controller.search(query); await h.run() }
  h.controller.search('empty'); assert.equal(h.states.at(-1).status, 'ready'); assert.equal(calls, 2)
  h.controller.search('rose'); assert.equal(calls, 2)
  h.controller.search('lily'); await h.run()
  assert.deepEqual([...cache.keys()], ['rose', 'lily'])
  now = 101; h.controller.search('rose'); await h.run(); assert.equal(calls, 4)
})

test('Malformed or mismatched responses show an error without fabricated suggestions', async () => {
  for (const response of [[], { query: 'rose' }, { query: 'other', items: [item('other')] }]) {
    const h = harness({ fetchSuggestions: async () => response })
    h.controller.search('rose'); await h.run()
    assert.deepEqual(h.states.at(-1), { query: 'rose', status: 'error', items: [] })
  }
  const h = harness({ fetchSuggestions: async () => { throw new Error('offline') } })
  h.controller.search('rose'); await h.run(); await settle()
  assert.equal(h.states.at(-1).status, 'error')
})

test('Suggestion rendering accepts only bounded real catalog fields and internal destinations', () => {
  assert.equal(suggestionQuery('  hoa hồng  '), 'hoa hồng')
  assert.equal(suggestionQuery('x'.repeat(201)).length, 200)
  const normalized = normalizeSuggestions({ items: [null, { type: 'unknown', label: 'x', query: 'x' },
    { type: 'product', label: 'Hoa hồng', query: 'hồng', product_id: 7, href: 'https://evil.invalid' },
    { type: 'shop', label: 'Cửa hàng', query: 'shop', shop_id: -1 }] })
  assert.equal(normalized.length, 2)
  assert.equal(suggestionDestination('hồng', normalized[0]), '/product/7')
  assert.equal(suggestionDestination('shop', normalized[1]), '/search?q=shop')
  assert.equal(suggestionDestination('shop', { type: 'shop', shop_id: 3 }), '/shop/3')
  assert.equal(suggestionDestination(''), '/search')
  assert.equal(normalizeSuggestions({ items: Array.from({ length: 20 }, () => item('Hồng')) }).length, 8)
})

test('Sold quantities distinguish verified zero from missing, malformed and unsafe values', () => {
  assert.equal(soldQuantity(0), 0)
  assert.equal(soldQuantity(2000), 2000)
  assert.equal(soldQuantityLabel(2000), 'Đã bán 2.000')
  assert.equal(soldQuantityLabel(2, 'PARTIAL'), 'Đã xác minh 2 đã bán')
  assert.equal(soldQuantityLabel(null, 'UNAVAILABLE'), 'Đã bán: chưa đủ dữ liệu xác minh')
  assert.equal(soldQuantityLabel(0, 'NONE'), 'Đã bán 0')
  for (const value of [null, undefined, '', '0', false, -1, 0.5, NaN, Infinity, 2 ** 53]) {
    assert.equal(soldQuantity(value), null)
    assert.equal(soldQuantityLabel(value), 'Đã bán: chưa xác định')
  }
})
