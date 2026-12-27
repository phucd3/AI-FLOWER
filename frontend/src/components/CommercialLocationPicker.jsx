import { lazy, Suspense, useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import { LocateFixed, MapPin, Search } from 'lucide-react'
import { api } from '../services/api'
import { cityCenters, vietnamCenter } from '../data/locations'
import { commercialTermsPublication, commercialTermsVersion, PUBLIC_REGISTRATION_TERMS_VERSION } from '../utils/commercialTerms'
import { deliveryAddressForStorage, DEVICE_LOCATION_OPTIONS, deviceDeliveryLocation, formatDeliveryAddress, hasLocationPin,
  locationSearchMatches, mergeProviderLocation, reverseDeliveryLocation, sameDeliveryPin } from '../utils/deliveryAddress'
import './commercial-location.css'

const PinMap = lazy(() => import('./CommercialPinMap'))
const automaticLookup = commercialTermsVersion(import.meta.env) === PUBLIC_REGISTRATION_TERMS_VERSION &&
  commercialTermsPublication(import.meta.env).approved
const noop = () => {}
const deviceErrors = {
  1: 'Bạn chưa cấp quyền vị trí. Hãy cấp quyền trong trình duyệt hoặc chọn điểm trên bản đồ.',
  2: 'Thiết bị không xác định được vị trí lúc này. Hãy thử lại hoặc chọn điểm trên bản đồ.',
  3: 'Đã hết thời gian chờ vị trí. Hãy thử lại ở nơi thoáng hoặc chọn điểm trên bản đồ.',
}

function getDevicePosition(signal) {
  return new Promise(resolve => {
    const abort = () => resolve({})
    const finish = value => {
      signal.removeEventListener('abort', abort)
      resolve(value)
    }
    signal.addEventListener('abort', abort, { once: true })
    navigator.geolocation.getCurrentPosition(position => finish({ position }), error => finish({ error }), DEVICE_LOCATION_OPTIONS)
  })
}

export { hasLocationPin } from '../utils/deliveryAddress'

export default function CommercialLocationPicker({
  address, ward, city, district, latitude, longitude, onChangeAddress, onChangeWard, onPickPlace, onPin, disabled, children,
  locationVerificationToken = '', locationVerificationConfirmed = false, onConfirmLocation = () => {},
  locationVerificationSource = '', onInvalidateLocation = noop, ownerConfirmationAllowed = false, confirmOnSave = false,
  onInteraction = noop, onLookupPending = noop, savedLocationVerified = false,
}) {
  const inputId = useId()
  const [matches, setMatches] = useState([])
  const [busy, setBusy] = useState('')
  const [message, setMessage] = useState('')
  const [mapOpen, setMapOpen] = useState(false)
  const [unsynced, setUnsynced] = useState(false)
  const [deviceReading, setDeviceReading] = useState(null)
  const [focusPin, setFocusPin] = useState(0)
  const active = useRef(null)
  const streetEdited = useRef(false)
  const searchTimer = useRef(null)
  const regionKey = JSON.stringify([city, district])
  const previousRegion = useRef(regionKey)
  const appliedRegion = useRef(null)
  useEffect(() => () => {
    active.current?.abort()
    window.clearTimeout(searchTimer.current)
    onLookupPending(false)
  }, [onLookupPending])
  useLayoutEffect(() => {
    const changed = previousRegion.current !== regionKey
    previousRegion.current = regionKey
    const applied = appliedRegion.current === regionKey
    appliedRegion.current = null
    if (!disabled && (!changed || applied)) return
    active.current?.abort()
    active.current = null
    window.clearTimeout(searchTimer.current)
    setBusy('')
    onLookupPending(false)
    if (changed && !applied) {
      setMatches([])
      setMessage('')
      setDeviceReading(null)
      streetEdited.current = false
      setUnsynced(true)
    }
  }, [regionKey, disabled, onLookupPending])

  const cancelLookup = () => {
    active.current?.abort()
    active.current = null
    window.clearTimeout(searchTimer.current)
    setMatches([])
    setMessage('')
    setBusy('')
    onLookupPending(false)
  }

  const run = async (kind, operation) => {
    cancelLookup()
    const controller = new AbortController()
    active.current = controller
    setBusy(kind)
    onInteraction()
    onLookupPending(true)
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
        onLookupPending(false)
      }
    }
  }

  const acceptPlace = place => {
    appliedRegion.current = JSON.stringify([place.city, place.district])
    onPickPlace(place)
    setUnsynced(false)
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
    acceptPlace(mergeProviderLocation({ address, ward, city, district }, place))
    setDeviceReading(null)
    streetEdited.current = false
    setMapOpen(true)
    setFocusPin(value => value + 1)
    setMessage(place.location_verification_token
      ? 'Đã chọn vị trí từ VIETMAP. Kiểm tra ghim và bổ sung số nhà, ngõ hoặc ngách nếu cần.'
      : 'VIETMAP chỉ tìm được khu vực. Hãy đặt ghim tại đúng điểm giao nhận để xác minh vị trí.')
  })

  const updatePin = point => {
    setUnsynced(true)
    onPin(point)
    setMapOpen(true)
    setFocusPin(value => value + 1)
  }

  const reversePin = async (point, signal, keepManuallyEditedDetail = false) => {
    if (!hasLocationPin(point?.latitude, point?.longitude)) {
      setMessage('Điểm đã chọn chưa có tọa độ hợp lệ. Hãy chọn lại trên bản đồ.')
      return
    }
    updatePin(point)
    setMessage('Đang tìm địa chỉ gần vị trí đã chọn…')
    try {
      const result = await api.reverseAddress(point.latitude, point.longitude, signal)
      if (signal.aborted) return
      const next = reverseDeliveryLocation({ address, ward, city, district }, point, result, { keepManuallyEditedDetail })
      if (!next) {
        setMessage('Kết quả địa chỉ không khớp tọa độ đã chọn. Ghim được giữ, địa chỉ chưa đồng bộ.')
        return
      }
      acceptPlace(next)
      setMessage(result.location_verification_token
        ? 'VIETMAP tìm thấy địa chỉ gần ghim. Hãy kiểm tra địa chỉ và xác nhận ghim bên dưới trước khi lưu.'
        : 'Đã tìm địa chỉ gần ghim. Địa chỉ vẫn chưa xác minh; hãy kiểm tra ghim và thông tin giao hàng.')
    } catch (error) {
      if (signal.aborted) return
      setMessage(error.status === 429
        ? 'Đã đạt giới hạn tìm kiếm. Ghim được giữ, địa chỉ chưa đồng bộ. Hãy thử lại sau.'
        : error.status === 403
          ? 'Điểm này nằm ngoài phạm vi tra cứu được phép. Ghim được giữ, địa chỉ chưa đồng bộ.'
          : 'Chưa tra được địa chỉ gần ghim. Ghim được giữ, địa chỉ chưa đồng bộ. Bạn có thể nhập địa chỉ hoặc thử lại.')
    }
  }

  const useCurrentPosition = () => run('gps', async signal => {
    if (!window.isSecureContext) {
      setMessage('Tính năng vị trí cần kết nối bảo mật HTTPS. Bạn có thể chọn điểm trên bản đồ.')
      return
    }
    if (!navigator.geolocation) {
      setMessage('Trình duyệt chưa hỗ trợ vị trí hiện tại. Hãy ghim trên bản đồ.')
      return
    }
    const result = await getDevicePosition(signal)
    if (signal.aborted) return
    if (result.error) {
      setMessage(deviceErrors[result.error.code] || 'Chưa lấy được vị trí hiện tại. Hãy chọn điểm trên bản đồ.')
      return
    }
    const reading = deviceDeliveryLocation(result.position)
    if (reading.status === 'invalid') {
      setMessage('Thiết bị chưa trả về tọa độ hợp lệ. Hãy thử lại hoặc chọn điểm trên bản đồ.')
      return
    }
    if (reading.status === 'stale') {
      setMessage('Thiết bị trả về vị trí cũ hoặc chưa rõ thời điểm. Hãy thử lại hoặc chọn điểm trên bản đồ.')
      return
    }
    setDeviceReading(reading)
    streetEdited.current = false
    if (reading.status === 'imprecise') {
      updatePin(reading.point)
      setMessage('Độ chính xác thiết bị chưa đủ để tra địa chỉ. Hãy chạm hoặc kéo ghim đến đúng điểm giao.')
      return
    }
    await reversePin(reading.point, signal)
  })

  const selectPin = point => run('reverse', signal => {
    setDeviceReading(null)
    streetEdited.current = false
    return reversePin(point, signal)
  })
  const invalidateAddress = () => {
    cancelLookup()
    onInvalidateLocation()
    setUnsynced(true)
  }
  const changeWard = event => { invalidateAddress(); onChangeWard(event.target.value) }

  const pin = hasLocationPin(latitude, longitude) ? [Number(latitude), Number(longitude)] : null
  const region = cityCenters[city] || vietnamCenter
  const searchable = (address || '').trim().length >= 5
  const imprecisePin = deviceReading?.status === 'imprecise' && sameDeliveryPin(deviceReading.point, { latitude, longitude })
  const ownerConfirmable = pin && !imprecisePin && searchable && Boolean(city?.trim())
  const confirmOwnerLocation = () => run('confirm', async signal => {
    if (!ownerConfirmationAllowed || !ownerConfirmable || !locationVerificationConfirmed) return
    const result = await api.locationOwnerConfirmation({
      address: deliveryAddressForStorage({ address, ward, city, district }), city, district: district || '',
      latitude: pin[0], longitude: pin[1], confirmed: true,
    }, signal)
    if (signal.aborted) return
    const place = mergeProviderLocation({ address, ward, city, district }, result)
    if (!sameDeliveryPin({ latitude, longitude }, place) || !place.location_verification_token || result.verification_source !== 'OWNER_CONFIRMED') {
      throw new TypeError('Invalid owner location proof')
    }
    acceptPlace(place)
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
          invalidateAddress()
          streetEdited.current = true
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
      {unsynced && pin && !savedLocationVerified ? 'Địa chỉ chưa đồng bộ với ghim' : 'Địa chỉ giao nhận'}: <b>{formatDeliveryAddress(address, district, city, ward)}</b>
    </small>}
    <div className="commercialLocationActions">
      <button className="secondary" type="button" aria-expanded={mapOpen} disabled={disabled} onClick={() => setMapOpen(current => !current)}>
        <MapPin size={16}/>{mapOpen ? 'Đóng bản đồ' : pin ? 'Xem vị trí trên bản đồ' : 'Chọn vị trí trên bản đồ'}
      </button>
      <button className="secondary" type="button" disabled={disabled || Boolean(busy)} onClick={useCurrentPosition}>
        <LocateFixed size={16}/>{busy === 'gps' ? 'Đang lấy vị trí…' : 'Dùng vị trí hiện tại'}
      </button>
      {pin && !locationVerificationToken && !savedLocationVerified && <button className="secondary" type="button"
        disabled={disabled || Boolean(busy) || imprecisePin}
        onClick={() => run('reverse', signal => reversePin({ latitude: pin[0], longitude: pin[1] }, signal, streetEdited.current))}>Tra địa chỉ từ ghim</button>}
    </div>
    {pin && deviceReading && sameDeliveryPin(deviceReading.point, { latitude, longitude }) && <small className="commercialLocationStatus">
      Tọa độ thiết bị {pin[0]}, {pin[1]}. {deviceReading.accuracy == null ? 'Thiết bị không cung cấp độ chính xác.' : `Sai số ước tính ±${deviceReading.accuracy} m.`}
    </small>}
    <div className="commercialLocationStatus" role="status">
    {message || (busy === 'place' ? 'Đang xác định vị trí…' : pin
        ? 'Đã ghim vị trí. Bạn có thể sửa địa chỉ chi tiết và kiểm tra lại ghim trước khi lưu.'
        : 'Tìm địa chỉ hoặc ghim chính xác điểm giao nhận.')}
    </div>
    {pin && !savedLocationVerified && !confirmOnSave && <label className="commercialLocationConfirm check-card" htmlFor={`${inputId}-confirm`}>
      <input id={`${inputId}-confirm`} type="checkbox" checked={Boolean(locationVerificationConfirmed)} disabled={disabled || Boolean(busy) || imprecisePin}
        onChange={event => onConfirmLocation(event.target.checked)}/>
      <span>Tôi đã kiểm tra bản đồ và xác nhận ghim này đúng điểm nhận/giao hàng.</span>
    </label>}
    {pin && !savedLocationVerified && !locationVerificationToken && !confirmOnSave && <div className="commercialLocationOwnerConfirm">
      <p>{!ownerConfirmationAllowed && <strong>Môi trường hiện tại chưa mở xác nhận vị trí tự phục vụ. </strong>}Đọc lại địa chỉ, kiểm tra ghim rồi xác nhận vị trí của bạn. Địa chỉ có rủi ro vẫn có thể cần được rà soát.</p>
      <button className="secondary" type="button" disabled={disabled || !ownerConfirmationAllowed || Boolean(busy) || !ownerConfirmable || !locationVerificationConfirmed}
        onClick={confirmOwnerLocation}>{busy === 'confirm' ? 'Đang xác nhận…' : 'Xác nhận vị trí của tôi'}</button>
    </div>}
    {locationVerificationToken && locationVerificationSource === 'OWNER_CONFIRMED' &&
      <small className="commercialLocationStatus">Vị trí do chủ địa chỉ tự xác nhận.</small>}
    {children}
    {mapOpen && <Suspense fallback={<small role="status">Đang tải bản đồ…</small>}>
      <PinMap key={city || ''} pin={pin} center={region} zoom={cityCenters[city] ? 13 : 5}
        disabled={disabled} focusPin={focusPin} onPin={selectPin}/>
    </Suspense>}
  </div>
}
