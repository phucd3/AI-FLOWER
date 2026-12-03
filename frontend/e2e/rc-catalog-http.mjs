import assert from 'node:assert/strict'
import { request } from 'node:https'
import { performance } from 'node:perf_hooks'

const [port, profile, rawShops] = process.argv.slice(2)
const shops = JSON.parse(rawShops)
assert(Number(port) > 0 && ['candidate', 'baseline'].includes(profile))

function measure(path, expectedCount, hasMore) {
  return new Promise((resolve, reject) => {
    const start = performance.now()
    const stream = request({
      hostname: '127.0.0.1', servername: 'pilot.flower.test', port, path,
      headers: { Host: 'pilot.flower.test', 'Accept-Encoding': 'identity' },
      rejectUnauthorized: false, agent: false,
    }, response => {
      const chunks = []
      response.on('data', data => chunks.push(data))
      response.on('error', reject)
      response.on('end', () => {
        const ms = performance.now() - start
        try {
          assert.equal(response.statusCode, 200)
          const payload = Buffer.concat(chunks)
          const rows = JSON.parse(payload)
          assert.equal(rows.length, expectedCount)
          if (profile === 'candidate') assert.equal(response.headers['x-catalog-has-more'], String(hasMore))
          assert(rows.every((row, i) => !i || rows[i - 1].id > row.id))
          resolve({ bytes: payload.length, ms })
        } catch (error) { reject(error) }
      })
    })
    stream.setTimeout(45000, () => stream.destroy(new Error('Disposable catalog read timed out')))
    stream.on('error', reject)
    stream.end()
  })
}

for (const [size, shop] of Object.entries(shops)) {
  for (const [label, query, count] of [['one', 'do quyen', 1], ['many', 'trang tri', Number(size) - 1], ['blank', '', Number(size)]]) {
    const params = new URLSearchParams({ shop_id: String(shop), q: query })
    const path = '/api/v1/products?' + params
    const expected = profile === 'candidate' ? Math.min(24, count) : count
    const resultsFor = () => measure(path, expected, count > 24)
    await resultsFor() // Warm the route outside the samples.
    for (const [parallel, count] of [[1, 20], [3, 24]]) {
      const samples = []
      for (let i = 0; i < count; i += parallel) {
        samples.push(...await Promise.all(Array.from({ length: parallel }, resultsFor)))
      }
      const ordered = samples.map(entry => entry.ms).sort((a,b) => a - b)
      const percentile = p => Math.round(ordered[Math.ceil(ordered.length * p) - 1] * 10) / 10
      console.log('RC CATALOG HTTP', JSON.stringify({ profile, size: Number(size), label, parallel,
        samples: count, status: 200, rows: expected, p50_ms: percentile(.50), p95_ms: percentile(.95),
        bytes: samples[0].bytes }))
    }
  }
}
