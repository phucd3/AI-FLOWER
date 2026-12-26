import { API_BASE, evidenceURL } from './media'

export const ACADEMIC_DEMO = import.meta.env?.VITE_ACADEMIC_DEMO === 'true'
export const COMMERCIAL_LIVE = !ACADEMIC_DEMO && import.meta.env?.VITE_COMMERCIAL_LIVE === 'true'
export const FINANCE_W04_TEST = COMMERCIAL_LIVE && import.meta.env?.VITE_FINANCE_W04_TEST === 'true'
export const COOKIE_SESSION = ACADEMIC_DEMO || (COMMERCIAL_LIVE && !FINANCE_W04_TEST)
let academicSession = null
let sessionMarker = ''
const SESSION_HEADER = 'X-AI-Flower-Session'
const adminReadCooldowns = new Map()
export const SESSION_STORAGE_KEY = 'flowerai_browser_session'
export const SESSION_REPLACED_MESSAGE = 'Tài khoản của bạn vừa được đăng nhập trên thiết bị khác. Vui lòng đăng nhập lại.'

export function browserSessionMarker() {
  try { return localStorage.getItem(SESSION_STORAGE_KEY) }
  catch { return null }
}

function rememberSession(marker) {
  if (!marker) return
  sessionMarker = marker
  try { localStorage.setItem(SESSION_STORAGE_KEY, marker) }
  catch { /* Browser storage is optional for a single tab. */ }
}

export function forgetBrowserSession() {
  try { localStorage.removeItem(SESSION_STORAGE_KEY) }
  catch { /* The server has already revoked the cookie. */ }
}

function handleCommercialAuthError(status, detail, marker, token) {
  if (!COMMERCIAL_LIVE || status !== 401 || browserSessionMarker() !== marker || getToken() !== token) return false
  if (detail === 'SESSION_CHANGED') {
    window.location.reload()
    return true
  }
  if (detail === 'SESSION_REPLACED') {
    clearToken()
    window.dispatchEvent(new CustomEvent('flowerai-session-expired', { detail: { replaced: true } }))
    return true
  }
  return false
}

export function authHeaders(headers = {}) {
  const token = COOKIE_SESSION ? null : getToken()
  if (COMMERCIAL_LIVE && COOKIE_SESSION && sessionMarker) return { ...headers, [SESSION_HEADER]: sessionMarker }
  return token ? { ...headers, Authorization: `Bearer ${token}` } : headers
}

function readRetryAfter(response) {
  const value = response.headers.get('Retry-After')
  if (!value) return null
  const seconds = /^\d+$/.test(value) ? Number(value) : (Date.parse(value) - Date.now()) / 1000
  return Number.isFinite(seconds) && seconds > 0 ? Math.ceil(seconds) : null
}

function adminReadScope(path) {
  if (!path.startsWith('/admin/')) return null
  return COMMERCIAL_LIVE && /^\/admin\/(finance\/|wallet\/fundings)/.test(path) ? 'finance' : 'restricted'
}

function adminRateLimitError(seconds) {
  const message = seconds
    ? `Yêu cầu quản trị đang được giới hạn. Vui lòng chờ ${seconds} giây rồi làm mới.`
    : 'Yêu cầu quản trị đang được giới hạn. Vui lòng thử lại sau.'
  return Object.assign(new Error(message), { status: 429, retryAfterSeconds: seconds })
}

function checkAdminCooldown(scope, token, marker) {
  const record = adminReadCooldowns.get(scope)
  if (!record) return
  if (record.token !== token || record.marker !== marker || record.until <= Date.now()) {
    adminReadCooldowns.delete(scope)
    return
  }
  throw adminRateLimitError(Math.ceil((record.until - Date.now()) / 1000))
}

function rememberAdminCooldown(scope, token, marker, seconds) {
  if (!token || !seconds || getToken() !== token || browserSessionMarker() !== marker) return
  const until = Date.now() + seconds * 1000
  const previous = adminReadCooldowns.get(scope)
  if (previous?.token === token && previous.marker === marker && previous.until > until) return
  adminReadCooldowns.set(scope, { token, marker, until })
}

async function downloadAuthorizedFile(url, path, errorMessage, signal) {
  const token = getToken()
  const marker = browserSessionMarker()
  const scope = adminReadScope(path)
  signal?.throwIfAborted()
  if (scope) checkAdminCooldown(scope, token, marker)
  const response = await fetch(url, { headers: authHeaders(), redirect: 'error', cache: 'no-store', signal })
  signal?.throwIfAborted()
  if (scope && response.status === 429) {
    const wait = readRetryAfter(response)
    rememberAdminCooldown(scope, token, marker, wait)
    throw adminRateLimitError(wait)
  }
  if (response.status === 401 && token && getToken() === token && browserSessionMarker() === marker) {
    const body = await response.json().catch(() => null)
    signal?.throwIfAborted()
    if (getToken() === token && browserSessionMarker() === marker && !handleCommercialAuthError(401, body?.detail, marker, token)) {
      clearToken()
      window.dispatchEvent(new Event('flowerai-session-expired'))
    }
  }
  if (!response.ok) throw new Error(errorMessage)
  const blob = await response.blob()
  signal?.throwIfAborted()
  if (getToken() !== token || browserSessionMarker() !== marker) throw new DOMException('Phiên đăng nhập đã thay đổi.', 'AbortError')
  return blob
}

export async function fetchAuthorizedDeliveryPhoto(url, signal) {
  const href = evidenceURL(url)
  const path = new URL(href).pathname.replace(/^\/api\/v1(?=\/)/, '')
  return downloadAuthorizedFile(href, path, 'Không thể tải ảnh bằng chứng được bảo vệ.', signal)
}

