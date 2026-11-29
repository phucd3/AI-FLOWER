import { lazy, Suspense, useEffect, useId, useRef, useState } from 'react'
import { LocateFixed, MapPin, Search } from 'lucide-react'
import { api } from '../services/api'
import { cityCenters, vietnamCenter } from '../data/locations'
import './commercial-location.css'

const PinMap = lazy(() => import('./CommercialPinMap'))

export function hasLocationPin(latitude, longitude) {
  return latitude !== '' && longitude !== '' && latitude != null && longitude != null &&
    Number.isFinite(Number(latitude)) && Number.isFinite(Number(longitude))
}

export default function CommercialLocationPicker({
  address, city, district, latitude, longitude, onChangeAddress, onPickPlace, onPin, disabled,
}) {
  const inputId = useId()
  const [matches, setMatches] = useState([])
  const [busy, setBusy] = useState('')
  const [message, setMessage] = useState('')
  const [mapOpen, setMapOpen] = useState(false)
  const active = useRef(null)
  useEffect(() => () => active.current?.abort(), [])
  useEffect(() => {
    active.current?.abort()
    setMatches([])
    setMessage('')
    setBusy('')
  }, [city, district])

  const cancelLookup = () => {
    active.current?.abort()
    setMatches([])
    setMessage('')
    setBusy('')
  }

  const run = async (kind, operation) => {
    cancelLookup()
    const controller = new AbortController()
    active.current = controller
    setBusy(kind)
    try {
      await operation(controller.signal)
    } catch (error) {
      if (!controller.signal.aborted) {
        setMessage(error.status === 429
          ? 'Bạn đã tìm nhiều lần. Hãy thử lại sau hoặc ghim trực tiếp trên bản đồ.'
          : 'Không xác định được địa chỉ lúc này. Bạn có thể ghim trực tiếp trên bản đồ.')
      }
    } finally {
      if (!controller.signal.aborted) setBusy('')
    }
  }

  const search = () => run('search', async signal => {
    const text = [address, district, city].map(part => part?.trim()).filter(Boolean).join(', ').slice(0, 255)
    const results = await api.searchAddresses(text, signal)
    if (signal.aborted) return
    setMatches(results)
    if (results.length === 0) setMessage('Chưa tìm thấy địa chỉ. Thử tên đường khác hoặc ghim trên bản đồ.')
  })

  const select = refId => run('place', async signal => {
    const place = await api.resolveAddress(refId, signal)
    if (signal.aborted) return
    onPickPlace(place)
    setMapOpen(true)
  })

  const useCurrentPosition = () => run('gps', signal => new Promise(resolve => {
    if (!navigator.geolocation) {
      setMessage('Trình duyệt chưa hỗ trợ vị trí hiện tại. Hãy ghim trên bản đồ.')
      resolve()
      return
    }
    navigator.geolocation.getCurrentPosition(position => {
      if (!signal.aborted) {
        onPin({
          latitude: Number(position.coords.latitude.toFixed(7)),
          longitude: Number(position.coords.longitude.toFixed(7)),
        })
        setMapOpen(true)
        setMessage('Đã ghim vị trí hiện tại. Kiểm tra ghim có đúng cổng hoặc lối vào.')
      }
      resolve()
    }, error => {
      if (!signal.aborted) {
        setMessage(error.code === 1
          ? 'Bạn chưa cấp quyền vị trí. Hãy chọn điểm trên bản đồ.'
          : 'Chưa lấy được vị trí hiện tại. Hãy thử lại hoặc chọn điểm trên bản đồ.')
      }
      resolve()
    }, { enableHighAccuracy: true, timeout: 9000, maximumAge: 0 })
  }))

  const pin = hasLocationPin(latitude, longitude) ? [Number(latitude), Number(longitude)] : null
  const region = cityCenters[city] || vietnamCenter
  const searchable = (address || '').trim().length >= 5

  return <div className="commercialLocation">
    <label htmlFor={inputId}>Địa chỉ chi tiết</label>
    <div className="commercialLocationSearch">
      <input id={inputId} autoComplete="street-address" maxLength={255} minLength={5} required
        disabled={disabled} value={address || ''} placeholder="Số nhà, tên đường và phường/xã"
        onChange={event => { cancelLookup(); onChangeAddress(event.target.value) }}
        onKeyDown={event => {
          if (event.key !== 'Enter') return
          event.preventDefault()
          if (searchable && !busy && !disabled) search()
        }}/>
      <button className="secondary" type="button" disabled={disabled || !searchable || Boolean(busy)} onClick={search}>
        <Search size={16}/>{busy === 'search' ? 'Đang tìm…' : 'Tìm địa chỉ'}
      </button>
    </div>
    {matches.length > 0 && <ul className="commercialLocationResults" aria-label="Địa chỉ gợi ý">
      {matches.map(item => <li key={item.ref_id}>
        <button type="button" disabled={disabled || Boolean(busy)} onClick={() => select(item.ref_id)}><MapPin size={16}/>{item.label}</button>
      </li>)}
    </ul>}
    <small className="commercialLocationStatus">Tìm kiếm chỉ gửi địa chỉ đến VIETMAP. Nhập tên và điện thoại ở các ô riêng.</small>
    <div className="commercialLocationActions">
      <button className="secondary" type="button" aria-expanded={mapOpen} disabled={disabled} onClick={() => setMapOpen(current => !current)}>
        <MapPin size={16}/>{mapOpen ? 'Đóng bản đồ' : pin ? 'Xem vị trí trên bản đồ' : 'Chọn vị trí trên bản đồ'}
      </button>
      <button className="secondary" type="button" disabled={disabled || Boolean(busy)} onClick={useCurrentPosition}>
        <LocateFixed size={16}/>{busy === 'gps' ? 'Đang lấy vị trí…' : 'Dùng vị trí hiện tại'}
      </button>
    </div>
    <div className="commercialLocationStatus" role="status">
      {message || (busy === 'place' ? 'Đang xác định vị trí…' : pin
        ? 'Đã ghim vị trí. Sau khi lưu, điểm mới hoặc đã chỉnh sửa cần Admin xác minh.'
        : 'Tìm địa chỉ hoặc ghim chính xác điểm giao nhận.')}
    </div>
    {mapOpen && <Suspense fallback={<small role="status">Đang tải bản đồ…</small>}>
      <PinMap key={city || ''} pin={pin} center={region} zoom={cityCenters[city] ? 13 : 5}
        disabled={disabled} onPin={point => { cancelLookup(); onPin(point) }}/>
    </Suspense>}
  </div>
}
