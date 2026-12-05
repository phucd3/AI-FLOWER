import assert from 'node:assert/strict'

// Use a signed-in Seller fixture with an inactive product and positive available stock.
export async function verifyHiddenProduct(page, origin, name) {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto(origin + '/seller?tab=products')
  const card = page.locator('.sellerProductCard').filter({ hasText: name })
  await card.getByText('Đang ẩn', { exact: true }).waitFor()
  assert(await card.getByText(/^Còn /).isVisible(), 'Available stock must remain separately visible')
  assert(await card.getByRole('button', { name: 'Chỉnh hiển thị' }).isVisible())
  await page.setViewportSize({ width: 1440, height: 900 })
  const row = page.getByRole('row').filter({ hasText: name })
  assert(await row.getByText('Đang ẩn', { exact: true }).isVisible())
  assert(await row.getByRole('button', { name: 'Chỉnh hiển thị' }).isVisible())
}

export async function verifySellerTabs(page, origin) {
  await page.goto(origin + '/seller?tab=products')
  const tablist = page.getByRole('tablist', { name: 'Quản lý shop' })
  const tabs = tablist.getByRole('tab')
  const selected = tablist.getByRole('tab', { selected: true })
  await selected.waitFor()
  assert.equal(await tabs.evaluateAll(buttons => buttons.filter(button => button.tabIndex === 0).length), 1,
    'Workspace tabs must have one tab stop')
  await selected.focus()
  const activeIndex = await tabs.evaluateAll(buttons => buttons.indexOf(document.activeElement))
  assert(activeIndex >= 0)
  const next = tabs.nth((activeIndex + 1) % await tabs.count())
  const nextId = await next.getAttribute('id')
  await page.keyboard.press('ArrowRight')
  assert(await next.evaluate(button => document.activeElement === button))
  await page.waitForFunction(id => document.activeElement?.id === id &&
    document.activeElement.getAttribute('aria-selected') === 'true' &&
    document.getElementById('seller-workspace-panel')?.getAttribute('aria-labelledby') === id, nextId)
  assert(await page.getByRole('tabpanel').isVisible(), 'The selected tab must expose its panel')
  await page.keyboard.press('End')
  assert(await tabs.last().evaluate(button => document.activeElement === button))
  await page.keyboard.press('Home')
  assert(await tabs.first().evaluate(button => document.activeElement === button))
}
