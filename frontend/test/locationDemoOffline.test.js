import test from 'node:test'
import assert from 'node:assert/strict'

import {
  geocodeAddress,
  loadVietnamLocations,
  resolveSuggestion,
  searchAddressSuggestions,
} from '../src/data/locations.js'

test('demo location helpers use local data and never call fetch', async () => {
  const originalFetch = globalThis.fetch
  globalThis.fetch = async () => {
    throw new Error('external fetch must not be called in local demo mode')
  }

  try {
    const locations = await loadVietnamLocations({ localOnly: true })
    assert.ok(locations['Hồ Chí Minh'])
    const suggestions = await searchAddressSuggestions(
      { address: '1 Demo Street', district: 'Quận 1', city: 'Hồ Chí Minh' },
      { localOnly: true },
    )
    assert.equal(suggestions.length, 1)
    assert.equal(suggestions[0].source, 'demo')
    assert.deepEqual([suggestions[0].lat, suggestions[0].lon], [10.8231, 106.6297])

    const coords = await geocodeAddress(
      { address: '1 Demo Street', city: 'Hồ Chí Minh' },
      { localOnly: true },
    )
    assert.equal(coords.source, 'SIMULATED')
    assert.equal(coords.precision, 'city')
    assert.deepEqual([coords.lat, coords.lon], [10.8231, 106.6297])

    const resolved = await resolveSuggestion(
      { address: '1 Demo Street', city: 'Hồ Chí Minh' },
      { localOnly: true },
    )
    assert.equal(resolved.coords.source, 'SIMULATED')
  } finally {
    globalThis.fetch = originalFetch
  }
})
