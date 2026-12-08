const sharedCache = new Map()
const TYPES = new Set(['product', 'shop', 'flower', 'occasion', 'color'])
export const suggestionQuery = value => typeof value === 'string' ? value.trim().slice(0, 200) : ''

export function normalizeSuggestions(response, limit = 8) {
  if (!response || !Array.isArray(response.items)) throw new Error('Invalid catalog suggestions')
  return response.items.slice(0, limit).filter(item => item && TYPES.has(item.type)
    && typeof item.label === 'string' && item.label.trim() && item.label.length <= 200
    && typeof item.query === 'string' && item.query.trim() && item.query.length <= 200)
    .map(item => ({ type: item.type, label: item.label, query: item.query,
      ...(Number.isSafeInteger(item.product_id) && item.product_id > 0 ? { product_id: item.product_id } : {}),
      ...(Number.isSafeInteger(item.shop_id) && item.shop_id > 0 ? { shop_id: item.shop_id } : {}) }))
}

export function suggestionDestination(value, item) {
  if (item?.type === 'product' && Number.isSafeInteger(item.product_id) && item.product_id > 0) return `/product/${item.product_id}`
  if (item?.type === 'shop' && Number.isSafeInteger(item.shop_id) && item.shop_id > 0) return `/shop/${item.shop_id}`
  const query = suggestionQuery(value)
  return query ? `/search?q=${encodeURIComponent(query)}` : '/search'
}

// Public catalog only. Never cache sessions, addresses or user-specific data.
export function createSuggestionController({ fetchSuggestions, onState, cache = sharedCache,
  now = Date.now, schedule = setTimeout, cancel = clearTimeout, debounce = 300, ttl = 60000, capacity = 30 }) {
  let timer, controller, sequence = 0, disposed = false
  const stop = () => { cancel(timer); timer = undefined; controller?.abort(); controller = undefined }
  const search = raw => {
    if (disposed) return
    stop()
    const current = ++sequence
    const query = suggestionQuery(raw)
    if (!query) { onState({ query, status: 'idle', items: [] }); return }
    const cached = cache.get(query)
    if (cached && now() - cached.at < ttl && now() >= cached.at) {
      cache.delete(query); cache.set(query, cached)
      onState({ query, status: 'ready', items: cached.items }); return
    }
    cache.delete(query)
    onState({ query, status: 'loading', items: [] })
    timer = schedule(async () => {
      controller = new AbortController()
      const signal = controller.signal
      try {
        const response = await fetchSuggestions(query, signal)
        if (disposed || current !== sequence || signal.aborted) return
        if (suggestionQuery(response?.query) !== query) throw new Error('Mismatched suggestion query')
        const items = normalizeSuggestions(response)
        cache.set(query, { at: now(), items })
        while (cache.size > capacity) cache.delete(cache.keys().next().value)
        onState({ query, status: 'ready', items })
      } catch {
        if (!disposed && current === sequence && !signal.aborted) onState({ query, status: 'error', items: [] })
      }
    }, debounce)
  }
  return { search, dispose() { disposed = true; ++sequence; stop() } }
}
