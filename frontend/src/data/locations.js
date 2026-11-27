const provinceNames = ['An Giang', 'Bà Rịa - Vũng Tàu', 'Bắc Giang', 'Bắc Kạn', 'Bạc Liêu', 'Bắc Ninh', 'Bến Tre', 'Bình Định', 'Bình Dương', 'Bình Phước', 'Bình Thuận', 'Cà Mau', 'Cao Bằng', 'Cần Thơ', 'Đà Nẵng', 'Đắk Lắk', 'Đắk Nông', 'Điện Biên', 'Đồng Nai', 'Đồng Tháp', 'Gia Lai', 'Hà Giang', 'Hà Nam', 'Hà Nội', 'Hà Tĩnh', 'Hải Dương', 'Hải Phòng', 'Hậu Giang', 'Hòa Bình', 'Hưng Yên', 'Khánh Hòa', 'Kiên Giang', 'Kon Tum', 'Lai Châu', 'Lâm Đồng', 'Lạng Sơn', 'Lào Cai', 'Long An', 'Nam Định', 'Nghệ An', 'Ninh Bình', 'Ninh Thuận', 'Phú Thọ', 'Phú Yên', 'Quảng Bình', 'Quảng Nam', 'Quảng Ngãi', 'Quảng Ninh', 'Quảng Trị', 'Sóc Trăng', 'Sơn La', 'Tây Ninh', 'Thái Bình', 'Thái Nguyên', 'Thanh Hóa', 'Thừa Thiên Huế', 'Tiền Giang', 'Hồ Chí Minh', 'Trà Vinh', 'Tuyên Quang', 'Vĩnh Long', 'Vĩnh Phúc', 'Yên Bái']

export const vietnamLocations = Object.fromEntries(provinceNames.map(name => [name, []]))
Object.assign(vietnamLocations, {
  'Hà Nội': ['Ba Đình', 'Bắc Từ Liêm', 'Cầu Giấy', 'Đống Đa', 'Hà Đông', 'Hai Bà Trưng', 'Hoàn Kiếm', 'Hoàng Mai', 'Long Biên', 'Nam Từ Liêm', 'Tây Hồ', 'Thanh Xuân', 'Sóc Sơn', 'Đông Anh', 'Gia Lâm', 'Hoài Đức', 'Mê Linh', 'Thanh Trì', 'Thường Tín', 'Đan Phượng', 'Chương Mỹ', 'Phúc Thọ', 'Quốc Oai', 'Ba Vì', 'Mỹ Đức', 'Ứng Hòa', 'Thạch Thất', 'Thanh Oai', 'Phú Xuyên'],
  'Hồ Chí Minh': ['Quận 1', 'Quận 3', 'Quận 4', 'Quận 5', 'Quận 6', 'Quận 7', 'Quận 8', 'Quận 10', 'Quận 11', 'Quận 12', 'Bình Thạnh', 'Bình Tân', 'Bình Chánh', 'Củ Chi', 'Gò Vấp', 'Hóc Môn', 'Nhà Bè', 'Phú Nhuận', 'Tân Bình', 'Tân Phú', 'Thủ Đức', 'Cần Giờ'],
  'Đà Nẵng': ['Hải Châu', 'Thanh Khê', 'Sơn Trà', 'Ngũ Hành Sơn', 'Liên Chiểu', 'Cẩm Lệ', 'Hòa Vang', 'Hoàng Sa'],
  'Cần Thơ': ['Ninh Kiều', 'Bình Thủy', 'Cái Răng', 'Ô Môn', 'Thốt Nốt', 'Phong Điền', 'Cờ Đỏ', 'Vĩnh Thạnh'],
  'Hải Phòng': ['Hồng Bàng', 'Lê Chân', 'Ngô Quyền', 'Kiến An', 'Hải An', 'Đồ Sơn', 'Dương Kinh', 'An Dương', 'An Lão', 'Kiến Thụy', 'Thủy Nguyên', 'Tiên Lãng', 'Vĩnh Bảo', 'Cát Hải', 'Bạch Long Vĩ'],
  'Bình Dương': ['Thủ Dầu Một', 'Dĩ An', 'Thuận An', 'Tân Uyên', 'Bến Cát', 'Bắc Tân Uyên', 'Dầu Tiếng', 'Phú Giáo'],
  'Đồng Nai': ['Biên Hòa', 'Long Khánh', 'Nhơn Trạch', 'Long Thành', 'Trảng Bom', 'Thống Nhất', 'Cẩm Mỹ', 'Xuân Lộc', 'Định Quán', 'Tân Phú', 'Vĩnh Cửu'],
  'Khánh Hòa': ['Nha Trang', 'Cam Ranh', 'Ninh Hòa', 'Vạn Ninh', 'Diên Khánh', 'Khánh Vĩnh', 'Khánh Sơn', 'Cam Lâm'],
})
export const cities = provinceNames
const isDemoMode = () => import.meta.env?.MODE === 'demo'
/* Approximate centres for the largest hubs. Everything else is resolved live by
   the geocoder, so the map never pins an unrelated city by mistake. */
