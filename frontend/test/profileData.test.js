import test from 'node:test'
import assert from 'node:assert/strict'
import { loadProfileData } from '../src/utils/profileData.js'

test('profile data reports order API rejection instead of silently showing an empty state', async () => {
  const result = await loadProfileData({
    orders: async () => { throw new Error('Orders unavailable') },
    reviewableOrders: async () => [],
  })

  assert.deepEqual(result.orders, [])
  assert.deepEqual(result.reviewable, [])
  assert.equal(result.error, 'Orders unavailable')
})

test('profile data reports malformed API payloads as an explicit error', async () => {
  const result = await loadProfileData({
    orders: async () => undefined,
    reviewableOrders: async () => [],
  })

  assert.match(result.error, /không hợp lệ/i)
})

test('profile data returns both account datasets when the API succeeds', async () => {
  const orders = [{ id: 7 }]
  const reviewable = [{ order_id: 7, items: [] }]
  const result = await loadProfileData({
    orders: async () => orders,
    reviewableOrders: async () => reviewable,
  })

  assert.deepEqual(result, { orders, reviewable, error: '' })
})
