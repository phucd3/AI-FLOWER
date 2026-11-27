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
