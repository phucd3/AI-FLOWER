import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { resolve } from 'node:path'
import React from 'react'
import { renderToString } from 'react-dom/server'
import { createServer } from 'vite'

const store = new Map()
globalThis.localStorage = {
  getItem: key => (store.has(key) ? store.get(key) : null),
  setItem: (key, value) => store.set(key, String(value)),
  removeItem: key => store.delete(key),
}

const smokeRequire = createRequire(resolve(process.cwd(), 'package.json'))
const { MemoryRouter } = smokeRequire('react-router-dom')
const commonJsReactModules = new Set(['react', 'react/jsx-runtime', 'react/jsx-dev-runtime', 'react-router-dom'])
const reactInterop = {
  name: 'smoke-react-commonjs-interop',
  enforce: 'pre',
  resolveId(source) {
    return commonJsReactModules.has(source) ? `\0smoke-react:${source}` : null
  },
  load(id) {
    if (!id.startsWith('\0smoke-react:')) return null
    const source = id.slice('\0smoke-react:'.length)
    const names = Object.keys(smokeRequire(source)).filter(name =>
      name !== 'default' && /^[A-Za-z_$][\w$]*$/.test(name),
    )
    return [
      "import { createRequire } from 'node:module'",
      `const require = createRequire(${JSON.stringify(resolve(process.cwd(), 'package.json'))})`,
      `const value = require(${JSON.stringify(source)})`,
      'export default value',
      ...names.map(name => `export const ${name} = value[${JSON.stringify(name)}]`),
    ].join('\n')
  },
}

const server = await createServer({
  server: { middlewareMode: true },
  appType: 'custom',
  logLevel: 'error',
  plugins: [reactInterop],
})
const load = path => server.ssrLoadModule(path)

const { default: Layout } = await load('/src/components/Layout.jsx')
const { NotificationPanel } = await load('/src/components/NotificationBell.jsx')
const { StoreProvider } = await load('/src/context/StoreContext.jsx')

const wrap = (path, element) => renderToString(
  React.createElement(MemoryRouter, { initialEntries: [path] }, React.createElement(StoreProvider, null, element)),
)

let failures = 0
const check = (name, ok, extra = '') => {
  if (ok) {
    console.log(`PASS ${name}`)
    return
  }
  failures += 1
  console.log(`FAIL ${name} ${extra}`)
}

/* 1. Layout shell: bell trigger, mobile nav toggle, drawer, footer, toast host. */
const layoutHtml = wrap('/', React.createElement(Layout, null, React.createElement('div', null, 'Nội dung trang')))
check('Layout renders children', layoutHtml.includes('Nội dung trang'))
check('Bell trigger has aria-haspopup', layoutHtml.includes('class="notificationTrigger"') && layoutHtml.includes('aria-haspopup="menu"'))
check('Bell trigger starts collapsed', layoutHtml.includes('aria-expanded="false"'))
check('Mobile menu toggle rendered', layoutHtml.includes('menuToggle'))
check('Mobile drawer rendered', layoutHtml.includes('mobileDrawer'))
check('New footer rendered', layoutHtml.includes('siteFooter'))
check('Toast host mounted', layoutHtml.includes('toastHost'))
check('Route view wrapper present', layoutHtml.includes('routeView'))

/* 2. Bell panel: item rows, unread summary, empty and error states. */
const baseData = {
  items: [],
  unseenItems: [],
  unseenCount: 0,
  unreadMessages: 0,
  loading: false,
  error: '',
  markSeen: () => {},
  refresh: () => {},
  updatedAt: new Date().toISOString(),
}
const customer = { id: 1, role: 'CUSTOMER', full_name: 'Khách Demo' }
const emptyPanel = wrap('/login', React.createElement(NotificationPanel, {
  user: customer,
  data: baseData,
  justSeen: [],
  onClose: () => {},
  onClearNew: () => {},
}))
check('Panel empty state', emptyPanel.includes('Chưa có thông báo mới'))

