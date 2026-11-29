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

export function mergeProviderLocation(draft, place) {
  const provider = splitDeliveryAddress(place.street_detail ?? place.address, place)
  const city = place.city || draft.city
  const district = place.district ?? draft.district
  const typed = splitDeliveryAddress(draft.address, {
    city, district, ward: draft.ward || provider.ward,
  })
  return {
    address: typed.address || provider.address,
    ward: typed.ward,
    city,
    district,
    latitude: place.latitude,
    longitude: place.longitude,
    location_verification_token: place.location_verification_token || '',
    location_verification_confirmed: false,
  }
}
