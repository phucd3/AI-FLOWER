import assert from 'node:assert/strict'
import { existsSync } from 'node:fs'
import test from 'node:test'
import { academicCatalogImage } from '../src/utils/academicCatalog.js'

const rose = { shop_name: 'Vườn hoa Academic', variants: [{ sku: 'DEMO-ROSE' }] }

test('seeded rose and tulip resolve to different packaged photos', () => {
  const tulip = { ...rose, variants: [{ sku: 'DEMO-TULIP' }] }
  for (const [product, file] of [[rose, 'rose.webp'], [tulip, 'tulip.webp']]) {
    const url = academicCatalogImage(product)
    assert.equal(url, `/academic/catalog/${file}`)
    assert.ok(existsSync(new URL(`../public${url}`, import.meta.url)))
  }
})

test('seller photos take precedence and other products never receive academic photos', () => {
  assert.equal(academicCatalogImage({ ...rose, image_url: '/media/main.png' }), null)
  assert.equal(academicCatalogImage({ ...rose, image_urls: ['/media/gallery.png'] }), null)
  assert.equal(academicCatalogImage({ ...rose, variants: [{ sku: 'DEMO-ROSE', image_urls: ['/media/variant.png'] }] }), null)
  assert.equal(academicCatalogImage({ ...rose, shop_name: 'Other shop' }), null)
  assert.equal(academicCatalogImage({ ...rose, variants: [{ sku: 'constructor' }] }), null)
})
