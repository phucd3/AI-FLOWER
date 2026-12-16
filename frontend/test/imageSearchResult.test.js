import test from 'node:test'
import assert from 'node:assert/strict'
import { normalizeImageSearchResult, clearPreviousImageCards } from '../src/utils/imageSearchResult.js'

for (const status of ['OUT_OF_DOMAIN', 'LOW_QUALITY_IMAGE', 'NO_MATCH', 'AMBIGUOUS']) {
  test(`image rejection ${status} removes contradictory cards and follow-up suggestions`, () => {
    const result = normalizeImageSearchResult({ reply: 'stale recommendation', image_status: status,
      products: [{ id: 99 }], shops: [{ id: 7 }], suggestions: ['So sánh các mẫu này'], comparison: { product_ids: [99] } })
    assert.equal(result.intent, status)
    assert.deepEqual([result.products, result.shops, result.suggestions, result.comparison], [[], [], [], null])
    assert.notEqual(result.reply, 'stale recommendation')
  })
}
test('unknown or legacy palette response cannot imply confirmed image products', () => {
  for (const status of [undefined, 'VISUAL_SEARCH', {}, 'unknown']) {
    const result = normalizeImageSearchResult({ reply: 'color', vision_status: status, products: [{ id: 1 }] })
    assert.equal(result.image_status, 'AMBIGUOUS'); assert.deepEqual(result.products, [])
  }
})
test('accepted match retains qualifying cards without adding fillers', () => {
  for (const status of ['EXACT_MATCH', 'HIGH_CONFIDENCE_SIMILAR']) {
    assert.deepEqual(normalizeImageSearchResult({ reply: 'match', vision_status: status, products: [{ id: 3 }] }).products, [{ id: 3 }])
    assert.equal(normalizeImageSearchResult({ reply: 'empty', vision_status: status, products: [] }).image_status, 'NO_MATCH')
  }
})
test('a new image clears only earlier image cards and preserves text search history', () => {
  const history = [{ role: 'ai', text: 'old image', retrievalMode: 'local_image_similarity', products: [{ id: 1 }] },
    { role: 'ai', text: 'text search', retrievalMode: 'deterministic_fallback', products: [{ id: 2 }] }]
  const next = clearPreviousImageCards(history)
  assert.deepEqual(next[0].products, []); assert.deepEqual(next[1], history[1]); assert.equal(history[0].products.length, 1)
})