async function request(path, { catalogMetadata = false, ...options } = {}, retryRead = true) {
  const anonymous = options.credentials === 'omit'
  const token = anonymous ? null : getToken()
  const marker = COMMERCIAL_LIVE && !anonymous ? browserSessionMarker() : null
  const read = !options.method || options.method === 'GET'
  const scope = read ? adminReadScope(path) : null
  const cooldownMarker = scope ? browserSessionMarker() : null
  options.signal?.throwIfAborted()
  if (scope) checkAdminCooldown(scope, token, cooldownMarker)
  const probe = COMMERCIAL_LIVE && COOKIE_SESSION && path === '/auth/me' && !options.method
  const defaultHeaders = options.body instanceof FormData ? {...options.headers} : {'Content-Type':'application/json', ...options.headers}
  const headers = anonymous ? defaultHeaders : authHeaders(defaultHeaders)
  if (probe || path === '/auth/login') delete headers[SESSION_HEADER]
  const res = await fetch(`${API_BASE}${path}`, {...options, headers, ...((token || COOKIE_SESSION) ? { cache: 'no-store' } : {})})
  let data
  try { data = await res.json() } catch {
    if (res.ok && res.status !== 204 && /finance|withdrawals|fundings|cod-failed-advance/.test(path)) throw new Error('Chưa đọc được phản hồi máy chủ. Hãy kiểm tra lại kết quả.')
    data = {}
  }
  options.signal?.throwIfAborted()
  if (!res.ok) {
    const errorData = data && typeof data === 'object' && !Array.isArray(data) ? data : {}
    const responseDetail = errorData.detail
    // Social linking uses 401 for an incorrect confirmation password. An absent
    // or expired storefront session on these endpoints is returned as 403.
    const passwordConfirmation = /^\/auth\/social\/(google|facebook)\/(start|unlink)$/.test(path)
    const handled = !anonymous && handleCommercialAuthError(res.status, responseDetail, marker, token)
    if (!handled && (!COMMERCIAL_LIVE || browserSessionMarker() === marker) && res.status === 401 && !passwordConfirmation && !path.startsWith('/auth/login') && path !== '/auth/logout' && token && getToken() === token) {
      clearToken()
      window.dispatchEvent(new Event('flowerai-session-expired'))
    }
    const detail = (Array.isArray(responseDetail)
      ? responseDetail.map(issue => typeof issue?.msg === 'string' ? issue.msg : '').filter(Boolean).join(', ')
      : typeof responseDetail === 'string' ? responseDetail
        : typeof responseDetail?.message === 'string' ? responseDetail.message : '')
      || 'Có lỗi xảy ra. Vui lòng thử lại.'
    const error = new Error(detail === 'SESSION_REPLACED' ? SESSION_REPLACED_MESSAGE : detail)
    error.status = res.status
    error.sessionTransitionHandled = handled
    if (path === '/vouchers' && options.method === 'POST' && Array.isArray(responseDetail)) {
      error.validationIssues = responseDetail.filter(item => item && typeof item.type === 'string' && Array.isArray(item.loc))
        .map(item => ({ type: item.type, loc: item.loc }))
    }
    if (path === '/ai/image-search' && typeof errorData.vision_reason === 'string') error.visionReason = errorData.vision_reason
    if (typeof responseDetail?.code === 'string') error.code = responseDetail.code
    if (Number.isSafeInteger(responseDetail?.minimum_payable_vnd)) {
      error.minimumPayableVnd = responseDetail.minimum_payable_vnd
    }
    const retryAfter = readRetryAfter(res)
    if (retryAfter) error.retryAfterSeconds = retryAfter
    if (scope && res.status === 429) {
      rememberAdminCooldown(scope, token, cooldownMarker, retryAfter)
      throw adminRateLimitError(retryAfter)
    }
    if (COMMERCIAL_LIVE && retryRead && read &&
        res.status === 429 && error.retryAfterSeconds > 0 && error.retryAfterSeconds <= 60 &&
        /^\/(?:seller\/finance|drivers\/wallet)/.test(path)) {
      await new Promise(resolve => setTimeout(resolve, error.retryAfterSeconds * 1000 + 100))
      if (browserSessionMarker() === marker && getToken() === token && !options.signal?.aborted) {
        return request(path, options, false)
      }
    }
    throw error
  }
  if (path === '/auth/me') {
    if (!Number.isSafeInteger(data?.id) || data.id <= 0 ||
        !['CUSTOMER', 'SELLER', 'DRIVER', 'ADMIN'].includes(data.role)) {
      throw new Error('Chưa xác minh được thông tin phiên đăng nhập.')
    }
    if (probe) {
      if (browserSessionMarker() !== marker || getToken() !== token) {
        throw new DOMException('Phiên đăng nhập đã thay đổi.', 'AbortError')
      }
      rememberSession(res.headers.get(SESSION_HEADER))
    }
  }
  return catalogMetadata ? { items: data, hasMore: res.headers.get("X-Catalog-Has-More") === "true" } : data
}

function requestWithDeadline(path, signal, timeoutMs, options) {
  const controller = new AbortController()
  const cancel = () => controller.abort(signal?.reason)
  if (signal?.aborted) cancel()
  else signal?.addEventListener('abort', cancel, { once: true })
  const timeout = setTimeout(() => controller.abort(), timeoutMs)
  return request(path, { ...options, signal: controller.signal }).finally(() => {
    clearTimeout(timeout)
    signal?.removeEventListener('abort', cancel)
  })
}

async function financeRequest(path, options, context) {
  if (!COMMERCIAL_LIVE) return request(path, options)
  const policy = await request('/admin/finance/approval-policy').catch(error => {
    error.beforeWrite = true
    throw error
  })
  if (!policy.single_admin) return request(path, options)
  const bytes = new TextEncoder().encode(options.body || '')
  const fingerprint = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)), byte => byte.toString(16).padStart(2, '0')).join('')
  const confirmation = await new Promise((resolve, reject) => {
    window.dispatchEvent(new CustomEvent('flowerai-finance-confirmation', { detail: {
      resolve, reject, context, limit: policy.limit_vnd, body: options.body ? JSON.parse(options.body) : null,
      confirm: async password => (await request('/admin/finance/confirmation', {
        method: 'POST', body: JSON.stringify({ password, path, fingerprint, idempotency_key: options.headers?.['Idempotency-Key'] }),
      })).confirmation,
    } }))
  })
  return request(path, { ...options, headers: { ...options.headers, 'X-Finance-Confirmation': confirmation } })
}

async function financePages(path) {
  const rows = []
  let offset = 0
  while (true) {
    const page = await request(offset ? path + (path.includes('?') ? '&' : '?') + 'offset=' + offset : path)
    rows.push(...page)
    if (page.length < 100) return rows
    offset += page.length
  }
}

async function driverFinancePages() {
  const result = { banks: [], withdrawals: [] }
  for (let offset = 0; ; offset += 100) {
    const page = await request('/admin/finance/drivers' + (offset ? '?offset=' + offset : ''))
    result.banks.push(...page.banks)
    result.withdrawals.push(...page.withdrawals)
    if (Math.max(page.banks.length, page.withdrawals.length) < 100) return result
  }
}

/** Upload file without Content-Type header (browser sets multipart boundary) */
async function uploadFile(path, file, fields = {}, fileField = 'file', headers) {
  const form = new FormData()
  form.append(fileField, file)
  Object.entries(fields).forEach(([key, value]) => {
    if (value !== null && value !== undefined) form.append(key, String(value))
  })
  return request(path, { method: 'POST', body: form, headers })
}

