import { lazy, Suspense, useEffect, useId, useRef, useState } from 'react'
import { LocateFixed, MapPin, Search } from 'lucide-react'
import { api } from '../services/api'
import { cityCenters, vietnamCenter } from '../data/locations'
import { commercialTermsPublication, commercialTermsVersion, PUBLIC_REGISTRATION_TERMS_VERSION } from '../utils/commercialTerms'
import { formatDeliveryAddress, mergeProviderLocation } from '../utils/deliveryAddress'
import './commercial-location.css'

const PinMap = lazy(() => import('./CommercialPinMap'))
const automaticLookup = commercialTermsVersion(import.meta.env) === PUBLIC_REGISTRATION_TERMS_VERSION &&
  commercialTermsPublication(import.meta.env).approved

export function hasLocationPin(latitude, longitude) {
  return latitude !== '' && longitude !== '' && latitude != null && longitude != null &&
    Math.abs(Number(latitude)) <= 90 && Math.abs(Number(longitude)) <= 180
}

export default function CommercialLocationPicker({
  address, ward, city, district, latitude, longitude, onChangeAddress, onChangeWard, onPickPlace, onPin, disabled, children,
  locationVerificationToken = '', locationVerificationConfirmed = false, onConfirmLocation = () => {},
}) {
  const inputId = useId()
  const [matches, setMatches] = useState([])
  const [busy, setBusy] = useState('')
  const [message, setMessage] = useState('')
  const [mapOpen, setMapOpen] = useState(false)
  const active = useRef(null)
  const searchTimer = useRef(null)
  useEffect(() => () => { active.current?.abort(); window.clearTimeout(searchTimer.current) }, [])
  useEffect(() => {
    active.current?.abort()
    window.clearTimeout(searchTimer.current)
    setMatches([])
    setMessage('')
    setBusy('')
  }, [city, district])

  const cancelLookup = () => {
    active.current?.abort()
    window.clearTimeout(searchTimer.current)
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

  const search = (value = address) => run('search', async signal => {
    const text = formatDeliveryAddress(value, district, city, ward).slice(0, 255)
    const results = await api.searchAddresses(text, signal)
    if (signal.aborted) return
    setMatches(results)
    if (results.length === 0) setMessage('Chưa tìm thấy địa chỉ. Thử tên đường khác hoặc ghim trên bản đồ.')
  })

  const select = refId => run('place', async signal => {
    const place = await api.resolveAddress(refId, signal)
    if (signal.aborted) return
    onPickPlace(mergeProviderLocation({ address, ward, city, district }, place))
    setMapOpen(true)
    setMessage(place.location_verification_token
      ? 'Đã chọn vị trí từ VIETMAP. Kiểm tra ghim và bổ sung số nhà, ngõ hoặc ngách nếu cần.'
      : 'VIETMAP chỉ tìm được khu vực. Hãy đặt ghim tại đúng điểm giao nhận để xác minh vị trí.')
  })

  const reversePin = async (point, signal) => {
    onPin(point)
    setMapOpen(true)
    setMessage('Đang tìm địa chỉ gần vị trí đã chọn…')
    try {
      const result = await api.reverseAddress(point.latitude, point.longitude, signal)
      if (signal.aborted) return
      onPickPlace(mergeProviderLocation({ address, ward, city, district }, result))
      setMessage(result.location_verification_token
        ? 'VIETMAP tìm thấy địa chỉ gần ghim. Hãy kiểm tra địa chỉ và xác nhận ghim bên dưới trước khi lưu.'
        : 'Đã tìm địa chỉ gần ghim nhưng kết quả chưa đủ tin cậy; Admin sẽ rà soát trước khi dùng để giao.')
    } catch (error) {
      if (signal.aborted) return
      setMessage(error.status === 429
        ? 'Đã đạt giới hạn tìm kiếm tạm thời. Địa chỉ và ghim vẫn được giữ; hãy thử lại sau.'
        : 'Chưa lấy được địa chỉ gần ghim. Vị trí vẫn được giữ; bạn có thể nhập địa chỉ hoặc thử lại.')
    }
  }

  const useCurrentPosition = () => run('gps', async signal => {
    if (!navigator.geolocation) {
      setMessage('Trình duyệt chưa hỗ trợ vị trí hiện tại. Hãy ghim trên bản đồ.')
      return
    }
    const result = await new Promise(resolve => navigator.geolocation.getCurrentPosition(
      position => resolve({ position }),
      error => resolve({ error }),
      { enableHighAccuracy: true, timeout: 9000, maximumAge: 0 },
    ))
    if (signal.aborted) return
    if (result.error) {
      setMessage(result.error.code === 1
        ? 'Bạn chưa cấp quyền vị trí. Hãy chọn điểm trên bản đồ.'
        : 'Chưa lấy được vị trí hiện tại. Hãy thử lại hoặc chọn điểm trên bản đồ.')
      return
    }
    const point = {
      latitude: Number(result.position.coords.latitude.toFixed(7)),
      longitude: Number(result.position.coords.longitude.toFixed(7)),
    }
    await reversePin(point, signal)
  })

  const selectPin = point => run('reverse', signal => reversePin(point, signal))
  const changeWard = event => { cancelLookup(); onChangeWard(event.target.value) }

  const pin = hasLocationPin(latitude, longitude) ? [Number(latitude), Number(longitude)] : null
  const region = cityCenters[city] || vietnamCenter
  const searchable = (address || '').trim().length >= 5

  return <div className="commercialLocation">
    <label htmlFor={inputId}>Địa chỉ chi tiết</label>
    <div className="commercialLocationSearch">
      <input id={inputId} autoComplete="street-address" maxLength={255} minLength={5} required
        disabled={disabled} value={address || ''} placeholder="Ví dụ: 48 Ngọc Trục, ngõ 12"
        onChange={event => {
          const value = event.target.value
          cancelLookup()
          onChangeAddress(value)
          if (automaticLookup && value.trim().length >= 5) {
            searchTimer.current = window.setTimeout(() => search(value), 800)
          }
        }}
        onKeyDown={event => {
          if (event.key !== 'Enter') return
          event.preventDefault()
          if (searchable && !busy && !disabled) search()
        }}/>
      <button className="secondary" type="button" disabled={disabled || !searchable || Boolean(busy)} onClick={() => search()}>
        <Search size={16}/>{busy === 'search' ? 'Đang tìm…' : 'Tìm địa chỉ'}
      </button>
    </div>
    {onChangeWard && <div className="commercialLocationWard">
      <label htmlFor={`${inputId}-ward`}>Phường / xã</label>
      <input id={`${inputId}-ward`} maxLength={100} disabled={disabled} value={ward || ''}
        placeholder="Ví dụ: phường Đại Mỗ" onChange={changeWard}/>
    </div>}
    {matches.length > 0 && <ul className="commercialLocationResults" aria-label="Địa chỉ gợi ý">
      {matches.map(item => <li key={item.ref_id}>
        <button type="button" disabled={disabled || Boolean(busy)} onClick={() => select(item.ref_id)}><MapPin size={16}/>{item.label}</button>
      </li>)}
    </ul>}
    <small className="commercialLocationStatus">{automaticLookup ? 'Khi bạn nhập địa chỉ' : 'Khi bạn chọn Tìm địa chỉ'}, VIETMAP dùng nội dung địa chỉ để đưa ra gợi ý. Nhập tên và điện thoại ở các ô riêng.</small>
    {address?.trim() && city && <small className="commercialLocationStatus">
      Địa chỉ giao nhận: <b>{formatDeliveryAddress(address, district, city, ward)}</b>
    </small>}
    <div className="commercialLocationActions">
      <button className="secondary" type="button" aria-expanded={mapOpen} disabled={disabled} onClick={() => setMapOpen(current => !current)}>
        <MapPin size={16}/>{mapOpen ? 'Đóng bản đồ' : pin ? 'Xem vị trí trên bản đồ' : 'Chọn vị trí trên bản đồ'}
      </button>
      <button className="secondary" type="button" disabled={disabled || Boolean(busy)} onClick={useCurrentPosition}>
        <LocateFixed size={16}/>{busy === 'gps' ? 'Đang lấy vị trí…' : 'Dùng vị trí hiện tại'}
      </button>
      {pin && !locationVerificationToken && <button className="secondary" type="button"
        disabled={disabled || Boolean(busy)}
        onClick={() => selectPin({ latitude: pin[0], longitude: pin[1] })}>Xác minh ghim hiện tại</button>}
    </div>
    <div className="commercialLocationStatus" role="status">
    {message || (busy === 'place' ? 'Đang xác định vị trí…' : pin
        ? 'Đã ghim vị trí. Bạn có thể sửa địa chỉ chi tiết và kiểm tra lại ghim trước khi lưu.'
        : 'Tìm địa chỉ hoặc ghim chính xác điểm giao nhận.')}
    </div>
    {locationVerificationToken && <label className="commercialLocationConfirm">
      <input type="checkbox" checked={Boolean(locationVerificationConfirmed)} disabled={disabled}
        onChange={event => onConfirmLocation(event.target.checked)}/>
      <span>Tôi đã kiểm tra bản đồ và xác nhận ghim này đúng điểm nhận/giao hàng.</span>
    </label>}
    {children}
    {mapOpen && <Suspense fallback={<small role="status">Đang tải bản đồ…</small>}>
      <PinMap key={city || ''} pin={pin} center={region} zoom={cityCenters[city] ? 13 : 5}
        disabled={disabled} onPin={selectPin}/>
    </Suspense>}
  </div>
}
