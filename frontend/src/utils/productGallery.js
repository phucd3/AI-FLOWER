function identity(source, origin) {
  const media = typeof source === 'string' ? { url: source } : source
  if (!media?.url || typeof media.url !== 'string') return []
  const keys = []
  for (const field of ['media_id', 'asset_id']) {
    if (media[field] != null && String(media[field]).trim()) keys.push(field + ':' + media[field])
  }
  if (typeof media.sha256 === 'string' && /^[0-9a-f]{64}$/i.test(media.sha256)) keys.push('sha256:' + media.sha256.toLowerCase())
  try {
    const url = new URL(media.url, origin)
    if (url.origin === origin && url.pathname.startsWith('/media/')) {
      url.searchParams.delete('_cache')
      url.searchParams.delete('cacheBust')
    }
    keys.push('url:' + url.href)
  } catch {
    keys.push('url:' + media.url)
  }
  return keys
}

export function buildProductGallery(product, origin, videoFirst = true) {
  const entries = []
  const seen = new Map()
  const byVariant = new Map()
  const add = (source, type) => {
    const keys = identity(source, origin).map(key => type + ':' + key)
    if (!keys.length) return null
    const matches = new Set(keys.map(key => seen.get(key)).filter(Boolean))
    const existing = entries.find(item => matches.has(item))
    const item = existing || { type, url: typeof source === 'string' ? source : source.url, key: keys[0] }
    if (!existing) entries.push(item)
    for (const duplicate of matches) {
      if (duplicate === item) continue
      entries.splice(entries.indexOf(duplicate), 1)
      for (const [key, value] of seen) if (value === duplicate) seen.set(key, item)
      for (const [id, value] of byVariant) if (value === duplicate.key) byVariant.set(id, item.key)
    }
    for (const key of keys) seen.set(key, item)
    return item
  }
  if (videoFirst) for (const video of product.video_urls || []) add(video, 'video')
  add(product.image_url, 'image')
  for (const image of product.image_urls || []) add(image, 'image')
  for (const variant of product.variants || []) {
    for (const image of variant.image_urls || []) {
      const item = add(image, 'image')
      if (item && !byVariant.has(variant.id)) byVariant.set(variant.id, item.key)
    }
  }
  if (!videoFirst) for (const video of product.video_urls || []) add(video, 'video')
  const fallback = entries.find(item => item.type === 'image')
  for (const variant of product.variants || []) {
    if (!byVariant.has(variant.id) && fallback) byVariant.set(variant.id, fallback.key)
  }
  if (!entries.length) entries.push({ type: 'emoji', url: product.emoji || '🌸', key: 'placeholder' })
  return { entries, byVariant }
}

export function nextProductImage(entries, preferredKey) {
  return entries.find(item => item.type === 'image' && item.key === preferredKey) || entries.find(item => item.type === 'image') || null
}
