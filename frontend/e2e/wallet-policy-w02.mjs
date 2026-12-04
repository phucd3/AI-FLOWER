import assert from 'node:assert/strict'
import { test } from 'node:test'
import { chromium } from 'playwright'
import { preview } from 'vite'

test('Commercial wallet uses policy limits on desktop and mobile', async () => {
  const previewServer = await preview({ preview: { host: '127.0.0.1', port: 0 } })
  const origin = 'http://127.0.0.1:' + previewServer.httpServer.address().port
  let browser
  try {
    browser = await chromium.launch({ args: ['--disable-background-networking'] })
    for (const width of [1440, 360]) {
      const context = await browser.newContext({ viewport: { width, height: 900 }, serviceWorkers: 'block' })
      const submitted = []
      let pending = false
      try {
        await context.route('**/*', async route => {
          const url = new URL(route.request().url())
          if (url.origin !== origin) return route.abort()
          if (!url.pathname.startsWith('/api/v1/')) return route.continue()
          const path = url.pathname.slice('/api/v1/'.length)
          if (path === 'wallet/fundings' && route.request().method() === 'POST') {
            submitted.push(route.request().postDataJSON().amount)
            pending = true
            return route.fulfill({ status: 202, json: { id: 'w02-test', status: 'UNKNOWN' } })
          }
          const response = {
            'auth/me': { id: 1, role: 'CUSTOMER', full_name: 'Wallet TEST', email: 'mock@example.invalid' },
            'storefront-mode': { demo_read_only: false },
            'wallet/me': { balance: '400000', is_active: true },
            'wallet/transactions': [],
            'wallet/fundings': {
              available: !pending, minimum_vnd: 12_000, maximum_vnd: 1_700_000,
              pending_vnd: pending ? 1_500_000 : 0,
              fundings: pending ? [{ id: 'w02-test', status: 'UNKNOWN', amount_vnd: 1_500_000 }] : [],
            },
            cart: { items: [] },
          }
          return route.fulfill({ json: response[path] ?? [], headers: { 'X-AI-Flower-Session': 'w02-fixture' } })
        })
        const page = await context.newPage()
        page.setDefaultTimeout(7000)
        await page.goto(origin + '/wallet')
        await page.getByRole('button', { name: 'Nạp tiền', exact: true }).click()
        const amount = page.locator('#wallet-topup-amount')
        const submit = page.getByRole('button', { name: 'Tạo mã VietQR' })
        assert.equal(await amount.getAttribute('min'), '12000')
        assert.equal(await amount.getAttribute('max'), '1700000')
        await amount.fill('11000')
        assert.equal(await submit.isDisabled(), true)
        await amount.fill('1700001')
        assert.equal(await submit.isDisabled(), true)
        await amount.fill('1500000')
        await submit.click()
        await page.getByText(/Tiền nạp đang chờ xác nhận/).waitFor()
        assert.deepEqual(submitted, [1_500_000])
        assert.equal(await page.getByRole('button', { name: 'Nạp tiền', exact: true }).count(), 0)
      } finally {
        await context.close()
      }
    }
  } finally {
    await browser?.close()
    await new Promise((resolve, reject) => previewServer.httpServer.close(error => error ? reject(error) : resolve()))
  }
})
