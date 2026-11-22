import { API_BASE, evidenceURL } from './media'

export async function fetchAuthorizedDeliveryPhoto(url) {
  const token = localStorage.getItem('flowerai_token')
  const response = await fetch(evidenceURL(url), {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
    redirect: 'error',
  })
  if (!response.ok) throw new Error('Không thể tải ảnh bằng chứng được bảo vệ.')
  return response.blob()
}

async function request(path, options = {}) {
  const token = localStorage.getItem('flowerai_token')
  const headers = options.body instanceof FormData ? {...options.headers} : {'Content-Type':'application/json', ...(options.headers || {})}
  if (token) headers.Authorization = `Bearer ${token}`
  const res = await fetch(`${API_BASE}${path}`, {...options, headers, ...(token ? { cache: 'no-store' } : {})})
  const data = await res.json().catch(() => ({}))
  if (!res.ok) {
    if (res.status === 401 && !path.startsWith('/auth/login') && token && localStorage.getItem('flowerai_token') === token) {
      clearToken()
      window.dispatchEvent(new Event('flowerai-session-expired'))
    }
    const detail = Array.isArray(data.detail)
      ? data.detail.map(x => x.msg || JSON.stringify(x)).join(', ')
      : (typeof data.detail === 'string' ? data.detail : data.detail ? JSON.stringify(data.detail) : 'Có lỗi xảy ra')
    const error = new Error(detail)
    error.status = res.status
    throw error
  }
  return data
}

/** Upload file without Content-Type header (browser sets multipart boundary) */
async function uploadFile(path, file, fields = {}, fileField = 'file') {
  const token = localStorage.getItem('flowerai_token')
  const form = new FormData()
  form.append(fileField, file)
  Object.entries(fields).forEach(([key, value]) => {
    if (value !== null && value !== undefined) form.append(key, String(value))
  })
  const headers = {}
  if (token) headers.Authorization = `Bearer ${token}`
  const res = await fetch(`${API_BASE}${path}`, { method: 'POST', headers, body: form })
  const data = await res.json().catch(() => ({}))
  if (!res.ok) {
    const detail = Array.isArray(data.detail)
      ? data.detail.map(x => x.msg || JSON.stringify(x)).join(', ')
      : (typeof data.detail === 'string' ? data.detail : data.detail ? JSON.stringify(data.detail) : 'Có lỗi xảy ra')
    const error = new Error(detail)
    error.status = res.status
    throw error
  }
  return data
}

