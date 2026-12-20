export const API_BASE = import.meta.env?.VITE_API_BASE || '/api/v1'
const mediaBase = API_BASE.replace(/\/api\/v1\/?$/, '')
export const absoluteMedia = url => url?.startsWith('/') ? `${mediaBase}${url}` : url

export function evidenceURL(value, base = API_BASE, origin = window.location.origin) {
  const api = new URL(base, origin)
  const target = new URL(value, api.origin)
  const path = target.pathname.replace(/^\/api\/v1(?=\/)/, '')
  if (target.origin !== api.origin || !/^\/(delivery-photos\/\d+\/content|admin\/cod-collection\/reports\/\d+\/evidence|admin\/finance\/reconciliation\/[a-f0-9]{32}\/(?:failed-)?evidence|orders\/external\/parcels\/[1-9][0-9]*\/claims\/documents\/[a-f0-9]{32})$/.test(path)) {
    throw new Error('Đường dẫn ảnh bằng chứng không hợp lệ.')
  }
  return api.href.replace(/\/$/, '') + path
}