const items = [
  { id: 'order-7-DELIVERING', kind: 'order', status: 'DELIVERING', title: 'Đơn #7 · Đang giao', detail: 'Nguyễn A · 450.000đ', at: new Date().toISOString(), to: '/orders/7' },
  { id: 'message-3-x', kind: 'message', status: 'MESSAGE', title: '2 tin nhắn mới từ Bloom', detail: 'Còn hoa tulip không?', at: new Date(Date.now() - 3600000).toISOString(), to: '/messages' },
]
const filledPanel = wrap('/login', React.createElement(NotificationPanel, {
  user: customer,
  data: { ...baseData, items, unseenItems: items, unseenCount: 2, unreadMessages: 2 },
  justSeen: ['order-7-DELIVERING'],
  onClose: () => {},
  onClearNew: () => {},
}))
check('Panel renders order item', filledPanel.includes('Đơn #7 · Đang giao'))
check('Panel renders message item', filledPanel.includes('2 tin nhắn mới từ Bloom'))
check('Panel marks new rows', filledPanel.includes('notificationItem isNew'))
check('Panel shows relative time', filledPanel.includes('1 giờ trước'))
check('Panel unread summary link', filledPanel.includes('notificationSummary'))
check('Panel read-all button', filledPanel.includes('Đọc tất cả'))
check('Panel footer link', filledPanel.includes('notificationFoot'))

const errorPanel = wrap('/login', React.createElement(NotificationPanel, {
  user: customer,
  data: { ...baseData, error: 'Không kết nối được máy chủ' },
  onClose: () => {},
  onClearNew: () => {},
}))
check('Panel error state', errorPanel.includes('Không kết nối được máy chủ') && errorPanel.includes('Thử lại'))

/* --- part two --- */
const { buildItems, timeAgo } = await load('/src/hooks/useNotifications.js')
const toastBus = await load('/src/utils/toast.js')

/* 3. Role-aware notification building. */
const customerItems = buildItems('CUSTOMER', {
  orders: [
    { id: 5, status: 'DELIVERING', recipient_name: 'Mẹ', total_amount: 450000, requested_delivery_date: '2026-02-01', requested_time_slot: '09:00 - 10:00', created_at: new Date().toISOString() },
    { id: 4, status: 'DELIVERED', recipient_name: 'Anh', total_amount: 100000, created_at: new Date().toISOString() },
  ],
  sellerOrders: [],
  shops: [],
  conversations: [{ id: 1, shop_name: 'Bloom', unread_count: 2, last_message: 'Dạ còn ạ', last_message_at: new Date().toISOString() }],
})
check('Customer order notification built', customerItems.some(item => item.kind === 'order' && item.to === '/orders/5'))
check('Closed order filtered out', !customerItems.some(item => item.id.includes('order-4')))
check('Unread conversation becomes item', customerItems.some(item => item.kind === 'message' && item.to === '/messages'))
check('Read conversation ignored', buildItems('CUSTOMER', { orders: [], sellerOrders: [], shops: [], conversations: [{ id: 9, unread_count: 0, shop_name: 'X' }] }).length === 0)

const sellerItems = buildItems('SELLER', {
  orders: [],
  sellerOrders: [{ id: 2, order_id: 88, status: 'CONFIRMED', customer_name: 'Trần B', requested_delivery_date: '2026-02-03', requested_time_slot: '14:00 - 15:00' }],
  shops: [],
  conversations: [],
})
check('Seller uses shop orders', sellerItems.length === 1 && sellerItems[0].to === '/seller')
check('Legacy bug: seller no longer empty', sellerItems.length > 0)

const adminItems = buildItems('ADMIN', {
  orders: [],
  sellerOrders: [],
  conversations: [],
  shops: [{ id: 1, name: 'Bloom', city: 'Hà Nội', status: 'PENDING' }, { id: 2, name: 'OK Shop', city: 'Huế', status: 'ACTIVE' }],
})
check('Admin sees pending shop only', adminItems.length === 1 && adminItems[0].title.includes('cần kiểm tra'))

const sorted = buildItems('CUSTOMER', {
  orders: [
    { id: 1, status: 'CONFIRMED', total_amount: 1, created_at: '2026-01-01T00:00:00Z' },
    { id: 2, status: 'DELIVERING', total_amount: 1, created_at: '2026-03-01T00:00:00Z' },
  ],
  sellerOrders: [],
  shops: [],
  conversations: [],
})
check('Items sorted newest first', sorted[0].id.startsWith('order-2'))
check('timeAgo recent', ['vừa xong', 'và'].includes(timeAgo(new Date().toISOString())))
check('timeAgo handles missing value', timeAgo(null) === '')