export const api = {
  login: (email,password) => request('/auth/login', {method:'POST',body:JSON.stringify({username:email,password})}),
  logout: () => request('/auth/logout', { method: 'POST' }),
  me: () => request('/auth/me'),
  updateProfile: body => request('/auth/me',{method:'PUT',body:JSON.stringify(body)}),
  async changePassword(body) {
    const previous = localStorage.getItem('flowerai_token')
    const result = await request('/auth/change-password', {method: 'POST', body: JSON.stringify(body)})
    if (result.access_token && previous === localStorage.getItem('flowerai_token')) setToken(result.access_token)
    return result
  },
  register: body => request('/auth/register',{method:'POST',body:JSON.stringify(body)}),
  verifyEmail: (email, code) => request('/auth/verify-email',{method:'POST',body:JSON.stringify({email, code})}),
  demoOtp: email => request('/auth/demo/otp',{method:'POST',body:JSON.stringify({email})}),
  resendVerification: email => request('/auth/resend-verification',{method:'POST',body:JSON.stringify({email})}),
  forgotPassword: email => request('/auth/forgot-password',{method:'POST',body:JSON.stringify({email})}),
  resetPassword: body => request('/auth/reset-password',{method:'POST',body:JSON.stringify(body)}),
  products: (q, city) => { const params = new URLSearchParams(); if (q) params.set('q', q); if (city) params.set('city', city); const qs = params.toString(); return request(`/products${qs ? `?${qs}` : ''}`) },
  sellerShop: () => request('/seller/shop'),
  updateSellerShop: body => request('/seller/shop',{method:'PUT',body:JSON.stringify(body)}),
  sellerDeliverySlots: () => request('/seller/shop/delivery-slots'),
  updateSellerDeliverySlots: slots => request('/seller/shop/delivery-slots',{method:'PUT',body:JSON.stringify({slots})}),
  sellerCategories: signal => request('/seller/categories', { signal }),
  sellerProducts: () => request('/seller/products'),
  uploadProductImage: file => {
    const token = localStorage.getItem('flowerai_token')
    const form = new FormData()
    form.append('file', file)
    return fetch(`${API_BASE}/seller/product-image`, {method:'POST', body:form, headers: token ? {Authorization:'Bearer ' + token} : {}}).then(async res => {
      const data = await res.json().catch(() => ({}))
      if (!res.ok) throw new Error(data.detail || 'Không thể tải ảnh sản phẩm')
      return data
    })
  },
  uploadProductVideo: file => {
    const token = localStorage.getItem('flowerai_token')
    const form = new FormData()
    form.append('file', file)
    return fetch(`${API_BASE}/seller/product-video`, { method: 'POST', body: form, headers: token ? { Authorization: `Bearer ${token}` } : {} }).then(async res => {
      const data = await res.json().catch(() => ({}))
      if (!res.ok) throw new Error(data.detail || 'Không thể tải video sản phẩm')
      return data
    })
  },
  sellerVariantBatches: variantId => request(`/seller/variants/${variantId}/batches`),
  createSellerBatch: (variantId, body) => request(`/seller/variants/${variantId}/batches`, {method:'POST', body:JSON.stringify(body)}),
  wasteSellerBatch: batchId => request(`/seller/batches/${batchId}/waste`, {method:'POST'}),
  createSellerProduct: body => request('/seller/products',{method:'POST',body:JSON.stringify(body)}),
  updateSellerProduct: (id, body) => request(`/seller/products/${id}`,{method:'PUT',body:JSON.stringify(body)}),
  deleteSellerProduct: id => request(`/seller/products/${id}`,{method:'DELETE'}),
  shops: (city, q) => { const params = new URLSearchParams(); if (city) params.set('city', city); if (q) params.set('q', q); const qs = params.toString(); return request(`/shops${qs ? `?${qs}` : ''}`) },
  shop: id => request(`/shops/${id}`),
  aiChat: body => request('/ai/chat',{method:'POST',body:JSON.stringify(body)}),
  aiSearch: body => request('/ai/search',{method:'POST',body:JSON.stringify(body)}),
  aiImageSearch: (file, conversation = []) => {
    const token = localStorage.getItem('flowerai_token')
    const form = new FormData()
    form.append('file', file)
    form.append('conversation', JSON.stringify(conversation))
    return fetch(`${API_BASE}/ai/image-search`, {method:'POST', body:form, headers: token ? {Authorization:`Bearer ${token}`} : {}}).then(async res => {
      const data = await res.json().catch(() => ({}))
      if (!res.ok) throw new Error(data.detail || 'Không thể phân tích ảnh')
      return data
    })
  },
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
  deliverySlots: (date, cartItemIds, deliveryType = 'STANDARD') => request(`/delivery-slots?delivery_date=${date}&delivery_type=${encodeURIComponent(deliveryType)}${cartItemIds && cartItemIds.length ? `&cart_item_ids=${cartItemIds.join(',')}` : ''}`),
  deliveryQuote: params => request(`/delivery-quote?${new URLSearchParams(params).toString()}`),
  driverMe: () => request('/drivers/me'),
  driverJobs: history => request(`/drivers/jobs${history ? '?history=true' : ''}`),
  driverJob: id => request(`/drivers/jobs/${id}`),
  driverAccept: id => request(`/drivers/jobs/${id}/accept`,{method:'POST'}),
  driverReject: id => request(`/drivers/jobs/${id}/reject`,{method:'POST'}),
  driverArrivedShop: id => request(`/drivers/jobs/${id}/arrived-shop`,{method:'POST'}),
  driverPickedUp: id => request(`/drivers/jobs/${id}/picked-up`,{method:'POST'}),
  driverArrivedCustomer: id => request(`/drivers/jobs/${id}/arrived-customer`,{method:'POST'}),
  driverComplete: (id, coordinates) => request(`/drivers/jobs/${id}/complete`,{method:'POST',body:JSON.stringify(coordinates || {})}),
  driverUploadPhoto: (id, file, fields) => uploadFile(`/drivers/jobs/${id}/photos`, file, fields || {}),
  driverCODAdvance: (id, file, amount) => uploadFile(`/drivers/jobs/${id}/cod-advance`, file, {amount}, 'evidence_file'),
  driverCODCollection: (id, file, amount) => uploadFile(`/drivers/jobs/${id}/cod-collection`, file, {amount}, 'evidence_file'),
  driverConfirmAdvanceReturn: (id, file, amount) => uploadFile(`/drivers/jobs/${id}/cod-advance-return-confirm`, file, {amount}, 'evidence_file'),
  driverReportFailedAttempt: (id, body) => request(`/drivers/jobs/${id}/failed-attempt`, {method:'POST',body:JSON.stringify(body)}),
  driverCompleteReturn: id => request(`/drivers/jobs/${id}/complete-return`, {method:'POST'}),
  driverDeletePhoto: (jobId, photoId) => request(`/drivers/jobs/${jobId}/photos/${photoId}`,{method:'DELETE'}),
  driverGetPhotos: (id) => request(`/drivers/jobs/${id}/photos`),
  driverStatus: body => request('/drivers/status',{method:'POST',body:JSON.stringify(body)}),
  driverLocation: body => request('/drivers/location',{method:'POST',body:JSON.stringify(body)}),
  driverEarnings: () => request('/drivers/earnings'),
  customerDeliveryPhotos: (orderId) => request(`/orders/${orderId}/delivery-photos`),
  adminDeliveryPhotos: (jobId) => request(`/admin/delivery-jobs/${jobId}/photos`),
  cart: () => request('/cart'),
  addCart: body => request('/cart/items',{method:'POST',body:JSON.stringify(body)}),
  deleteCart: id => request(`/cart/items/${id}`,{method:'DELETE'}),
  updateCartItem: (id, quantity) => request(`/cart/items/${id}`,{method:'PUT',body:JSON.stringify({quantity})}),
  checkout: (body, idempotencyKey) => request('/orders/checkout',{method:'POST',body:JSON.stringify(body),headers:idempotencyKey?{'Idempotency-Key':idempotencyKey}:{}}),
  validateVoucher: (code, delivery) => request(`/vouchers/validate?${new URLSearchParams({ ...delivery, code })}`, { method: 'POST' }),
  addresses: () => request('/customer/addresses'),
  createAddress: body => request('/customer/addresses',{method:'POST',body:JSON.stringify(body)}),
  updateAddress: (id, body) => request(`/customer/addresses/${id}`,{method:'PUT',body:JSON.stringify(body)}),
  deleteAddress: id => request(`/customer/addresses/${id}`,{method:'DELETE'}),
  orders: () => request('/orders'),
  reviewableOrders: () => request('/orders/reviewable'),
  order: id => request(`/orders/${id}`),
  payosAvailability: () => request('/payments/payos/availability'),
  payosStatus: id => request(`/orders/${id}/payments/payos`),
  createPayosLink: id => request(`/orders/${id}/payments/payos`, { method: 'POST' }),
  pay: id => request(`/orders/${id}/pay`,{method:'POST'}),
  sellerOrders: () => request('/seller/orders'),
  sellerAiInsights: () => request('/seller/ai/insights'),
  sellerStatus: (id,status) => request(`/seller/orders/${id}/status?status=${encodeURIComponent(status)}`,{method:'PATCH'}),
  adminSummary: () => request('/admin/summary'),
  adminDrivers: () => request('/admin/drivers'),
  adminDeliveryJobs: () => request('/admin/delivery-jobs'),
  adminAssignDriver: (jobId, driverId) => request(`/admin/delivery-jobs/${jobId}/assign`,{method:'POST',body:JSON.stringify({driver_id:driverId})}),
  adminUpdateJobStatus: (jobId, status, reason) => request(`/admin/delivery-jobs/${jobId}/status`,{method:'POST',body:JSON.stringify({status, reason})}),
  sellerReportCODCollection: (sellerOrderId, file, fields) => uploadFile(`/seller/orders/${sellerOrderId}/cod-collection/report`, file, fields, 'evidence_file'),
  sellerReturnAdvance: (id, file, amount) => uploadFile(`/seller/orders/${id}/cod-advance-return`, file, {amount}, 'evidence_file'),
  adminCODCollectionReports: () => request('/admin/cod-collection/reports'),
  adminReviewCODCollection: (reportId, body) => request(`/admin/cod-collection/reports/${reportId}/review`, {method:'POST',body:JSON.stringify(body)}),
  adminRefundFailedReturn: (id, reason) => request(`/admin/delivery-jobs/${id}/failed-return/refund`, { method:'POST', body:JSON.stringify({reason}) }),
  driverReceipt: id => request(`/drivers/jobs/${id}/receipt`),
  recordHandoff: (id, body) => request(`/drivers/jobs/${id}/receipt/handoffs`, {method:'POST', body:JSON.stringify(body)}),
  proposeDriverReceiptTime: (id, leg, body) => request(`/drivers/jobs/${id}/receipt/handoffs/${leg}/corrections`, {method:'POST', body:JSON.stringify(body)}),
  buyerReceipt: id => request(`/orders/${id}/receipt`),
  confirmReceipt: (order, leg, body) => request(`/orders/${order}/receipt/handoffs/${leg}/confirm`, {method:'POST', body:JSON.stringify(body)}),
  adminReceipt: id => request(`/admin/receipt/jobs/${id}`),
  receiptConflicts: () => request('/admin/receipt/conflicts'),
  resolveReceipt: (leg, body) => request(`/admin/receipt/handoffs/${leg}/resolve`, {method:'POST', body:JSON.stringify(body)}),
  proposeReceiptTime: (leg, body) => request(`/admin/receipt/handoffs/${leg}/corrections`, {method:'POST', body:JSON.stringify(body)}),
  decideReceiptTime: (proposal, body) => request(`/admin/receipt/corrections/${proposal}/decision`, {method:'POST', body:JSON.stringify(body)}),
  adminGetUsers: () => request('/admin/users'),
  adminGetShops: () => request('/admin/shops'),
  adminGetOrders: () => request('/admin/orders'),
  cancelOrder: id => request(`/orders/${id}/cancel`, {method: 'POST'}),
  adminGetWallets: () => request('/admin/wallets'),
  adminGetWalletTransactions: () => request('/admin/wallet-transactions'),
  getMyWallet: () => request('/wallet/me'),
  topupWallet: body => request('/wallet/topup',{method:'POST',body:JSON.stringify(body)}),
  getWalletTransactions: () => request('/wallet/transactions'),
  conversations: () => request('/conversations'),
  createConversation: shop_id => request('/conversations',{method:'POST',body:JSON.stringify({shop_id})}),
  messages: conversationId => request(`/conversations/${conversationId}/messages`),
  sendMessage: (conversationId, content) => request(`/conversations/${conversationId}/messages`,{method:'POST',body:JSON.stringify({content})}),
  shareProduct: (conversationId, body) => request(`/conversations/${conversationId}/product`,{method:'POST',body:JSON.stringify(body)}),
  createQuote: (conversationId, body) => request(`/conversations/${conversationId}/quote`,{method:'POST',body:JSON.stringify(body)}),
  acceptQuote: (conversationId, messageId) => request(`/conversations/${conversationId}/messages/${messageId}/accept-quote`,{method:'POST'}),
  markConversationRead: conversationId => request(`/conversations/${conversationId}/read`,{method:'POST'}),
}

export const TOKEN_KEY = 'flowerai_token'
export function getToken(){return localStorage.getItem(TOKEN_KEY)}
export function setToken(token){localStorage.setItem(TOKEN_KEY,token)}
export function clearToken(){localStorage.removeItem(TOKEN_KEY)}
export { API_BASE }