export const cityCenters = {
  'Hà Nội': [21.0285, 105.8542],
  'Hồ Chí Minh': [10.8231, 106.6297],
  'Đà Nẵng': [16.0544, 108.2022],
  'Cần Thơ': [10.0452, 105.7469],
  'Hải Phòng': [20.8449, 106.6881],
  'Thừa Thiên Huế': [16.4637, 107.5909],
  'Khánh Hòa': [12.2388, 109.1967],
  'Lâm Đồng': [11.9404, 108.4583],
  'Đồng Nai': [10.9453, 106.8176],
  'Bà Rịa - Vũng Tàu': [10.4960, 107.1680],
}

/* Neutral fallback for provinces without a hardcoded centre — roughly the middle
   of the country. The live geocoder refines it to the real city right after. */
export const vietnamCenter = [16.0471, 108.2062]

let locationsPromise
const PREFIX = /^(Tỉnh|Thành phố|Thành Phố|TP\.?|Quận|Q\.?|Huyện|H\.?|Thị xã|Thị trấn|Phường|Xã)\s+/i
const cleanPlaceName = name => String(name || '').replace(PREFIX, '').trim()
export function loadVietnamLocations({ localOnly = isDemoMode() } = {}) {
  if (localOnly) return Promise.resolve(vietnamLocations)
  if (!locationsPromise) {
    locationsPromise = fetch('https://provinces.open-api.vn/api/?depth=2')
      .then(response => {
        if (!response.ok) throw new Error('Không thể tải danh sách địa chỉ')
        return response.json()
      })
      .then(provinces => Object.fromEntries(provinces.map(province => [
        cleanPlaceName(province.name),
        (province.districts || []).map(district => cleanPlaceName(district.name)),
      ])))
      .catch(() => vietnamLocations)
  }
  return locationsPromise
}

const PHOTON_SEARCH = 'https://photon.komoot.io/api/'
const OSM_SEARCH = 'https://nominatim.openstreetmap.org/search'
const geoHeaders = { Accept: 'application/json' }

/* Geocoder fallback chain: Photon (komoot, no key, CORS-friendly) first, then
   Nominatim. Some networks block *.openstreetmap.org entirely, so each provider
   gets its own cooldown persisted in sessionStorage — a hard refresh never
   re-probes a host that just refused the connection, keeping the console clean.
   Everything is cached + paced (~1 req/s) to stay within usage limits. */
const geoCache = new Map()
const COOLDOWN_KEY = 'flowerai_geo_cooldowns'
let lastGeoCall = 0

function loadCooldowns() {
  try { return JSON.parse(sessionStorage.getItem(COOLDOWN_KEY)) || {} } catch { return {} }
}
function saveCooldowns(map) {
  try { sessionStorage.setItem(COOLDOWN_KEY, JSON.stringify(map)) } catch { /* private mode */ }
}
function blockProvider(cooldowns, id, ms) {
  cooldowns[id] = Date.now() + ms
  saveCooldowns(cooldowns)
}
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms))

/* Photon returns GeoJSON features; reshape them into the Nominatim row format
   so normalizeOsmRow/geocodeAddress work unchanged for both providers. */
function photonToOsmRow(feature) {
  const p = feature.properties || {}
  const coords = (feature.geometry && feature.geometry.coordinates) || []
  const house = p.housenumber || ''
  const road = p.street || p.name || ''
  const district = p.district || p.county || p.suburb || ''
  const city = p.city || p.town || p.village || ''
  const line = [house, road].filter(Boolean).join(' ').trim()
  return {
    place_id: p.osm_id ? `${p.osm_type}-${p.osm_id}` : `${coords[1]},${coords[0]}`,
    display_name: [line, district, city, p.state, p.country].filter(Boolean).join(', '),
    address: {
      house_number: house,
      road,
      pedestrian: !house ? road : '',
      district,
      county: p.county || '',
      suburb: p.suburb || '',
      city,
      town: p.town || '',
      state: p.state || '',
      country: p.country || '',
    },
    lat: Number(coords[1]),
    lon: Number(coords[0]),
  }
}

