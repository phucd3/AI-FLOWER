import assert from 'node:assert/strict'
import { EventEmitter } from 'node:events'
import { test } from 'node:test'
import { observeDemoMode } from '../e2e/demo-diagnostics.mjs'

test('demo diagnostics preserve the failed assertion and exclude sensitive values', async () => {
  const page = new EventEmitter(), CANARY = 'DO_NOT_RECORD_SYNTHETIC_SECRET'
  const original = new Error('original locator timeout')
  page.url = () => 'https://pilot.flower.test/profile?secret=' + CANARY
  page.getByRole = () => ({ filter: () => ({ waitFor: async () => { throw original } }) })
  page.evaluate = async () => ({ path: '/profile', ready: 'complete', demoNodes: [], dialogs: 0, errorBoundaryPresent: true })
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
    page.emit('console', { type: () => 'error', text: () => 'TypeError: ' + CANARY })
    page.emit('console', { type: () => 'error', text: () => 'Failed to fetch dynamically imported module: https://private.invalid/' + CANARY })
    page.emit('requestfailed', { url: () => 'https://pilot.flower.test/assets/Profile-CrsTSvtl.js?token=' + CANARY,
      method: () => 'GET', resourceType: () => 'script', failure: () => ({ errorText: 'net::ERR_CONNECTION_RESET' }) })
    await assert.rejects(observer.expect('dashboard'), error => error === original)
    assert.equal(log.length, 1)
    const proof = JSON.parse(log[0].slice('DEMO_MODE_DIAGNOSTIC '.length))
    assert.deepEqual(proof.modes, [{ status: 503, demo_read_only: null }])
    assert.deepEqual(proof.failures, [{ path: '/api/v1/products', method: 'GET', category: 'net::ERR_NETWORK_CHANGED' }])
    assert.deepEqual(proof.pageErrors, ['PAGE_ERROR'])
    assert.deepEqual(proof.consoleCategories, ['TYPE_ERROR', 'DYNAMIC_IMPORT_ERROR'])
    assert.deepEqual(proof.assetFailures, [{ path: '/assets/Profile-CrsTSvtl.js', category: 'net::ERR_CONNECTION_RESET' }])
    assert.equal(proof.dom.errorBoundaryPresent, true)
    assert.equal(log[0].includes(CANARY), false)
  } finally { console.error = previous; observer.dispose() }
  for (const event of ['response', 'requestfailed', 'pageerror', 'console']) assert.equal(page.listenerCount(event), 0)
})

test('demo diagnostics do not retry or replace a passing browser assertion', async () => {
  const page = new EventEmitter(); let count = 0
  page.reload = page.goto = page.screenshot = () => { throw Error('No recovery or capture on success') }
  page.getByRole = () => ({ filter: () => ({ waitFor: async () => { count++ } }) })
  page.evaluate = () => { throw Error('No diagnostic read on success') }
  const observer = observeDemoMode(page, 'SELLER')
  try { await observer.expect('dashboard'); assert.equal(count, 1) }
  finally { observer.dispose() }
  for (const event of ['response', 'requestfailed', 'pageerror', 'console']) assert.equal(page.listenerCount(event), 0)
})

test('diagnostic console and asset categories are bounded, private-safe and never recover failures', async () => {
  const page = new EventEmitter(), original = new Error('original failure'), CANARY = 'PRIVATE_CANARY'
  let waits = 0, reads = 0
  page.url = () => 'https://pilot.flower.test/profile'
  page.reload = page.goto = () => { throw Error('Diagnostics must never recover') }
  page.getByRole = () => ({ filter: () => ({ waitFor: async () => { waits++; throw original } }) })
  page.evaluate = async () => { reads++; return { path:'/profile', errorBoundaryPresent:true } }
  const observer = observeDemoMode(page,'CUSTOMER'), previous = console.error, log = []
  console.error = value => log.push(value)
  const fail = (url, code = CANARY, type = 'script', method = 'GET') => page.emit('requestfailed', {
    url: () => url, method: () => method, resourceType: () => type, failure: () => ({ errorText:code }) })
  try {
    const categories = [
      ['Unable to preload CSS for '+CANARY,'CSS_PRELOAD_ERROR'], ['ReferenceError '+CANARY,'REFERENCE_ERROR'],
      ['SyntaxError '+CANARY,'SYNTAX_ERROR'], ['Minified React error #31 '+CANARY,'REACT_RENDER_ERROR'],
      ['Failed to load resource '+CANARY,'RESOURCE_LOAD_ERROR'], [CANARY,'OTHER_CONSOLE_ERROR'],
    ]
    for (const [text] of categories) page.emit('console',{type:()=> 'error',text:()=>text})
    page.emit('console',{type:()=> 'warning',text:()=>CANARY})
    fail('https://external.invalid/assets/Profile-CrsTSvtl.js?secret='+CANARY)
    fail('https://pilot.flower.test/uploads/'+CANARY+'.js')
    fail('https://pilot.flower.test/assets/private.js')
    fail('https://pilot.flower.test/assets/Profile-CrsTSvtl.js',CANARY,'fetch')
    fail('https://pilot.flower.test/assets/Profile-CrsTSvtl.js',CANARY,'script','POST')
    fail('https://pilot.flower.test/assets/Profile-C9ysPuAO.css?secret='+CANARY,'net::ERR_NETWORK_CHANGED','stylesheet')
    for(let index=0;index<30;index++) {
      page.emit('console',{type:()=> 'error',text:()=>CANARY})
      fail('https://pilot.flower.test/assets/Profile-CrsTSvtl.js?secret='+CANARY)
    }
    await assert.rejects(observer.expect('dashboard'),error=>error===original)
    const proof=JSON.parse(log[0].slice('DEMO_MODE_DIAGNOSTIC '.length))
    assert.equal(proof.consoleCategories.length,16)
    assert.deepEqual(proof.consoleCategories.slice(0,6),categories.map(row=>row[1]))
    assert.equal(proof.assetFailures.length,16)
    assert.deepEqual(proof.assetFailures[0],{path:'/assets/Profile-C9ysPuAO.css',category:'net::ERR_NETWORK_CHANGED'})
    assert(proof.assetFailures.slice(1).every(row=>row.category==='OTHER_ASSET_TRANSPORT_ERROR'))
    assert.equal(log[0].includes(CANARY),false)
    assert.equal(log[0].includes('external.invalid'),false)
    assert.equal(waits,1);assert.equal(reads,1)
  } finally {console.error=previous;observer.dispose()}
  for(const event of ['response','requestfailed','pageerror','console']) assert.equal(page.listenerCount(event),0)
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