/* 4. Toast bus: live delivery + queueing before the host mounts. */
const received = []
const unsubscribe = toastBus.subscribeToasts(item => received.push(item))
toastBus.toast.success('Đã lưu', 'Thông tin shop')
check('Toast delivered to subscriber', received.length === 1 && received[0].tone === 'success')
unsubscribe()
toastBus.toast.error('Lỗi rồi')
check('Toast queued when nobody listens', toastBus.drainQueuedToasts().length === 1)

/* 5. Regression: every main page still renders inside the new Layout. */
const pages = [
  ['/', 'Home'],
  ['/search', 'Search'],
  ['/cart', 'Cart'],
  ['/checkout', 'Checkout'],
  ['/profile', 'Profile'],
  ['/sellers', 'Sellers'],
  ['/messages', 'Messages'],
  ['/ai', 'AIPage'],
  ['/seller', 'SellerDashboard'],
  ['/driver', 'DriverDashboard'],
  ['/admin', 'AdminDashboard'],
  ['/login', 'Login'],
  ['/register', 'Register'],
  ['/forgot-password', 'ForgotPassword'],
]
for (const [path, file] of pages) {
  try {
    const { default: Page } = await load(`/src/pages/${file}.jsx`)
    const html = wrap(path, React.createElement(Layout, null, React.createElement(Page)))
    check(`Page ${file} renders inside Layout`, html.includes('routeView') && html.length > 500)
  } catch (error) {
    check(`Page ${file} renders inside Layout`, false, `-> ${error.message}`)
  }
}

/* 6. CSS structure guard: a missing or stray brace used to swallow whole blocks,
   which is exactly how the v1.18 styles disappeared (a media query never closed). */
const css = readFileSync(new URL('./src/styles.css', import.meta.url), 'utf8')

const cssDepth = limit => {
  let depth = 0
  let comment = false
  let quote = ''
  let negative = false
  for (let i = 0; i < limit; i += 1) {
    const c = css[i]
    const n = css[i + 1]
    if (comment) {
      if (c === '*' && n === '/') { comment = false; i += 1 }
      continue
    }
    if (quote) {
      if (c === '\\') { i += 1; continue }
      if (c === quote) quote = ''
      continue
    }
    if (c === '/' && n === '*') { comment = true; i += 1; continue }
    if (c === '"' || c === "'") { quote = c; continue }
    if (c === '{') depth += 1
    else if (c === '}') {
      depth -= 1
      if (depth < 0) negative = true
    }
  }
  return { depth, negative }
}

const cssEnd = cssDepth(css.length)
check('CSS braces balanced at end of file', cssEnd.depth === 0, `-> depth ${cssEnd.depth}`)
check('CSS has no stray closing brace', !cssEnd.negative)

const keyBlocks = [':root', '.authPage', '.authCard', '.routeView', '.notificationDropdown', '.menuToggle', '.mobileDrawer', '.toastHost', '.siteFooter', '.drawerLink', '.siteFooterCol']
const brokenBlocks = keyBlocks.filter(selector => {
  const index = css.indexOf(selector)
  return index === -1 || cssDepth(index).depth !== 0
})
check('Key CSS blocks exist and sit at top level', brokenBlocks.length === 0, brokenBlocks.length ? `-> nested/missing: ${brokenBlocks.join(', ')}` : '')