const GEO_PROVIDERS = [
  {
    id: 'photon',
    build: (query, limit) => `${PHOTON_SEARCH}?q=${encodeURIComponent(query)}&limit=${limit}`,
    extract: data => (Array.isArray(data?.features) ? data.features.map(photonToOsmRow) : []),
  },
  {
    id: 'nominatim',
    build: (query, limit) => `${OSM_SEARCH}?format=jsonv2&limit=${limit}&countrycodes=vn&addressdetails=1&q=${encodeURIComponent(query)}`,
    extract: data => (Array.isArray(data) ? data : []),
  },
]

async function geoSearch(query, limit, signal) {
  const cacheKey = `${limit}::${query}`
  if (geoCache.has(cacheKey)) return geoCache.get(cacheKey)
  if (typeof navigator !== 'undefined' && navigator.onLine === false) return []
  const cooldowns = loadCooldowns()
  let rows = []
  for (const provider of GEO_PROVIDERS) {
    if ((cooldowns[provider.id] || 0) > Date.now()) continue
    const gap = Date.now() - lastGeoCall
    if (gap < 1100) await sleep(1100 - gap)
    let response
    lastGeoCall = Date.now()
    try {
      response = await fetch(provider.build(query, limit), { signal, headers: geoHeaders })
    } catch (error) {
      if (error?.name === 'AbortError') throw error
      // Connection refused (blocked host): pause this provider for 5 minutes.
      blockProvider(cooldowns, provider.id, 5 * 60000)
      continue
    }
    if (!response.ok) {
      if (response.status === 429 || response.status >= 500) blockProvider(cooldowns, provider.id, 60000)
      continue
    }
    rows = provider.extract(await response.json().catch(() => null))
    if (rows.length) break
  }
  geoCache.set(cacheKey, rows)
  if (geoCache.size > 120) geoCache.delete(geoCache.keys().next().value)
  return rows
}

export function mapQuery({ address, district, city }) {
  return [address, district, city, 'Việt Nam'].filter(Boolean).join(', ')
}

/* Pick the candidate that best matches what the user actually typed
   (house number + street name + district), instead of trusting rank #1 —
   geocoders often return a same-city street that merely looks similar. */
function sameCityAsQuery(row, city) {
  const a = row.address || {}
  const found = dedupeKey(cleanPlaceName(a.city || a.town || a.village || a.state || ''))
  const wanted = dedupeKey(cleanPlaceName(city || ''))
  return !found || !wanted || found === wanted
}
function streetScore(row, { address, district }) {
  const a = row.address || {}
  const line = dedupeKey([a.house_number, a.road].filter(Boolean).join(' ') || row.display_name || '')
  const query = dedupeKey(address || '')
  let score = 0
  if (query && line.includes(query)) score += 5
  for (const word of query.replace(/^\d+\s*/, '').split(/\s+/).filter(w => w.length >= 3)) {
    if (line.includes(word)) score += 2
  }
  const wanted = dedupeKey(district || '')
  const found = dedupeKey([a.district, a.county, a.suburb].filter(Boolean).join(' '))
  if (wanted && found && found.includes(wanted)) score += 2
  return score
}

/* Resolve coordinates with a graceful fallback chain:
   full address -> district + city -> city. A pin is therefore always placed
   somewhere sensible instead of silently defaulting to an unrelated city. */
export async function geocodeAddress({ address, district, city } = {}, { signal, localOnly = isDemoMode() } = {}) {
  if (localOnly) {
    if (!city) return null
    const [lat, lon] = cityCenters[city] || vietnamCenter
    return { lat, lon, displayName: `Vị trí thành phố mô phỏng · ${city}`, query: city, precision: 'city', source: 'SIMULATED' }
  }
  const attempts = []
  if (address && city) attempts.push([address, district, city, 'Việt Nam'].filter(Boolean).join(', '))
  if (district && city) attempts.push([district, city, 'Việt Nam'].filter(Boolean).join(', '))
  if (city) attempts.push([city, 'Việt Nam'].join(', '))
  for (const query of attempts) {
    try {
      const wantStreet = query === attempts[0]
      const rows = await geoSearch(query, wantStreet ? 5 : 1, signal)
      const candidates = rows.filter(row => sameCityAsQuery(row, city))
      const scored = candidates
        .map(row => ({ row, score: streetScore(row, { address, district }) }))
        .sort((x, y) => y.score - x.score)
      const row = scored[0]?.row
      // For the street-level attempt require evidence the street actually
      // matched; otherwise fall through to district/city precision.
      if (row && (!wantStreet || scored[0].score >= 2)) {
        const precision = wantStreet ? 'address' : query === attempts[1] ? 'district' : 'city'
        return { lat: Number(row.lat), lon: Number(row.lon), displayName: row.display_name, query, precision }
      }
    } catch (error) {
      if (error?.name === 'AbortError') throw error
    }
  }
  return null
}

