const split = value => (value || '').split(',').map(part => part.trim().replace(/\s+/g, ' ')).filter(Boolean)
const regionPrefix = /^(?:thành phố|tỉnh|quận|huyện|thị xã|phường|xã|thị trấn|đặc khu)\s+/iu
const wardPrefix = /^(?:phường|xã|thị trấn|đặc khu)\s+/iu
const key = value => (value || '').trim().replace(regionPrefix, '').toLocaleLowerCase('vi')
  .normalize('NFD').replace(/\p{M}/gu, '').replace(/đ/g, 'd')
const wardLabel = value => {
  const name = value?.trim()
  if (!name) return ''
  return wardPrefix.test(name) ? name.replace(wardPrefix, prefix => prefix.toLocaleLowerCase('vi')) : `phường ${name}`
}

function unique(parts) {
  const seen = new Set()
  return parts.filter(part => {
    const normalized = key(part)
    if (!normalized || seen.has(normalized)) return false
    seen.add(normalized)
    return true
  })
}

export function splitDeliveryAddress(address, { city, district, ward } = {}) {
  const parts = split(address)
  const typedWard = parts.find(part => wardPrefix.test(part) && key(part) !== key(city) && key(part) !== key(district))
  const selectedWard = wardLabel(typedWard || ward)
  const regions = new Set([city, district, selectedWard].filter(Boolean).map(key))
  const detail = unique(parts.filter(part => !regions.has(key(part)))).join(', ')
  return { address: detail, ward: selectedWard }
}

export function deliveryAddressForStorage({ address, city, district, ward }) {
  const draft = splitDeliveryAddress(address, { city, district, ward })
  return [draft.address, draft.ward].filter(Boolean).join(', ')
}

export function formatDeliveryAddress(address, district, city, ward) {
  const draft = splitDeliveryAddress(address, { district, city, ward })
  return [draft.address, draft.ward || district?.trim(), city?.trim().replace(/^(?:thành phố|tỉnh)\s+/iu, '')].filter(Boolean).join(', ')
}

export function deliveryAddressDraft(location) {
  return { ...location, ...splitDeliveryAddress(location.address, location) }
}

const providerText = value => {
  if (value == null) return ''
  if (typeof value !== 'string') throw new TypeError('Invalid location response')
  return value.trim()
}

const coordinate = value => typeof value === 'number' ? value
  : typeof value === 'string' && /^[-+]?(?:\d+(?:\.\d*)?|\.\d+)$/u.test(value.trim()) ? Number(value) : NaN

export function hasLocationPin(latitude, longitude) {
  const lat = coordinate(latitude), lon = coordinate(longitude)
  return Number.isFinite(lat) && Number.isFinite(lon) && Math.abs(lat) <= 90 && Math.abs(lon) <= 180
}

export const DEVICE_LOCATION_OPTIONS = Object.freeze({ enableHighAccuracy: true, timeout: 12000, maximumAge: 0 })
const DEVICE_LOCATION_MAX_AGE_MS = 15000
const DEVICE_LOCATION_MAX_FUTURE_MS = 2000
const DEVICE_LOCATION_ACCURACY_METRES = 100

const pinCoordinate = value => Number(coordinate(value).toFixed(7))

export function sameDeliveryPin(first, second) {
  return hasLocationPin(first?.latitude, first?.longitude) && hasLocationPin(second?.latitude, second?.longitude) &&
    pinCoordinate(first.latitude) === pinCoordinate(second.latitude) &&
    pinCoordinate(first.longitude) === pinCoordinate(second.longitude)
}

export function verifiedDeliveryAddressMatches(saved, draft) {
  return saved?.routing_verified === true && sameDeliveryPin(saved, draft) &&
    (saved.city || '') === (draft.city || '') && (saved.district || '') === (draft.district || '') &&
    deliveryAddressForStorage(saved) === deliveryAddressForStorage(draft)
}

export function deviceDeliveryLocation(position, now = Date.now()) {
  const { latitude, longitude, accuracy } = position?.coords || {}
  const timestamp = position?.timestamp
  if (!hasLocationPin(latitude, longitude)) return { status: 'invalid' }
  if (!Number.isFinite(timestamp) || now - timestamp > DEVICE_LOCATION_MAX_AGE_MS || timestamp - now > DEVICE_LOCATION_MAX_FUTURE_MS) {
    return { status: 'stale' }
  }
  const validAccuracy = Number.isFinite(accuracy) && accuracy > 0
  return {
    status: validAccuracy && accuracy <= DEVICE_LOCATION_ACCURACY_METRES ? 'ready' : 'imprecise',
    point: { latitude: pinCoordinate(latitude), longitude: pinCoordinate(longitude) },
    accuracy: validAccuracy ? Math.ceil(accuracy) : null,
  }
}

export function reverseDeliveryLocation(draft, point, response, { keepManuallyEditedDetail = false } = {}) {
  if (!sameDeliveryPin(point, response)) return null
  const next = mergeProviderLocation(draft, response, { preferProvider: true })
  const enteredDetail = keepManuallyEditedDetail && !next.address ? splitDeliveryAddress(draft.address, draft).address : ''
  return { ...next, address: next.address || enteredDetail, latitude: point.latitude, longitude: point.longitude }
}

export function locationSearchMatches(results) {
  if (!Array.isArray(results)) throw new TypeError('Invalid location search response')
  const seen = new Set()
  return results.map(item => {
    if (!item || typeof item !== 'object' || Array.isArray(item)) throw new TypeError('Invalid location search result')
    const ref_id = providerText(item.ref_id), label = providerText(item.label)
    if (!ref_id || !label) throw new TypeError('Invalid location search result')
    if (seen.has(ref_id)) return null
    seen.add(ref_id)
    return { ref_id, label }
  }).filter(Boolean)
}

export function mergeProviderLocation(draft, place, { preferProvider = false } = {}) {
  if (!place || typeof place !== 'object' || Array.isArray(place) || !hasLocationPin(place.latitude, place.longitude)) {
    throw new TypeError('Invalid location coordinates')
  }
  const normalized = {
    address: providerText(place.street_detail ?? place.address),
    ward: providerText(place.ward), city: providerText(place.city), district: providerText(place.district),
  }
  const provider = splitDeliveryAddress(normalized.address, normalized)
  const city = normalized.city || draft.city
  const district = place.district == null ? draft.district : normalized.district
  const regionChanged = key(city) !== key(draft.city) || key(district) !== key(draft.district)
  const typed = splitDeliveryAddress(draft.address, {
    city: draft.city, district: draft.district, ward: draft.ward,
  })
  const ward = preferProvider || regionChanged ? provider.ward : typed.ward || provider.ward
  const typedStreet = splitDeliveryAddress(typed.address, { ward }).address
  return {
    // Reverse lookup describes a newly selected point. An old street/ward must
    // not survive it, even when the provider only returns an area. The user can
    // then enter missing house/lane detail explicitly. Search selections retain
    // the manually typed detail, including ward-only autocomplete results.
    address: preferProvider ? provider.address : typedStreet || provider.address,
    ward,
    city,
    district,
    latitude: Number(place.latitude),
    longitude: Number(place.longitude),
    location_verification_token: providerText(place.location_verification_token),
    location_verification_source: providerText(place.verification_source ?? place.location_verification_source),
    location_verification_confirmed: false,
  }
}
