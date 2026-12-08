import assert from 'node:assert/strict'
import test from 'node:test'
import { parseApiTimestamp, vietnamDateTime } from '../src/utils/vietnamTime.js'

test('UTC-naive and explicit provider timestamps denote the same financial instant', () => {
  for (const value of ['2026-12-06T18:04:53', '2026-12-06 18:04:53', '2026-12-06T18:04:53Z', '2026-12-07T01:04:53+07:00']) {
    assert.equal(parseApiTimestamp(value).toISOString(), '2026-12-06T18:04:53.000Z')
    assert.equal(vietnamDateTime(value), '01:04:53 7/12/2026')
  }
})

test('Vietnam business day and year boundaries remain explicit', () => {
  assert.equal(vietnamDateTime('2026-12-06T16:59:59Z'), '23:59:59 6/12/2026')
  assert.equal(vietnamDateTime('2026-12-06T17:00:00Z'), '00:00:00 7/12/2026')
  assert.equal(vietnamDateTime('2026-12-31T17:00:00Z'), '00:00:00 1/1/2027')
})

test('Caller options cannot override the financial business timezone', () => {
  assert.equal(vietnamDateTime('2026-12-06T18:04:53Z', { timeZone:'UTC' }), '01:04:53 7/12/2026')
})

test('Missing or invalid timestamps have a neutral display without inventing a time', () => {
  for (const value of [null, undefined, '', 'not-a-date', '2026-12-07', new Date(NaN)]) {
    assert.equal(parseApiTimestamp(value), null)
    assert.equal(vietnamDateTime(value), '—')
  }
})