function streetLineFromOsm(row, fallback) {
  const a = row.address || {}
  const number = a.house_number || ''
  const road = a.road || a.pedestrian || a.footway || a.path || a.residential || a.highway || a.hamlet || ''
  const line = `${number} ${road}`.trim()
  return line || (fallback || '').trim()
}

function localityFromOsm(row) {
  const a = row.address || {}
  return {
    district: cleanPlaceName(a.city_district || a.district || a.county || a.suburb || ''),
    city: cleanPlaceName(a.city || a.town || a.state || a.province || ''),
  }
}

const dedupeKey = value => String(value || '').toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/[\s,]+/g, ' ').trim()

function normalizeOsmRow(row, parts) {
  const locality = localityFromOsm(row)
  const lat = Number(row.lat)
  const lon = Number(row.lon)
  return {
    place_id: `osm-${row.place_id || `${row.lat},${row.lon}`}`,
    display_name: row.display_name,
    address: streetLineFromOsm(row, parts.address),
    district: locality.district || parts.district || '',
    city: locality.city || parts.city || '',
    lat: Number.isFinite(lat) ? lat : null,
    lon: Number.isFinite(lon) ? lon : null,
    source: 'osm',
  }
}

/* Address autocomplete: live OpenStreetMap results first, then helpful local
   fallbacks so the field is never empty when the public geocoder is down.
   Every suggestion carries clean `address`/`district`/`city` fields and (for OSM
   rows) coordinates, so picking one pins the map precisely. */
export async function searchAddressSuggestions({ address, district, city } = {}, { signal, localOnly = isDemoMode() } = {}) {
  if (localOnly) {
    const street = (address || '').trim()
    if (street.length < 3 || !city) return []
    const districtName = district || vietnamLocations[city]?.[0] || ''
    const [lat, lon] = cityCenters[city] || vietnamCenter
    return [{
      place_id: `demo-${dedupeKey(street)}-${dedupeKey(city)}`,
      display_name: [street, districtName, city, 'Việt Nam'].filter(Boolean).join(', '),
      address: street,
      district: districtName,
      city,
      lat,
      lon,
      source: 'demo',
    }]
  }
  const street = (address || '').trim()
  if (street.length < 3 || !city) return []
  const query = [street, district, city, 'Việt Nam'].filter(Boolean).join(', ')
  const results = []
  try {
    const rows = await geoSearch(query, 6, signal)
    rows.forEach(row => results.push(normalizeOsmRow(row, { address: street, district, city })))
  } catch (error) {
    if (error?.name === 'AbortError') throw error
  }
  const fallbackTargets = [
    { display_name: [street, district, city, 'Việt Nam'].filter(Boolean).join(', '), district: district || '', city },
    { display_name: [street, city, 'Việt Nam'].filter(Boolean).join(', '), district: '', city },
  ]
  fallbackTargets.forEach((target, index) => results.push({
    place_id: `local-${index}-${dedupeKey(query)}`,
    display_name: target.display_name,
    address: street,
    district: target.district,
    city: target.city,
    lat: null,
    lon: null,
    source: 'local',
  }))
  const seen = new Set()
  const deduped = results
    .filter(item => item.display_name)
    .filter(item => {
      const key = dedupeKey(item.display_name)
      if (seen.has(key)) return false
      seen.add(key)
      return true
    })
  // Rank live geocoder rows by how well they match the typed street so the
  // correct house is the first option; local fallbacks always stay last.
  const live = deduped
    .filter(item => item.source === 'osm')
    .map(item => ({ item, score: streetScore(item, { address: street, district }) }))
    .sort((a, b) => b.score - a.score)
    .map(entry => entry.item)
  const local = deduped.filter(item => item.source !== 'osm')
  return [...live, ...local].slice(0, 8)
}

/* Turn a chosen suggestion into clean form values. OSM rows already carry
   coordinates; local fallbacks are geocoded so the map pin is never lost. */
export async function resolveSuggestion(item, { signal, localOnly = isDemoMode() } = {}) {
  const base = {
    address: item.address || item.display_name || '',
    district: item.district || '',
    city: item.city || '',
  }
  if (Number.isFinite(item.lat) && Number.isFinite(item.lon)) {
    return { ...base, coords: { lat: item.lat, lon: item.lon, displayName: item.display_name } }
  }
  let coords = null
  try {
    coords = await geocodeAddress(base, { signal, localOnly })
  } catch (error) {
    if (error?.name === 'AbortError') throw error
  }
  return { ...base, coords }
}
