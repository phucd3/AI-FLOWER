import assert from 'node:assert/strict'
import { EventEmitter } from 'node:events'
import { test } from 'node:test'
import { observeDemoMode } from '../e2e/demo-diagnostics.mjs'

test('demo diagnostics preserve the failed assertion and exclude sensitive values', async () => {
  const page = new EventEmitter(), CANARY = 'DO_NOT_RECORD_SYNTHETIC_SECRET'
  const original = new Error('original locator timeout')
  page.getByRole = () => ({ filter: () => ({ waitFor: async () => { throw original } }) })
  page.evaluate = async () => ({ path: '/profile', ready: 'complete', demoNodes: [], dialogs: 0 })
  const observer = observeDemoMode(page, 'CUSTOMER')
  const log = [], previous = console.error
  console.error = value => log.push(value)
  try {
    page.emit('response', { url: () => 'https://pilot.flower.test/api/v1/storefront-mode',
      status: () => 503, json: async () => ({ detail: CANARY, token: CANARY }) })
    page.emit('response', { url: () => 'https://pilot.flower.test/api/v1/auth/login',
      json: () => { throw Error('Must not read authentication body') } })
    page.emit('requestfailed', { url: () => 'https://pilot.flower.test/api/v1/products?secret=' + CANARY,
      method: () => 'GET', failure: () => ({ errorText: 'net::ERR_NETWORK_CHANGED' }) })
    page.emit('pageerror', new Error(CANARY))
    await assert.rejects(observer.expect('dashboard'), error => error === original)
    assert.equal(log.length, 1)
    const proof = JSON.parse(log[0].slice('DEMO_MODE_DIAGNOSTIC '.length))
    assert.deepEqual(proof.modes, [{ status: 503, demo_read_only: null }])
    assert.deepEqual(proof.failures, [{ path: '/api/v1/products', method: 'GET', category: 'net::ERR_NETWORK_CHANGED' }])
    assert.deepEqual(proof.pageErrors, ['PAGE_ERROR'])
    assert.equal(log[0].includes(CANARY), false)
  } finally { console.error = previous; observer.dispose() }
  for (const event of ['response', 'requestfailed', 'pageerror']) assert.equal(page.listenerCount(event), 0)
})

test('demo diagnostics do not retry or replace a passing browser assertion', async () => {
  const page = new EventEmitter(); let count = 0
  page.getByRole = () => ({ filter: () => ({ waitFor: async () => { count++ } }) })
  page.evaluate = () => { throw Error('No diagnostic read on success') }
  const observer = observeDemoMode(page, 'SELLER')
  try { await observer.expect('dashboard'); assert.equal(count, 1) }
  finally { observer.dispose() }
})

test('an unfinished public response does not hold the original failure indefinitely', async () => {
  const page = new EventEmitter(), original = new Error('fixture timeout')
  page.getByRole = () => ({ filter: () => ({ waitFor: async () => { throw original } }) })
  page.evaluate = async () => ({ path: '/profile', demoNodes: [] })
  const observer = observeDemoMode(page, 'CUSTOMER'), previous = console.error, log = []
  console.error = value => log.push(value)
  try {
    page.emit('response', { url: () => 'https://pilot.flower.test/api/v1/storefront-mode',
      status: () => 200, json: () => new Promise(() => {}) })
    await assert.rejects(observer.expect('dashboard'), error => error === original)
    assert.deepEqual(JSON.parse(log[0].slice('DEMO_MODE_DIAGNOSTIC '.length)).modes,
      [{ status: 200, demo_read_only: null }])
  } finally { console.error = previous; observer.dispose() }
})

test('a stalled renderer cannot hold the original banner failure indefinitely', async () => {
  const page = new EventEmitter(), original = new Error('fixture timeout')
  page.getByRole = () => ({ filter: () => ({ waitFor: async () => { throw original } }) })
  page.evaluate = () => new Promise(() => {})
  const observer = observeDemoMode(page, 'DRIVER'), previous = console.error, log = []
  console.error = value => log.push(value)
  try {
    await assert.rejects(observer.expect('dashboard'), error => error === original)
    assert.deepEqual(JSON.parse(log[0].slice('DEMO_MODE_DIAGNOSTIC '.length)).dom,
      { category: 'DOCUMENT_PROBE_TIMEOUT' })
  } finally { console.error = previous; observer.dispose() }
})
