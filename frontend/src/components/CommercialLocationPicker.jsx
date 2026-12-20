import { lazy, Suspense, useEffect, useId, useRef, useState } from 'react'
import { LocateFixed, MapPin, Search } from 'lucide-react'
import { api } from '../services/api'
import { cityCenters, vietnamCenter } from '../data/locations'
import { commercialTermsPublication, commercialTermsVersion, PUBLIC_REGISTRATION_TERMS_VERSION } from '../utils/commercialTerms'
import { deliveryAddressForStorage, formatDeliveryAddress, hasLocationPin, locationSearchMatches, mergeProviderLocation } from '../utils/deliveryAddress'
import './commercial-location.css'

const PinMap = lazy(() => import('./CommercialPinMap'))
const automaticLookup = commercialTermsVersion(import.meta.env) === PUBLIC_REGISTRATION_TERMS_VERSION &&
  commercialTermsPublication(import.meta.env).approved

export { hasLocationPin } from '../utils/deliveryAddress'

export default function CommercialLocationPicker({
  address, ward, city, district, latitude, longitude, onChangeAddress, onChangeWard, onPickPlace, onPin, disabled, children,
  locationVerificationToken = '', locationVerificationConfirmed = false, onConfirmLocation = () => {},
  locationVerificationSource = '', onInvalidateLocation = () => {}, ownerConfirmationAllowed = false, confirmOnSave = false,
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
  }, [city, district, disabled])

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
      if (active.current === controller && !controller.signal.aborted) {
        setMessage(error.status === 429
          ? 'Bạn đã tìm nhiều lần. Hãy thử lại sau hoặc ghim trực tiếp trên bản đồ.'
          : kind === 'confirm' && [409, 422].includes(error.status)
          ? 'Chưa xác nhận được vị trí. Hãy kiểm tra địa chỉ và ghim rồi xác nhận lại.'
          : kind === 'confirm'
          ? 'Chưa xác nhận được vị trí lúc này. Địa chỉ và ghim vẫn được giữ; hãy thử lại sau.'
          : 'Không xác định được địa chỉ lúc này. Bạn có thể ghim trực tiếp trên bản đồ.')
      }
    } finally {
      if (active.current === controller && !controller.signal.aborted) {
        active.current = null
        setBusy('')
      }
    }
  }

  const search = (value = address) => run('search', async signal => {
    const text = formatDeliveryAddress(value, district, city, ward).slice(0, 255)
    const results = locationSearchMatches(await api.searchAddresses(text, signal))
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
    if (!hasLocationPin(point?.latitude, point?.longitude)) {
      setMessage('Điểm đã chọn chưa có tọa độ hợp lệ. Hãy chọn lại trên bản đồ.')
      return
    }
    onPin(point)
    setMapOpen(true)
    setMessage('Đang tìm địa chỉ gần vị trí đã chọn…')
    try {
      const result = await api.reverseAddress(point.latitude, point.longitude, signal)
      if (signal.aborted) return
      onPickPlace(mergeProviderLocation({ address, ward, city, district }, result, { preferProvider: true }))
      setMessage(result.location_verification_token
        ? 'VIETMAP tìm thấy địa chỉ gần ghim. Hãy kiểm tra địa chỉ và xác nhận ghim bên dưới trước khi lưu.'
        : 'Đã tìm địa chỉ gần ghim. Kiểm tra địa chỉ và tự xác nhận vị trí trước khi lưu.')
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
    const coords = result.position?.coords
    if (!hasLocationPin(coords?.latitude, coords?.longitude)) {
      setMessage('Thiết bị chưa trả về tọa độ hợp lệ. Hãy thử lại hoặc chọn điểm trên bản đồ.')
      return
    }
    const point = {
      latitude: Number(Number(coords.latitude).toFixed(7)),
      longitude: Number(Number(coords.longitude).toFixed(7)),
    }
    await reversePin(point, signal)
  })

  const selectPin = point => run('reverse', signal => reversePin(point, signal))
  const changeWard = event => { cancelLookup(); onInvalidateLocation(); onChangeWard(event.target.value) }

  const pin = hasLocationPin(latitude, longitude) ? [Number(latitude), Number(longitude)] : null
  const region = cityCenters[city] || vietnamCenter
  const searchable = (address || '').trim().length >= 5
  const ownerConfirmable = pin && searchable && Boolean(city?.trim())
  const confirmOwnerLocation = () => run('confirm', async signal => {
    if (!ownerConfirmationAllowed || !ownerConfirmable || !locationVerificationConfirmed) return
    const result = await api.locationOwnerConfirmation({
      address: deliveryAddressForStorage({ address, ward, city, district }), city, district: district || '',
      latitude: pin[0], longitude: pin[1], confirmed: true,
    }, signal)
    if (signal.aborted) return
    const place = mergeProviderLocation({ address, ward, city, district }, result)
    if (!place.location_verification_token || result.verification_source !== 'OWNER_CONFIRMED') {
      throw new TypeError('Invalid owner location proof')
    }
    onPickPlace(place)
    onConfirmLocation(true)
    setMessage('Nguồn xác nhận vị trí: chính bạn. Hệ thống vẫn kiểm tra địa chỉ, tọa độ và khả năng giao hàng khi lưu.')
  })

  return <div className="commercialLocation">
    <label htmlFor={inputId}>Địa chỉ chi tiết</label>
    <div className="commercialLocationSearch">
      <input id={inputId} autoComplete="street-address" maxLength={255} minLength={5} required
        disabled={disabled} value={address || ''} placeholder="Ví dụ: 48 Ngọc Trục, ngõ 12"
        onChange={event => {
          const value = event.target.value
          cancelLookup()
          onInvalidateLocation()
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
    {pin && !confirmOnSave && <label className="commercialLocationConfirm check-card" htmlFor={`${inputId}-confirm`}>
      <input id={`${inputId}-confirm`} type="checkbox" checked={Boolean(locationVerificationConfirmed)} disabled={disabled || Boolean(busy)}
        onChange={event => onConfirmLocation(event.target.checked)}/>
      <span>Tôi đã kiểm tra bản đồ và xác nhận ghim này đúng điểm nhận/giao hàng.</span>
    </label>}
    {pin && !locationVerificationToken && !confirmOnSave && <div className="commercialLocationOwnerConfirm">
      <p>{!ownerConfirmationAllowed && <strong>Môi trường hiện tại chưa mở xác nhận vị trí tự phục vụ. </strong>}Đọc lại địa chỉ, kiểm tra ghim rồi xác nhận vị trí của bạn. Địa chỉ có rủi ro vẫn có thể cần được rà soát.</p>
      <button className="secondary" type="button" disabled={disabled || !ownerConfirmationAllowed || Boolean(busy) || !ownerConfirmable || !locationVerificationConfirmed}
        onClick={confirmOwnerLocation}>{busy === 'confirm' ? 'Đang xác nhận…' : 'Xác nhận vị trí của tôi'}</button>
    </div>}
    {locationVerificationToken && locationVerificationSource === 'OWNER_CONFIRMED' &&
      <small className="commercialLocationStatus">Vị trí do chủ địa chỉ tự xác nhận.</small>}
    {children}
    {mapOpen && <Suspense fallback={<small role="status">Đang tải bản đồ…</small>}>
      <PinMap key={city || ''} pin={pin} center={region} zoom={cityCenters[city] ? 13 : 5}
        disabled={disabled} onPin={selectPin}/>
    </Suspense>}
  </div>
}
