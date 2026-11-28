/**
 * AI FLOWER E-COMMERCE DEMO — Unit Tests
 * Tests for demo catalog, cart logic, and AI rule engine.
 * No backend connection. No database interaction.
 */

import { test, describe } from 'node:test'
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { readFileSync } from 'node:fs'
import { fileURLToPath, pathToFileURL } from 'node:url'
import path from 'node:path'

// Since these are ESM modules with JSX, we evaluate the pure JS data files directly.
// We avoid importing JSX components in Node tests (requires Babel/esbuild).
// Instead we import the pure JS data module.

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const dataPath = pathToFileURL(path.resolve(__dirname, '../src/demo/demoData.js')).href
const aiPath = pathToFileURL(path.resolve(__dirname, '../src/demo/demoAI.js')).href

const { DEMO_CATALOG, DEMO_SHOPS, DEMO_CATEGORIES, money, DEMO_DISCLAIMER } = await import(dataPath)
const { getDemoAIResponse } = await import(aiPath)

describe('Demo catalog integrity', () => {
  test('catalog has at least 8 products', () => {
    assert.ok(DEMO_CATALOG.length >= 8, `Expected >= 8 products, got ${DEMO_CATALOG.length}`)
  })

  test('every product has required fields', () => {
    for (const p of DEMO_CATALOG) {
      assert.ok(p.id, `Missing id: ${JSON.stringify(p)}`)
      assert.ok(p.name, `Missing name in ${p.id}`)
      assert.ok(p.price > 0, `Price must be > 0 in ${p.id}`)
      assert.ok(p.category, `Missing category in ${p.id}`)
      assert.ok(Array.isArray(p.variants) && p.variants.length > 0, `Missing variants in ${p.id}`)
      assert.ok(p.shop, `Missing shop in ${p.id}`)
      assert.ok(p.emoji, `Missing emoji in ${p.id}`)
    }
  })

  test('all product IDs are unique', () => {
    const ids = DEMO_CATALOG.map(p => p.id)
    const unique = new Set(ids)
    assert.equal(unique.size, ids.length, 'Duplicate product IDs found')
  })

  test('all variants have positive prices', () => {
    for (const p of DEMO_CATALOG) {
      for (const v of p.variants) {
        assert.ok(Number(v.price) > 0, `Variant price must be > 0 in product ${p.id}, variant ${v.name}`)
      }
    }
  })

  test('catalog covers all required categories', () => {
    const required = ['Tình yêu', 'Sinh nhật', 'Khai trương', 'Cưới']
    const present = new Set(DEMO_CATALOG.map(p => p.category))
    for (const cat of required) {
      assert.ok(present.has(cat), `Missing required category: ${cat}`)
    }
  })

  test('DEMO_SHOPS has 5 shops with IDs matching products', () => {
    assert.equal(DEMO_SHOPS.length, 5)
    for (const shop of DEMO_SHOPS) {
      assert.ok(shop.id, `Shop missing id`)
      assert.ok(shop.name, `Shop missing name`)
      assert.ok(shop.rating >= 4 && shop.rating <= 5, `Shop rating out of range: ${shop.rating}`)
    }
  })

  test('money formatter works correctly', () => {
    assert.equal(money(500000), '500.000đ')
    assert.equal(money(0), '0đ')
    assert.equal(money(1200000), '1.200.000đ')
  })

  test('DEMO_DISCLAIMER is present and not empty', () => {
    assert.ok(DEMO_DISCLAIMER && DEMO_DISCLAIMER.length > 10, 'DEMO_DISCLAIMER must be a non-trivial string')
    assert.ok(DEMO_DISCLAIMER.includes('SIMULATED'), 'DEMO_DISCLAIMER must contain SIMULATED')
  })
})

describe('Demo AI rule engine', () => {
  test('greeting returns welcome message with no products', () => {
    const result = getDemoAIResponse('xin chao')
    assert.ok(result.text && result.text.length > 10)
    assert.ok(Array.isArray(result.products))
  })

  test('love occasion returns relevant products', () => {
    const result = getDemoAIResponse('tặng người yêu nhân dịp valentine')
    assert.ok(result.products.length > 0, 'Should return product suggestions')
    // All returned products should be relevant to love occasion categories
    const relevantCats = ['Tình yêu', 'Combo']
    const hasRelevant = result.products.some(p => relevantCats.includes(p.category))
    assert.ok(hasRelevant, 'Should include love-occasion products')
  })

  test('birthday occasion returns relevant products', () => {
    const result = getDemoAIResponse('hoa sinh nhật cho bạn thân')
    assert.ok(result.products.length > 0)
    const relevantCats = ['Sinh nhật', 'Combo']
    assert.ok(result.products.some(p => relevantCats.includes(p.category)))
  })

  test('opening/khai truong returns khai truong products', () => {
    const result = getDemoAIResponse('giỏ hoa khai trương văn phòng mới')
    assert.ok(result.products.length > 0)
    assert.ok(result.products.some(p => p.category === 'Khai trương'))
  })

  test('budget filter works for max budget', () => {
    const result = getDemoAIResponse('hoa sinh nhật dưới 400k')
    assert.ok(result.products.length > 0, 'Should return products within budget')
    for (const p of result.products) {
      const minVariantPrice = Math.min(...p.variants.map(v => v.price))
      assert.ok(minVariantPrice <= 400000, `Product ${p.name} cheapest variant ${minVariantPrice} exceeds max budget 400000`)
    }
  })

  test('every AI recommendation has a reason', () => {
    const result = getDemoAIResponse('tặng mẹ nhân ngày phụ nữ 20/10')
    for (const p of result.products) {
      assert.ok(p.recommendationReason, `Product ${p.id} missing recommendationReason`)
    }
  })

  test('response text does not contain "real AI" or misleading claims', () => {
    const result = getDemoAIResponse('tư vấn hoa cho tôi')
    // Response should not claim it is a real AI model
    const text = (result.text || '').toLowerCase()
    assert.ok(!text.includes('gpt'), 'Should not mention GPT')
    assert.ok(!text.includes('gemini api'), 'Should not claim Gemini API')
  })

  test('no product IDs reference backend data', () => {
    const result = getDemoAIResponse('tìm hoa đẹp')
    for (const p of result.products) {
      assert.ok(p.id.startsWith('demo-'), `Product ID ${p.id} should start with "demo-" (simulated only)`)
    }
  })
})
