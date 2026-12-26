import assert from 'node:assert/strict'
import test from 'node:test'
import { readFileSync } from 'node:fs'

// Execute the actual request implementation with browser/build bindings supplied.
const source = readFileSync(new URL('../src/services/api.js', import.meta.url), 'utf8')
  .replace(/^import .* from '\.\/media'\r?\n/, '')
  .replaceAll('import.meta.env', '({ VITE_COMMERCIAL_LIVE: "true" })')
  .replace(/^export \{ API_BASE \}\s*$/m, '')
  .replace(/\bexport /g, '')
function client(status, payload, responseHeaders = {}) {
  let calls = 0
  const requests = []
  const storage = { getItem: () => null, removeItem() {}, setItem() {} }
  const events = []
  let reloads = 0
  const { api, request, setToken, getToken } = new Function('fetch', 'localStorage', 'window', 'CustomEvent', 'FormData', 'API_BASE', 'evidenceURL',
    source + '\nreturn { api, request, setToken, getToken }')(async (url, options) => {
      calls++
      requests.push({ url, options })
      return new Response(JSON.stringify(payload), { status, headers: { 'Content-Type': 'application/json', 'Retry-After': '7', ...responseHeaders } })
    }, storage, { dispatchEvent(event) { events.push(event) }, location: { reload() { reloads++ } } },
    class { constructor(type, options) { this.type = type; this.detail = options?.detail } }, FormData, '/api/v1', value => value)
  return { api, request, setToken, getToken, events, requests, reloads: () => reloads, calls: () => calls }
}

test('catalog image search sends same-origin credentials and a session marker only for authenticated mode', async () => {
  const c = client(200, { id: 1, role: 'CUSTOMER' }, { 'X-AI-Flower-Session': 'fixture-session-marker' })
  await c.api.me()
  const payload = { local_embedding: [1], local_image_sha256: 'fixture' }
  await c.api.catalogImageSearch(payload)
  await c.api.catalogImageSearch(payload, undefined, true)
  const [, guest, customer] = c.requests
  assert.equal(guest.url, '/api/v1/catalog/image-search')
  assert.equal(customer.url, guest.url)
  assert.equal(guest.options.credentials, 'omit')
  assert.equal(guest.options.headers['X-AI-Flower-Session'], undefined)
  assert.equal(customer.options.credentials, 'same-origin')
  assert.equal(customer.options.headers['X-AI-Flower-Session'], 'fixture-session-marker')
  assert.equal(customer.options.headers.Authorization, undefined)
  assert.deepEqual(JSON.parse(customer.options.body), payload)
})
for (const status of [401, 429, 500]) {
  test(`malformed ${status} login response preserves status and does not retry POST`, async () => {
    for (const payload of [null, [], 'unexpected', { detail: [null] }, { detail: [{ other: 'internal' }] }]) {
      const c = client(status, payload)
      await assert.rejects(c.api.login('customer@example.org', 'TEST-ONLY'), error => {
        assert.equal(error.status, status)
        assert.equal(error.retryAfterSeconds, 7)
        assert.match(error.message, /Vui lòng|Có lỗi/)
        assert.doesNotMatch(error.message, /TypeError|Cannot read|internal|\{|\}/)
        return true
      })
      assert.equal(c.calls(), 1)
    }
  })
}
test('valid auth errors retain the contract and validation messages', async () => {
  for (const [payload, message] of [
    [{ detail: 'Incorrect email or password' }, 'Incorrect email or password'],
    [{ detail: { code: 'RATE_LIMIT', message: 'Vui lòng thử lại sau.' } }, 'Vui lòng thử lại sau.'],
    [{ detail: [null, { msg: 'Điện thoại không hợp lệ.' }] }, 'Điện thoại không hợp lệ.'],
  ]) {
    const c = client(401, payload)
    await assert.rejects(c.api.login('customer@example.org', 'TEST-ONLY'), error => error.status === 401 && error.message === message)
  }
})

test('voucher validation metadata keeps valid issues without crashing on malformed entries', async () => {
  const c = client(422, { detail: [null, { msg: 'Giá trị không hợp lệ.', type: 'value_error', loc: ['body', 'discount_value'] }, { msg: 'Thiếu metadata' }] })
  await assert.rejects(c.api.createVoucher({}), error => {
    assert.equal(error.status, 422)
    assert.deepEqual(error.validationIssues, [{ type: 'value_error', loc: ['body', 'discount_value'] }])
    return true
  })
  assert.equal(c.calls(), 1)
})

test('structured error code and image-search reason remain available', async () => {
  const c = client(429, { detail: { code: 'VISION_QUOTA', message: 'Vui lòng thử lại sau.' }, vision_reason: 'quota_exhausted' })
  await assert.rejects(c.request('/ai/image-search', { method: 'POST', body: new FormData() }), error => {
    assert.equal(error.status, 429)
    assert.equal(error.code, 'VISION_QUOTA')
    assert.equal(error.visionReason, 'quota_exhausted')
    assert.equal(error.retryAfterSeconds, 7)
    return true
  })
  assert.equal(c.calls(), 1)
})

test('ordinary logout 401 stays owned by logout completion; other protected 401 still expires the session', async () => {
  const logout = client(401, null)
  const token = logout.setToken()
  await assert.rejects(logout.api.logout(), error => error.status === 401 && error.sessionTransitionHandled === false)
  assert.equal(logout.getToken(), token)
  assert.equal(logout.events.length, 0)
  const protectedRead = client(401, null)
  protectedRead.setToken()
  await assert.rejects(protectedRead.api.cart(), error => error.status === 401)
  assert.equal(protectedRead.getToken(), null)
  assert.equal(protectedRead.events[0].type, 'flowerai-session-expired')
})

test('session replacement and shared-cookie reload retain their dedicated transitions', async () => {
  for (const detail of ['SESSION_REPLACED', 'SESSION_CHANGED']) {
    const c = client(401, { detail })
    const token = c.setToken()
    await assert.rejects(c.api.logout(), error => error.status === 401 && error.sessionTransitionHandled === true)
    if (detail === 'SESSION_REPLACED') {
      assert.equal(c.getToken(), null)
      assert.equal(c.events[0].detail.replaced, true)
      assert.equal(c.reloads(), 0)
    } else {
      assert.equal(c.getToken(), token)
      assert.equal(c.events.length, 0)
      assert.equal(c.reloads(), 1)
    }
  }
})
