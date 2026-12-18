import assert from 'node:assert/strict'
import test from 'node:test'
import { reviewRating } from '../src/services/reviewRating.js'

test('new products and previously cached default scores have no review rating', () => {
  assert.equal(reviewRating({ rating: null, review_count: 0 }), null)
  assert.equal(reviewRating({ rating: '4.8', review_count: 0 }), null)
  assert.equal(reviewRating({ rating: '5.0' }), null)
})

test('reviewed products retain the score and tolerate unavailable aggregates', () => {
  assert.equal(reviewRating({ rating: '4.2', review_count: 3 }), 4.2)
  assert.equal(reviewRating({ rating: 3, reviews: 1 }), 3)
  assert.equal(reviewRating({ rating: null, reviews: 2 }), null)
})

test('verified reviews use the same half-up rating as the catalog and summary', () => {
  const product = { rating: '4.1', review_count: 20 }
  const reviews = [
    ...Array.from({ length: 19 }, () => ({ rating: 4 })),
    { rating: 5 },
  ]
  assert.equal(reviewRating(product, reviews).toFixed(1), '4.1')
  assert.equal(reviewRating({ rating: '4.0', review_count: 19 }, reviews).toFixed(1), '4.1')
  assert.equal(reviewRating(product, [{ rating: 2 }]), 2)
  assert.equal(reviewRating(product, []), null)
  assert.equal(reviewRating(product, null), 4.1)
})

test('rounds the exact average once at the top of the rating scale', () => {
  const reviews = [...Array.from({ length: 19 }, () => ({ rating: 5 })), { rating: 4 }]
  const product = { rating: '5.0', review_count: reviews.length }
  assert.equal(reviewRating(product, reviews).toFixed(1), '5.0')
  assert.equal(reviewRating(product, []), null)
})
