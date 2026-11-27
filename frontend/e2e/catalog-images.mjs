import assert from 'node:assert/strict'

const bouquets = new Map([
  ['Bó hồng Academic', '/academic/catalog/rose.webp'],
  ['Bó tulip Academic', '/academic/catalog/tulip.webp'],
])

async function verifyImage(page, image, path) {
  await image.scrollIntoViewIfNeeded()
  await image.evaluate(element => element.decode())
  assert.equal(await image.getAttribute('src'), path)
  assert.ok(await image.evaluate(element => element.naturalWidth >= 600 && element.naturalHeight >= 600))
  const asset = await page.evaluate(async url => {
    const response = await fetch(url)
    return { status: response.status, type: response.headers.get('content-type') }
  }, path)
  assert.deepEqual(asset, { status: 200, type: 'image/webp' })
}

export async function verifyCatalogImages(browser, origin, ignoreHTTPSErrors = false) {
  for (const viewport of [{ width: 1440, height: 900 }, { width: 390, height: 844 }]) {
    const context = await browser.newContext({ viewport, isMobile: viewport.width < 600,
      hasTouch: viewport.width < 600, ignoreHTTPSErrors })
    try {
      const page = await context.newPage()
      await page.goto(origin + '/search')
      const products = await page.evaluate(async () => (await fetch('/api/v1/products')).json())
      for (const [name, path] of bouquets) {
        const product = products.find(entry => entry.name === name)
        assert.ok(product, `Missing seeded product ${name}`)
        await verifyImage(page, page.getByRole('img', { name, exact: true }), path)
      }
      for (const [name, path] of bouquets) {
        const product = products.find(entry => entry.name === name)
        await page.goto(`${origin}/product/${product.id}`)
        await page.getByRole('heading', { name, exact: true }).waitFor()
        await verifyImage(page, page.getByRole('img', { name: `${name} - ảnh 1`, exact: true }), path)
      }
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1),
        `Product detail overflows at ${viewport.width}px`)
      console.log(`PASS catalog and detail images at ${viewport.width}px`)
    } finally {
      await context.close()
    }
  }
}