/* 7. AI eligibility card: schema-shaped chat/search fixtures only; no API or cart calls. */
const { default: AIProductCard } = await load('/src/components/AIProductCard.jsx')
const { enrichProducts } = await load('/src/services/aiService.js')
const baseAIProduct = {
  id: 8101,
  name: 'Bó hoa hồng mẫu',
  shop_name: 'Shop Hoa Demo',
  base_price: 350000,
  min_price: 350000,
  max_price: 350000,
  stock_quantity: 3,
  variants: [{ id: 91, name: 'Bó 10 bông', price: 350000, stock_quantity: 3, availability_type: 'IN_STOCK', selected: true }],
}
const renderAIProductCard = product => renderToString(React.createElement(
  MemoryRouter,
  { initialEntries: ['/ai'] },
  React.createElement(AIProductCard, { p: product, onAdd: () => {} }),
))
const chatSchemaFixture = enrichProducts([{
  ...baseAIProduct,
  eligible_to_order: true,
  eligibility_status: 'IN_STOCK',
  eligibility_message: 'Đã kiểm tra variant và số lượng theo tồn kho.',
  requested_quantity: 2,
  requested_unit: 'bouquets',
  requested_unit_was_explicit: true,
  selected_variant_id: 91,
  selected_variant_name: 'Bó 10 bông',
  selected_variant_order_quantity: 2,
}])[0]
const chatCard = renderAIProductCard(chatSchemaFixture)
check('AI chat schema: confirmed card displays eligible status and cart action', chatCard.includes('Đủ điều kiện theo xác nhận của API') && chatCard.includes('Thêm vào giỏ'))
check('AI chat schema: selected variant and requested order quantity are visible', chatCard.includes('Bó 10 bông') && chatCard.includes('2 variant cần đặt'))

const searchSchemaFixture = enrichProducts([{
  ...baseAIProduct,
  eligible_to_order: false,
  eligibility_status: 'INSUFFICIENT_STOCK',
  eligibility_reason: 'INSUFFICIENT_STOCK',
  eligibility_message: 'Tồn kho của biến thể không đủ số lượng yêu cầu.',
  requested_quantity: 4,
  requested_unit: 'bouquets',
  selected_variant_id: 91,
  selected_variant_name: 'Bó 10 bông',
  selected_variant_order_quantity: 4,
}])[0]
const insufficientCard = renderAIProductCard(searchSchemaFixture)
check('AI search schema: insufficient stock is explicit and has no add action', insufficientCard.includes('Không đủ tồn kho') && !insufficientCard.includes('Thêm vào giỏ'))

const noVariantCard = renderAIProductCard(enrichProducts([{
  ...baseAIProduct,
  eligible_to_order: false,
  eligibility_status: 'NO_MATCHING_VARIANT',
  eligibility_reason: 'NO_MATCHING_VARIANT',
  requested_quantity: 50,
  requested_unit: 'stems',
  selected_variant_id: null,
  selected_variant_name: null,
  selected_variant_order_quantity: null,
  variants: [{ ...baseAIProduct.variants[0], selected: false }],
}])[0])
check('AI cards: no matching variant guides the customer and blocks cart action', noVariantCard.includes('Không có variant phù hợp') && noVariantCard.includes('Hãy chọn quy cách khác') && !noVariantCard.includes('Thêm vào giỏ'))

const preorderCard = renderAIProductCard(enrichProducts([{
  ...chatSchemaFixture,
  eligibility_status: 'PRE_ORDER',
  variants: [{ ...baseAIProduct.variants[0], availability_type: 'PRE_ORDER', selected: true }],
}])[0])
check('AI cards: confirmed preorder has a distinct label', preorderCard.includes('Đặt trước · API đã kiểm tra lịch'))

const unverifiedCard = renderAIProductCard(enrichProducts([{
  ...baseAIProduct,
  eligible_to_order: null,
  eligibility_status: 'NOT_VERIFIED',
  eligibility_reason: 'QUANTITY_NOT_SPECIFIED',
  eligibility_message: 'Hãy nêu số lượng và đơn vị để xác nhận khả năng đặt hàng.',
  requested_quantity: null,
  requested_unit: null,
  selected_variant_id: null,
}])[0])
check('AI cards: null eligibility remains unverified and blocks cart action', unverifiedCard.includes('Chưa xác minh khả năng đặt hàng') && !unverifiedCard.includes('Thêm vào giỏ'))

const missingFieldsCard = renderAIProductCard(enrichProducts([baseAIProduct])[0])
check('AI cards: response missing new eligibility fields remains neutral', missingFieldsCard.includes('Chưa xác minh khả năng đặt hàng') && !missingFieldsCard.includes('Thêm vào giỏ'))

await server.close()
console.log(failures === 0 ? 'SMOKE OK' : `SMOKE FAILURES: ${failures}`)
process.exit(failures === 0 ? 0 : 1)
