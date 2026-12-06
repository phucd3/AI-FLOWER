import assert from 'node:assert/strict'
import test, { after } from 'node:test'
import { createServer } from 'vite'

const server = await createServer({ server: { middlewareMode: true }, appType: 'custom' })
after(() => server.close())
const { buildItems, countOrderNotifications, STATUS_LABEL } = await server.ssrLoadModule('/src/hooks/useNotifications.js')

test('delivery notifications translate expiry and return states for Customer and Seller', () => {
  for (const [status, label] of Object.entries({ EXPIRED: 'Chưa tìm được tài xế', RETURN_PENDING: 'Chờ hoàn hàng', RETURNED: 'Đã hoàn hàng' })) {
    assert.equal(STATUS_LABEL[status], label)
    for (const role of ['CUSTOMER', 'SELLER']) {
      const order = { id: 8, order_id: 8, status }
      const payload = { orders: [order], sellerOrders: [order], conversations: [], shops: [] }
      assert.equal(buildItems(role, payload)[0].title.endsWith(label), true)
    }
  }
})

test('order badge excludes unread messages, shop alerts and delivery incidents', () => {
  assert.equal(countOrderNotifications([]), 0)
  assert.equal(countOrderNotifications([{kind:'message'}, {kind:'shop'}, {kind:'incident'}]), 0)
  assert.equal(countOrderNotifications([{kind:'order'}, {kind:'seller-order'}, {kind:'message'}]), 2)
})