export const api = {
  sellerAvailability:(id,day,signal)=>request(`/seller/variants/${id}/availability/${day}`,{signal}),
  externalShippingRegions:(signal)=>request('/seller/external-shipping/regions',{signal}),
  externalCapabilities:signal=>request('/orders/external/capabilities',{signal}),
  externalOptions:(address,ids,signal)=>request(`/orders/external/options?address_id=${address}${ids?.length?'&cart_item_ids='+encodeURIComponent(ids.join(',')):''}`,{signal}),
  externalOrderQuote:body=>request('/orders/external/quote',{method:'POST',body:JSON.stringify(body)}),
  mixedVoucherSupport:signal=>request('/orders/mixed/voucher-support',{signal}),
  mixedVoucherPreview:body=>request('/orders/mixed/voucher-preview',{method:'POST',body:JSON.stringify(body)}),
  issueShippingVoucher: (role, body) => role === 'ADMIN'
    ? financeRequest('/admin/shipping-vouchers', { method: 'POST', body: JSON.stringify(body) },
      { title: 'Phát hành voucher vận chuyển', reference: body.code, amount: body.budget_vnd })
    : request('/seller/shipping-vouchers', { method: 'POST', body: JSON.stringify(body) }),
  shippingVoucherBudget: code => request(`/admin/shipping-vouchers/${encodeURIComponent(code)}/budget`),
  shippingVoucherPreview:(body,signal)=>request('/orders/mixed/shipping-voucher-preview',{method:'POST',body:JSON.stringify(body),signal}),
  holdShippingVoucher:body=>request('/orders/mixed/shipping-voucher-holds',{method:'POST',body:JSON.stringify(body)}),
  readShippingVoucherHold:id=>request(`/orders/mixed/shipping-voucher-holds/${encodeURIComponent(id)}`),
  cancelShippingVoucherHold:id=>request(`/orders/mixed/shipping-voucher-holds/${encodeURIComponent(id)}/cancel`,{method:'POST'}),
  reserveMixedVoucher:body=>request('/orders/mixed/voucher-reservations',{method:'POST',body:JSON.stringify(body)}),
  readMixedVoucher:id=>request(`/orders/mixed/voucher-reservations/${encodeURIComponent(id)}`),
  cancelMixedVoucher:id=>request(`/orders/mixed/voucher-reservations/${encodeURIComponent(id)}/cancel`,{method:'POST'}),
  externalTariffs:(shop,page=1,signal)=>request(`/seller/shops/${shop}/external-tariffs?page=${page}`,{signal}),
  createExternalTariff:(shop,body)=>request(`/seller/shops/${shop}/external-tariffs`,{method:'POST',body:JSON.stringify(body)}),
  retireExternalTariff:(shop,id,body)=>request(`/seller/shops/${shop}/external-tariffs/${id}/retire`,{method:'POST',body:JSON.stringify(body)}),
  previewExternalTariff:(shop,body)=>request(`/seller/shops/${shop}/external-tariff-preview`,{method:'POST',body:JSON.stringify(body)}),
  saveSellerAvailability:(id,day,body)=>request(`/seller/variants/${id}/availability/${day}`,{method:'PUT',body:JSON.stringify(body)}),
  adminAccounts: query => request(`/admin/accounts?${new URLSearchParams(Object.entries(query).filter(([,v])=>v!==''&&v!=null))}`),
  adminAccount: id => request(`/admin/accounts/${id}`),
  adminAccountAction: (id, body) => financeRequest(`/admin/accounts/${id}/actions`, {method:'POST',headers:{'Idempotency-Key':body.idempotency_key},body:JSON.stringify(body)}, {kind:'ACCOUNT',title:({LOCK:'Khóa tài khoản',UNLOCK:'Mở lại tài khoản',DISABLE:'Vô hiệu hóa tài khoản',UPDATE_PROFILE:'Cập nhật họ tên'})[body.action],recipient:`Tài khoản #${id}`}),
  adminNotify: body => financeRequest('/admin/notifications', {method:'POST',headers:{'Idempotency-Key':body.idempotency_key},body:JSON.stringify(body)}, {kind:'NOTIFICATION',title:'Gửi thông báo trong ứng dụng',recipient:body.role?`Nhóm ${body.role}`:`Tài khoản ${body.recipient_ids.map(id=>'#'+id).join(', ')}`}),
  adminOperations: query => request(`/admin/operations/inbox?${new URLSearchParams(query)}`),
  notificationsInbox: (signal, page=1) => requestWithDeadline('/notifications/inbox?page='+page+'&page_size=25', signal, 15000),
  markNotificationRead: id => request(`/notifications/inbox/${id}/read`, {method:'POST'}),
  financeW04Get: (path, signal) => request(path, { signal }),
  financeW04Post: (path, body, key, signal) => request(path, {
    method:'POST', body:JSON.stringify(body), signal, headers:key ? { 'Idempotency-Key':key } : {}
  }),
  storefrontMode: (signal) => request('/storefront-mode', { signal }),
  searchAddresses: (text, signal) => request('/locations/address-search', { method: 'POST', body: JSON.stringify({ text }), signal }),
  resolveAddress: (ref_id, signal) => request('/locations/address-place', { method: 'POST', body: JSON.stringify({ ref_id }), signal }),
  reverseAddress: (latitude, longitude, signal) => request('/locations/address-reverse', {
    method: 'POST', body: JSON.stringify({ latitude, longitude }), signal,
  }),
  locationOwnerConfirmation: (body, signal) => request('/locations/owner-confirmation', {
    method: 'POST', body: JSON.stringify(body), signal,
  }),
  commercialMIS: (start, end) => request(`/admin/mis/overview?${new URLSearchParams({ start, end })}`),
  commercialMISCSV: async (start, end) => {
    const query = new URLSearchParams({ start, end, format: 'csv' })
    const response = await fetch(`${API_BASE}/admin/mis/overview?${query}`, { headers: authHeaders(), cache: 'no-store' })
    if (!response.ok) throw new Error('Không thể tải dữ liệu MIS.')
    return response.blob()
  },
  adminFinanceMIS: params => request(`/admin/mis/finance?${new URLSearchParams(Object.entries(params).filter(([, value]) => value !== '' && value != null))}`),
  adminCRMCustomers: params => request(`/admin/crm/customers?${new URLSearchParams(Object.entries(params).filter(([, value]) => value !== '' && value != null))}`),
  adminCRMTickets: (offset = 0) => request('/admin/crm/tickets?' + new URLSearchParams({ offset, limit: 25 })),
  adminCRMTicketAction: (id, body, key) => request(`/admin/crm/tickets/${id}/actions`, { method:'POST', body:JSON.stringify(body), headers: { 'Idempotency-Key': key } }),
  adminCRMPolicies: () => request('/admin/crm/policies'),
  adminCRMCampaigns: () => request('/admin/crm/campaigns'),
  adminCRMCampaignDraft: body => request('/admin/crm/campaigns/drafts', { method:'POST', body:JSON.stringify(body) }),
  adminCRMCampaignAction: (id, action, method = 'GET') => request('/admin/crm/campaigns/' + id + '/' + action, { method }),
  communityFollowState: (id, signal) => request(`/marketplace/shops/${id}/follow`, { signal }),
  communityFollow: id => request(`/marketplace/shops/${id}/follow`, { method: 'PUT' }),
  communityUnfollow: id => request(`/marketplace/shops/${id}/follow`, { method: 'DELETE' }),
  communityFollowing: (offset = 0, signal) => request(`/marketplace/following?offset=${offset}`, { signal }),
  communityVouchers: (saved = false, offset = 0, signal) => request(`/marketplace/vouchers?saved=${saved}&offset=${offset}`, { signal }),
  communitySaveVoucher: id => request(`/marketplace/vouchers/${id}/save`, { method: 'PUT' }),
  communityPublishVoucher: (id, followersOnly) => request(`/marketplace/vouchers/${id}/publication`, { method: 'POST', body: JSON.stringify({ followers_only: followersOnly }) }),
  listVouchers: signal => request('/vouchers', { signal }),
  createVoucher: body => request('/vouchers', { method: 'POST', body: JSON.stringify(body) }),
  setAcademicVoucherActivation: (id, is_active) => request(`/seller/vouchers/${id}/activation`, {
    method: 'PATCH', body: JSON.stringify({ is_active }),
  }),
  adminCRMCampaignVouchers: () => request('/vouchers'),
  voucherFundingVersions: id => request(`/admin/vouchers/${id}/funding-drafts`),
  draftVoucherFunding: (id, body) => request(`/admin/vouchers/${id}/funding-drafts`, {method:'POST', body:JSON.stringify(body)}),
  approveVoucherFunding: (id, version, context) => financeRequest(`/admin/vouchers/${id}/funding-drafts/${version}/approve`, {method:'POST'}, context),
  createAdminCRMPolicyDraft: body => request('/admin/crm/policies/drafts', { method:'POST', body:JSON.stringify(body) }),
  previewAdminCRMPolicy: id => request(`/admin/crm/policies/${id}/preview`),
  confirmAdminCRMPolicy: id => request(`/admin/crm/policies/${id}/confirm`, { method:'POST' }),
  confirmLoyaltyPolicy: id => financeRequest(`/admin/crm/policies/${id}/confirm-loyalty`, { method:'POST' }, { title: 'Phê duyệt chính sách điểm trên TEST', recipient: `Chính sách #${id}` }),
  adminCRMCustomer: id => request(`/admin/crm/customers/${id}`),
  adminCRMCustomersCSV: params => {
    const query = new URLSearchParams({ ...Object.fromEntries(Object.entries(params).filter(([, value]) => value !== '' && value != null)), format: 'csv' })
    return downloadAuthorizedFile(`${API_BASE}/admin/crm/customers?${query}`, '/admin/crm/customers', 'Không tải được CSV CRM.')
  },
  adminFinanceMISCSV: async params => {
    const query = new URLSearchParams({ ...Object.fromEntries(Object.entries(params).filter(([, value]) => value !== '' && value != null)), format: 'csv' })
    return downloadAuthorizedFile(`${API_BASE}/admin/mis/finance?${query}`, '/admin/mis/finance', 'Không thể tải CSV MIS tài chính.')
  },
  socialProviders: () => request('/auth/social/providers'),
  registrationOptions: () => request('/auth/social/registration'),
  onboardingStatus: () => request('/auth/onboarding'),
  listOnboarding: after => request(`/admin/onboarding?after=${after}`),
  onboardingDetail: id => request(`/admin/onboarding/${id}`),
  reviewOnboarding: (id, body) => request(`/admin/onboarding/${id}/decision`, {method:'POST', body:JSON.stringify(body)}),
  adminCatalogCategories: () => request('/admin/catalog/categories'),
  createCatalogCategory: body => request('/admin/catalog/categories', { method: 'POST', body: JSON.stringify(body) }),
  updateCatalogCategory: (id, body) => request(`/admin/catalog/categories/${id}`, { method: 'PUT', body: JSON.stringify(body) }),
  adminRoutingLocation: (kind, id) => request(`/admin/routing-locations/${kind}/${id}`),
  adminPendingRoutingLocations: (limit = 50) => request(`/admin/routing-locations/pending?limit=${limit}`),
  verifyAdminRoutingLocation: (kind, id, body) => request(`/admin/routing-locations/${kind}/${id}`, { method: 'PUT', body: JSON.stringify(body) }),
  socialLinks: () => request('/auth/social/links'),
  startSocial: (provider, body) => request(`/auth/social/${provider}/start`, { method: 'POST', body: JSON.stringify(body) }),
  unlinkSocial: async (provider, password) => {
    const result = await request(`/auth/social/${provider}/unlink`, { method: 'POST', body: JSON.stringify({ password }) })
    if (COMMERCIAL_LIVE) await api.me()
    return result
  },
  login: (email,password) => request('/auth/login', {method:'POST',body:JSON.stringify({username:email,password})}),
  logout: () => request('/auth/logout', { method: 'POST' }),
  me: signal => requestWithDeadline('/auth/me', signal, 10000),
  updateProfile: body => request('/auth/me',{method:'PUT',body:JSON.stringify(body)}),
  async changePassword(body) {
    const previous = getToken()
    const result = await request('/auth/change-password', {method: 'POST', body: JSON.stringify(body)})
    if ((COOKIE_SESSION || result.access_token) && previous === getToken()) {
      setToken(result.access_token)
      if (COMMERCIAL_LIVE) await api.me()
    }
    return result
  },
  register: body => request('/auth/register',{method:'POST',body:JSON.stringify(body)}),
  verifyEmail: (email, code, password) => request('/auth/verify-email',{method:'POST',body:JSON.stringify({email, code, password})}),
  demoOtp: email => request('/auth/demo/otp',{method:'POST',body:JSON.stringify({email})}),
  resendVerification: (email, password) => request('/auth/resend-verification',{method:'POST',body:JSON.stringify({email, password})}),
  forgotPassword: email => request('/auth/forgot-password',{method:'POST',body:JSON.stringify({email})}),
  resetPassword: body => request('/auth/reset-password',{method:'POST',body:JSON.stringify(body)}),
  products: (q, city) => { const params = new URLSearchParams(); if (q) params.set('q', q); if (city) params.set('city', city); const qs = params.toString(); return request(`/products${qs ? `?${qs}` : ''}`) },
  sellerShop: () => request('/seller/shop'),
  updateSellerShop: body => request('/seller/shop',{method:'PUT',body:JSON.stringify(body)}),
  sellerDeliverySlots: () => request('/seller/shop/delivery-slots'),
  sellerDeliveryClosures: shop => request(`/seller/shops/${shop}/delivery-closures`),
  setSellerDeliveryClosure: (shop, day, closed) => request(`/seller/shops/${shop}/delivery-closures/${day}`, {method:'PUT', body:JSON.stringify({closed})}),
  sellerFinance: () => request('/seller/finance'),
  sellerFinanceMIS: params => request(`/seller/finance/mis?${new URLSearchParams(Object.entries(params).filter(([, value]) => value !== '' && value != null))}`),
  sellerCRMCustomers: params => request(`/seller/crm/customers?${new URLSearchParams(Object.entries(params).filter(([, value]) => value !== '' && value != null))}`),
  sellerCRMCustomer: id => request(`/seller/crm/customers/${id}`),
  sellerCRMCustomersCSV: async params => { const query = new URLSearchParams({ ...Object.fromEntries(Object.entries(params).filter(([, value]) => value !== '' && value != null)), format:'csv' }); const response = await fetch(`${API_BASE}/seller/crm/customers?${query}`, { headers:authHeaders(), cache:'no-store' }); if (!response.ok) throw new Error('Không tải được CSV CRM.'); return response.blob() },
  customerCRMProfile: () => request('/customer/crm/profile'),
  updateCustomerCRMProfile: body => request('/customer/crm/profile', { method:'PUT', body:JSON.stringify(body) }),
  customerCRMConsents: () => request('/customer/crm/consents'),
  setCustomerCRMConsent: (body, idempotencyKey) => request('/customer/crm/consents', { method:'POST', headers:{'Idempotency-Key':idempotencyKey}, body:JSON.stringify(body) }),
  customerCRMLoyalty: () => request('/customer/crm/loyalty'),
  customerCRMTickets: (offset = 0) => request('/customer/crm/tickets?' + new URLSearchParams({ offset, limit: 25 })),
  createCustomerCRMTicket: (body, key) => request('/customer/crm/tickets', { method:'POST', body:JSON.stringify(body), headers: { 'Idempotency-Key': key } }),
  sellerFinanceMISCSV: async params => {
    const query = new URLSearchParams({ ...Object.fromEntries(Object.entries(params).filter(([, value]) => value !== '' && value != null)), format: 'csv' })
    const response = await fetch(`${API_BASE}/seller/finance/mis?${query}`, { headers: authHeaders(), cache: 'no-store' })
    if (!response.ok) throw new Error('Không thể tải CSV MIS doanh thu.')
    return response.blob()
  },
  variantShippingProfile: id => request('/seller/variants/' + id + '/shipping-profile'),
  saveVariantShippingProfile: (id, profile) => request('/seller/variants/' + id + '/shipping-profile', {method:'PUT', body:JSON.stringify(profile)}),
  sellerFinanceHistory: () => request('/seller/finance/history'),
  sellerBanks: () => request('/seller/finance/bank-accounts'),
  sellerAddBank: body => request('/seller/finance/bank-accounts', {method:'POST', body:JSON.stringify(body)}),
  sellerWithdrawals: () => request('/seller/finance/withdrawals'),
  sellerWithdraw: (body, key) => request('/seller/finance/withdrawals', {method:'POST', body:JSON.stringify(body), headers:{'Idempotency-Key':key}}),
  adminFinanceBanks: () => financePages('/admin/finance/bank-accounts'),
  adminVerifyFinanceBank: (id, body, context) => financeRequest(`/admin/finance/bank-accounts/${id}/verify`, {method:'POST', body:JSON.stringify(body)}, context),
  adminSettlementCandidates: () => financePages('/admin/finance/settlements'),
  adminSettlementHistory: () => financePages('/admin/finance/settlements/history'),
  adminSettleParcel: (id, body, context) => financeRequest(`/admin/finance/settlements/${id}`, {method:'POST', body:JSON.stringify(body)}, context),
  adminSellerWithdrawals: () => financePages('/admin/finance/withdrawals'),
  adminReviewSellerWithdrawal: (id, body, context) => financeRequest(`/admin/finance/withdrawals/${id}/review`, {method:'POST', body:JSON.stringify(body)}, context),
  adminSellerPayoutBeneficiary: id => financeRequest(`/admin/finance/withdrawals/${encodeURIComponent(id)}/beneficiary`, { method: 'POST' }),
  adminSellerBankBeneficiary: id => financeRequest(`/admin/finance/bank-accounts/${encodeURIComponent(id)}/beneficiary`, { method: 'POST' }),
  adminSellerFinance: id => request(`/admin/finance/sellers/${id}`),
  adminReconciliationCases: filters => {
    const query = new URLSearchParams(Object.fromEntries(Object.entries(filters || {}).filter(([, value]) => value)))
    return financePages('/admin/finance/reconciliation' + (query.size ? `?${query}` : ''))
  },
  adminReconciliationCaseDetail: id => request(`/admin/finance/reconciliation/${id}`),
  adminRefundPreview: (id,lines,signal) => request(`/admin/finance/parcels/${id}/refund-preview`,{method:'POST',body:JSON.stringify({lines}),signal}),
  adminRefundLines: id => request(`/admin/finance/parcels/${id}/refund-lines`),
  adminReconciliationObligations: () => financePages('/admin/finance/obligations'),
  adminSubmitReconciliation: (parcelId, body, key) => request(`/admin/finance/parcels/${parcelId}/reconciliation`, {method:'POST', body:JSON.stringify(body), headers:{'Idempotency-Key':key}}),
  adminDecideReconciliation: (id, body, context) => financeRequest(`/admin/finance/reconciliation/${id}/decision`, {method:'POST', body:JSON.stringify(body)}, context),
  adminSellerLedgerIntegrity: id => request(`/admin/finance/sellers/${id}/ledger-integrity`),
  updateSellerDeliverySlots: slots => request('/seller/shop/delivery-slots',{method:'PUT',body:JSON.stringify({slots})}),
  sellerCategories: signal => request('/seller/categories', { signal }),
  sellerProducts: () => request('/seller/products'),
  setDirectStock: (id, body) => request('/seller/variants/' + id + '/direct-stock', {method:'PUT', body:JSON.stringify(body)}),
  uploadProductImage: file => uploadFile('/seller/product-image', file),
  uploadProductVideo: file => uploadFile('/seller/product-video', file),
  sellerVariantBatches: variantId => request(`/seller/variants/${variantId}/batches`),
  createSellerBatch: (variantId, body) => request(`/seller/variants/${variantId}/batches`, {method:'POST', body:JSON.stringify(body)}),
  wasteSellerBatch: batchId => request(`/seller/batches/${batchId}/waste`, {method:'POST'}),
  createSellerProduct: body => request('/seller/products',{method:'POST',body:JSON.stringify(body)}),
  updateSellerProduct: (id, body) => request(`/seller/products/${id}`,{method:'PUT',body:JSON.stringify(body)}),
  deleteSellerProduct: id => request(`/seller/products/${id}`,{method:'DELETE'}),
  shops: (city, q) => { const params = new URLSearchParams(); if (city) params.set('city', city); if (q) params.set('q', q); const qs = params.toString(); return request(`/shops${qs ? `?${qs}` : ''}`) },
  shop: (id, page) => request(`/shops/${id}${page ? `?page=${page}` : ''}`),
  aiChat: (body, signal) => request('/ai/chat',{method:'POST',body:JSON.stringify(body),signal}),
  aiSearch: (body, signal) => request('/ai/search',{method:'POST',body:JSON.stringify(body),signal}),
  searchCatalogSemantically: (body, signal) => requestWithDeadline('/ai/search', signal, 20000, {
    method: 'POST', body: JSON.stringify(body),
  }),
  catalogImageSearch: (payload, signal, requiresCustomer = false) => request('/catalog/image-search', {
    method: 'POST', body: JSON.stringify(payload), credentials: requiresCustomer ? 'same-origin' : 'omit', signal,
  }),
  aiCapabilities: signal => request('/ai/capabilities', { signal }),
  aiImageSearch: (file, conversation = [], signal, local) => {
    const form = new FormData()
    if (local) {
      const vector = local.local_embedding
      if (!Array.isArray(vector) || vector.length !== 768 || !vector.every(value => typeof value === 'number' && Number.isFinite(value))
        || Math.abs(Math.hypot(...vector) - 1) > .001 || !local.local_model || typeof local.local_model !== 'object') {
        throw new Error('Đặc trưng ảnh trên thiết bị không hợp lệ.')
      }
      // Local search never attaches a File, filename, image bytes or object URL.
      form.append('local_embedding', JSON.stringify(vector))
      form.append('local_model', JSON.stringify(local.local_model))
      if (local.local_image_sha256 != null) {
        if (!/^[0-9a-f]{64}$/.test(local.local_image_sha256)) throw new Error('Dấu vân tay ảnh không hợp lệ.')
        form.append('local_image_sha256', local.local_image_sha256)
      }
    } else {
      if (COMMERCIAL_LIVE) throw new Error('Tìm ảnh thương mại cần xử lý trên thiết bị trước khi gửi.')
      form.append('file', file)
    }
    form.append('conversation', JSON.stringify(conversation))
    return request('/ai/image-search', { method: 'POST', body: form, signal })
  },
  catalogPage: (query, signal) => requestWithDeadline(`/products?${query}`, signal, 15000, { catalogMetadata: true }),
  catalogSuggestions: (query, signal) => request(`/catalog/suggestions?${new URLSearchParams({ q: query, limit: '8' })}`, { signal }),
  product: id => request(`/products/${id}`),
  reviews: productId => request(`/products/${productId}/reviews`),
  createReview: (productId, body) => request(`/products/${productId}/reviews`, {method:'POST', body:JSON.stringify(body)}),
  myReviews: (offset, limit) => request(`/reviews/me?offset=${offset}&limit=${limit}`),
  myReviewNotices: () => request('/reviews/notifications'),
  createReviewWithImages: (productId, body) => request(`/products/${productId}/reviews/with-images`, { method: 'POST', body }),
  editReviewWithImages: (id, body) => request(`/reviews/${id}/with-images`, { method: 'PATCH', body }),
  adminReviews: (offset, limit) => request(`/admin/reviews?offset=${offset}&limit=${limit}`),
  editReview: (id, body) => request(`/reviews/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),
  moderateReview: (id, body) => request(`/admin/reviews/${id}/moderate`, { method: 'POST', body: JSON.stringify(body) }),
  reviewSummary: productId => request(`/products/${productId}/reviews/summary`),
  sellerAiProductCopy: body => request('/seller/ai/product-copy',{method:'POST',body:JSON.stringify(body)}),
  availability: (id,date) => request(`/products/${id}/availability?delivery_date=${date}`),
  deliverySlots: (date, cartItemIds, deliveryType = 'STANDARD', suggestNext = false, signal) => request(`/delivery-slots?delivery_date=${date}&delivery_type=${encodeURIComponent(deliveryType)}${suggestNext ? '&suggest_next=true' : ''}${cartItemIds && cartItemIds.length ? `&cart_item_ids=${cartItemIds.join(',')}` : ''}`, { signal }),
  deliveryEstimate: (params, signal) => request(`/delivery-estimate?${new URLSearchParams(params)}`, { signal }),
  deliveryQuote: (params, signal) => request(`/delivery-quote?${new URLSearchParams(params).toString()}`, { signal }),
  driverMe: signal => request('/drivers/me', { signal }),
  driverJobs: (history, signal) => request(`/drivers/jobs${history ? '?history=true' : ''}`, { signal }),
  driverJob: id => request(`/drivers/jobs/${id}`),
  driverAccept: id => request(`/drivers/jobs/${id}/accept`,{method:'POST'}),
  driverReject: id => request(`/drivers/jobs/${id}/reject`,{method:'POST'}),
  driverArrivedShop: id => request(`/drivers/jobs/${id}/arrived-shop`,{method:'POST'}),
  driverPickedUp: id => request(`/drivers/jobs/${id}/picked-up`,{method:'POST'}),
  driverArrivedCustomer: id => request(`/drivers/jobs/${id}/arrived-customer`,{method:'POST'}),
  driverComplete: (id, coordinates) => request(`/drivers/jobs/${id}/complete`,{method:'POST',body:JSON.stringify(coordinates || {})}),
  customerDeliveryOTP: id => request(`/orders/${id}/delivery-otp`),
  driverUploadPhoto: (id, file, fields, key) => uploadFile(`/drivers/jobs/${id}/photos`, file, fields || {}, 'file',
    key ? { 'Idempotency-Key': key } : undefined),
  driverCODAdvance: (id, file, amount) => uploadFile(`/drivers/jobs/${id}/cod-advance`, file, {amount}, 'evidence_file'),
  driverCODCollection: (id, file, amount) => uploadFile(`/drivers/jobs/${id}/cod-collection`, file, {amount}, 'evidence_file'),
  driverConfirmAdvanceReturn: (id, file, amount) => uploadFile(`/drivers/jobs/${id}/cod-advance-return-confirm`, file, {amount}, 'evidence_file'),
  driverReportFailedAttempt: (id, body) => request(`/drivers/jobs/${id}/failed-attempt`, {method:'POST',body:JSON.stringify(body)}),
  driverCompleteReturn: id => request(`/drivers/jobs/${id}/complete-return`, {method:'POST'}),
  driverPayosReviewReturn: id => request(`/drivers/jobs/${id}/review-return`, {method:'POST'}),
  driverDeletePhoto: (jobId, photoId) => request(`/drivers/jobs/${jobId}/photos/${photoId}`,{method:'DELETE'}),
  driverGetPhotos: (id) => request(`/drivers/jobs/${id}/photos`),
  driverStatus: body => request('/drivers/status',{method:'POST',body:JSON.stringify(body)}),
  driverLocation: body => request('/drivers/location',{method:'POST',body:JSON.stringify(body)}),
  driverEarnings: signal => request('/drivers/earnings', { signal }),
  driverWallet: () => request('/drivers/wallet'),
  driverAddBank: body => request('/drivers/wallet/bank-accounts', { method: 'POST', body: JSON.stringify(body) }),
  driverWithdraw: (body, key) => request('/drivers/wallet/withdrawals', {
    method: 'POST', headers: { 'Idempotency-Key': key }, body: JSON.stringify(body),
  }),
  adminDriverWallets: driverFinancePages,
  adminWalletFundings: () => request('/admin/wallet/fundings'),
  adminLookupPayos: body => request('/admin/payments/payos/lookup', {method:'POST', body:JSON.stringify(body)}),
  adminReconcileWalletFunding: id => financeRequest(`/admin/wallet/fundings/${encodeURIComponent(id)}/reconcile`, { method: 'POST' }),
  adminVerifyDriverBank: (id, body, context) => financeRequest(`/admin/finance/drivers/bank-accounts/${id}/verify`, { method: 'POST', body: JSON.stringify(body) }, context),
  adminDriverBankBeneficiary: id => financeRequest(`/admin/finance/drivers/bank-accounts/${encodeURIComponent(id)}/beneficiary`, { method: 'POST' }),
  adminReviewDriverWithdrawal: (id, body, context) => financeRequest(`/admin/finance/drivers/withdrawals/${id}/review`, { method: 'POST', body: JSON.stringify(body) }, context),
  adminCreateDriverPayOSPayout: id => financeRequest(`/admin/finance/drivers/withdrawals/${encodeURIComponent(id)}/payos`, { method: 'POST' }),
  adminReconcileDriverPayOSPayout: (id, payoutId, context) => financeRequest(`/admin/finance/drivers/withdrawals/${encodeURIComponent(id)}/payos/reconcile`, { method: 'POST', body: payoutId ? JSON.stringify({ payout_id: payoutId }) : undefined }, context),
  adminDriverPayoutBeneficiary: id => financeRequest(`/admin/finance/drivers/withdrawals/${encodeURIComponent(id)}/beneficiary`, { method: 'POST' }),
  customerDeliveryPhotos: (orderId) => request(`/orders/${orderId}/delivery-photos`),
  adminDeliveryPhotos: (jobId) => request(`/admin/delivery-jobs/${jobId}/photos`),
  cart: () => request('/cart'),
  addCart: body => request('/cart/items',{method:'POST',body:JSON.stringify(body)}),
  deleteCart: id => request(`/cart/items/${id}`,{method:'DELETE'}),
  updateCartItem: (id, quantity) => request(`/cart/items/${id}`,{method:'PUT',body:JSON.stringify({quantity})}),
  checkoutRecovery: key => request('/orders/checkout/recovery', { headers: {'Idempotency-Key':key} }),
  checkout: (body, idempotencyKey) => request('/orders/checkout',{method:'POST',body:JSON.stringify(body),headers:idempotencyKey?{'Idempotency-Key':idempotencyKey}:{}}),
  validateVoucher: (code, delivery) => request(`/vouchers/validate?${new URLSearchParams({ ...delivery, code })}`, { method: 'POST' }),
  addresses: () => request('/customer/addresses'),
  createAddress: body => request('/customer/addresses',{method:'POST',body:JSON.stringify(body)}),
  updateAddress: (id, body) => request(`/customer/addresses/${id}`,{method:'PUT',body:JSON.stringify(body)}),
  deleteAddress: id => request(`/customer/addresses/${id}`,{method:'DELETE'}),
  orders: () => request('/orders'),
  reviewableOrders: orderId => request(orderId ? `/orders/reviewable?order_id=${encodeURIComponent(orderId)}` : '/orders/reviewable'),
  order: id => request(`/orders/${id}`),
  payosAvailability: () => request('/payments/payos/availability'),
  payosStatus: id => request(`/orders/${id}/payments/payos`),
  createPayosLink: id => request(`/orders/${id}/payments/payos`, { method: 'POST' }),
  adminReconcilePayos: id => financeRequest(`/admin/orders/${id}/payments/payos/reconcile`, { method: 'POST' }),
  demoPaymentStatus: id => request(`/orders/${id}/payments/demo`),
  finishDemoPayment: (id, outcome) => request(`/orders/${id}/payments/demo`, {
    method: 'POST', body: JSON.stringify({ outcome }),
  }),
  pay: id => request(`/orders/${id}/pay`,{method:'POST'}),
  recordExternalReturn: (shop,item,body,key) => request(`/seller/inventory-costing/${shop}/returns/${item}`,{method:'POST',headers:{'Idempotency-Key':key},body:JSON.stringify(body)}),
  externalClaimsQueue: (page=1,signal) => request(`/admin/external-claims?page=${page}`,{signal}),
  externalClaims: (id,admin=false,signal) => request(admin?`/admin/external-parcels/${id}/claims`:`/orders/external/parcels/${id}/claims`,{signal}),
  externalClaimDocument: (id,body) => request(`/orders/external/parcels/${id}/claims/documents`,{method:'POST',body:JSON.stringify(body)}),
  externalClaimEvent: (id,body,admin=false) => admin?financeRequest(`/admin/external-parcels/${id}/claims/events`,{method:'POST',headers:{'Idempotency-Key':body.idempotency_key},body:JSON.stringify(body)},{kind:'EXTERNAL_CLAIM',title:'Xác nhận quyết định hồ sơ giao nhận',recipient:`Kiện #${id} · Hồ sơ #${body.root_id||'mới'}`}):request(`/orders/external/parcels/${id}/claims/events`,{method:'POST',body:JSON.stringify(body)}),
  externalShipment: id => request(`/orders/external/parcels/${id}`),
  externalShipmentAction: (id,body) => request(`/orders/external/parcels/${id}/events`,{method:'POST',body:JSON.stringify(body)}),
  sellerOrders: () => request('/seller/orders'),
  sellerAiInsights: () => request('/seller/ai/insights'),
  sellerStatus: (id,status) => request(`/seller/orders/${id}/status?status=${encodeURIComponent(status)}`,{method:'PATCH'}),
  adminSummary: signal => request('/admin/summary', { signal }),
  adminDrivers: signal => request('/admin/drivers', { signal }),
  adminCreateDriver: body => request('/admin/drivers', {method:'POST', body:JSON.stringify(body)}),
  submitPrepaidCancellation: (id, request_id, reason, evidence) => request(`/delivery-incidents/${id}/prepaid-cancellation`, {method:'POST',body:JSON.stringify({request_id,reason,evidence})}),
  cancelUnpaidIncident: (id, reason) => request(`/delivery-incidents/${id}/cancel-unpaid`, {method:"POST",body:JSON.stringify({reason})}),
  sellerCostingCSV: async (shop, period) => {
    const result = await fetch(`${API_BASE}/seller/inventory-costing/${shop}/report.csv?${new URLSearchParams(period)}`, {headers:authHeaders(), cache:"no-store"})
    if (!result.ok) throw new Error("Không tải được CSV giá vốn")
    return result.blob()
  },
  sellerCosting: (shop, path, options) => request(`/seller/inventory-costing/${shop}/${path}`, options),
  deliveryIncidentQueue: signal => request('/delivery-incidents', { signal }),
  inspectIncidentReturn: (id, body) => request(`/delivery-incidents/${id}/return-inspection`, {method:'POST',body:JSON.stringify(body)}),
  submitFailedIncidentRefund: (id, body) => request(`/delivery-incidents/${id}/failed-refund`, {method:'POST',body:JSON.stringify(body)}),
  deliveryIncident: id => request(`/delivery-incidents/${id}`),
  proposeIncidentSchedule: (id, body, context) => financeRequest(`/delivery-incidents/${id}/schedule`, {method:'POST',body:JSON.stringify(body)}, context),
  customerScheduleProposal: id => request(`/orders/${id}/schedule-proposal`),
  confirmIncidentSchedule: (id, proposal) => request(`/orders/${id}/schedule-proposal/${proposal}/confirm`, {method:'POST'}),
  requestDeliveryIncident: (id, kind, reason, supplement_of) => request(`/delivery-incidents/${id}/request`, {method:'POST',body:JSON.stringify({kind,reason,supplement_of})}),
  reviewDeliveryIncident: (id, requestId, decision, reason) => financeRequest(`/delivery-incidents/${id}/requests/${requestId}/review`, {method:'POST',body:JSON.stringify({decision,reason})}),
  adminReleaseDriver: (id, reason) => request(`/admin/delivery-jobs/${id}/release-driver`, {method:'POST',body:JSON.stringify({reason})}),
  adminDeliveryJobs: signal => request('/admin/delivery-jobs', { signal }),
  adminAssignDriver: (jobId, driverId, reason) => request(`/admin/delivery-jobs/${jobId}/assign`,{method:'POST',body:JSON.stringify({driver_id:driverId,reason})}),
  adminUpdateJobStatus: (jobId, status, reason) => request(`/admin/delivery-jobs/${jobId}/status`,{method:'POST',body:JSON.stringify({status, reason})}),
  sellerReportCODCollection: (sellerOrderId, file, fields) => uploadFile(`/seller/orders/${sellerOrderId}/cod-collection/report`, file, fields, 'evidence_file'),
  sellerReturnAdvance: (id, file, amount) => uploadFile(`/seller/orders/${id}/cod-advance-return`, file, {amount}, 'evidence_file'),
  adminFailedAdvances: () => request("/admin/cod-failed-advance"),
  sellerFailedAdvances: () => request("/seller/cod-failed-advance"),
  deliveryIncidentNotifications: () => request("/notifications/delivery-incidents"),
  adminFinanceWorkQueue: signal => request("/admin/finance/work-queue", { signal }),
  adminFinancePolicy: () => request("/admin/finance/approval-policy"),
  adminRecordFailedAdvance: (job, body, key, context) => financeRequest(`/admin/cod-failed-advance/${job}`, {
    method: "POST", body: JSON.stringify(body), headers: {"Idempotency-Key": key},
  }, context),
  adminCODCollectionReports: signal => request('/admin/cod-collection/reports', { signal }),
  adminReviewCODCollection: (reportId, body, context) => financeRequest(`/admin/cod-collection/reports/${reportId}/review`, {method:'POST',body:JSON.stringify(body)}, context),
  adminReviewLocalCODTransfer: (jobId, body, context) => financeRequest(`/admin/local-cod-remittance/${jobId}/review`,
    { method: 'POST', body: JSON.stringify(body) }, context),
  driverReportLocalCODRemittance: (jobId, body) => request(`/drivers/jobs/${jobId}/local-cod-remittance`,
    { method: 'POST', body: JSON.stringify(body) }),
  adminRefundFailedReturn: (id, reason) => financeRequest(`/admin/delivery-jobs/${id}/failed-return/refund`, { method:'POST', body:JSON.stringify({reason}) }),
  driverReceipt: id => request(`/drivers/jobs/${id}/receipt`),
  recordHandoff: (id, body) => request(`/drivers/jobs/${id}/receipt/handoffs`, {method:'POST', body:JSON.stringify(body)}),
  proposeDriverReceiptTime: (id, leg, body) => request(`/drivers/jobs/${id}/receipt/handoffs/${leg}/corrections`, {method:'POST', body:JSON.stringify(body)}),
  buyerReceipt: id => request(`/orders/${id}/receipt`),
  confirmReceipt: (order, leg, body) => request(`/orders/${order}/receipt/handoffs/${leg}/confirm`, {method:'POST', body:JSON.stringify(body)}),
  adminReceipt: id => request(`/admin/receipt/jobs/${id}`),
  receiptConflicts: () => request('/admin/receipt/conflicts'),
  resolveReceipt: (leg, body) => request(`/admin/receipt/handoffs/${leg}/resolve`, {method:'POST', body:JSON.stringify(body)}),
  proposeReceiptTime: (leg, body) => request(`/admin/receipt/handoffs/${leg}/corrections`, {method:'POST', body:JSON.stringify(body)}),
  decideReceiptTime: (proposal, body) => financeRequest(`/admin/receipt/corrections/${proposal}/decision`, {method:'POST', body:JSON.stringify(body)}),
  adminGetUsers: signal => request('/admin/users', { signal }),
  adminGetShops: signal => request('/admin/shops', { signal }),
  adminGetOrders: signal => request('/admin/orders', { signal }),
  cancelOrder: id => request(`/orders/${id}/cancel`, {method: 'POST'}),
  adminGetWallets: signal => request('/admin/wallets', { signal }),
  adminGetWalletTransactions: signal => request('/admin/wallet-transactions', { signal }),
  getMyWallet: () => request('/wallet/me'),
  topupWallet: body => request('/wallet/topup',{method:'POST',body:JSON.stringify(body)}),
  walletFundings: () => request('/wallet/fundings'),
  createWalletFunding: body => request('/wallet/fundings', { method: 'POST', body: JSON.stringify(body) }),
  reconcileWalletFunding: id => request(`/wallet/fundings/${encodeURIComponent(id)}/reconcile`, { method: 'POST' }),
  getWalletTransactions: () => request('/wallet/transactions'),
  conversations: () => request('/conversations'),
  createConversation: shop_id => request('/conversations',{method:'POST',body:JSON.stringify({shop_id})}),
  messages: (conversationId, signal) => request(`/conversations/${conversationId}/messages`, { signal }),
  sendMessage: (conversationId, content) => request(`/conversations/${conversationId}/messages`,{method:'POST',body:JSON.stringify({content})}),
  shareProduct: (conversationId, body) => request(`/conversations/${conversationId}/product`,{method:'POST',body:JSON.stringify(body)}),
  createQuote: (conversationId, body) => request(`/conversations/${conversationId}/quote`,{method:'POST',body:JSON.stringify(body)}),
  acceptQuote: (conversationId, messageId) => request(`/conversations/${conversationId}/messages/${messageId}/accept-quote`,{method:'POST'}),
  markConversationRead: conversationId => request(`/conversations/${conversationId}/read`,{method:'POST'}),
}

export const TOKEN_KEY = 'flowerai_token'
const FINANCE_W04_SESSION_KEY = 'flowerai_w04_test_session'
export function getToken() {
  if (FINANCE_W04_TEST) return sessionStorage.getItem(FINANCE_W04_SESSION_KEY)
  return COOKIE_SESSION ? academicSession : localStorage.getItem(TOKEN_KEY)
}
export function setToken(token) {
  if (COOKIE_SESSION) {
    localStorage.removeItem(TOKEN_KEY)
    academicSession = Symbol('session')
  } else if (FINANCE_W04_TEST) sessionStorage.setItem(FINANCE_W04_SESSION_KEY, token)
  else localStorage.setItem(TOKEN_KEY, token)
  return getToken()
}
export function clearToken() {
  adminReadCooldowns.clear()
  sessionMarker = ''
  academicSession = null
  if (FINANCE_W04_TEST) sessionStorage.removeItem(FINANCE_W04_SESSION_KEY)
  else localStorage.removeItem(TOKEN_KEY)
}
export { API_BASE }
