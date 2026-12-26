import PaymentAvailabilityNotice from '../components/PaymentAvailabilityNotice'
import ExternalCheckout from '../components/ExternalCheckout'
import MixedCheckout from '../components/MixedCheckout'
import { useEffect, useMemo, useRef, useState } from 'react'
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router-dom'
import { ArrowLeft, Check, Clock, CreditCard, Lock, MapPin, Sparkles, Truck, Wallet as WalletIcon, AlertCircle } from 'lucide-react'
import { ACADEMIC_DEMO, COMMERCIAL_LIVE, api } from '../services/api'
import ContactFieldError, { contactError } from '../components/ContactFieldError'
import { deliveryInputError } from '../utils/businessInput'
import { useStore } from '../context/StoreContext'
import AddressField from '../components/AddressField'
import CommercialLocationPicker, { hasLocationPin } from '../components/CommercialLocationPicker'
import { deliveryAddressDraft, deliveryAddressForStorage, formatDeliveryAddress, mergeProviderLocation } from '../utils/deliveryAddress'
import { deliveryMethodLabel } from '../utils/deliveryMethod'
import { businessDate, checkoutErrorMessage, deliveryReason, deliverySlotStatus, exactPayosPilotNotice, formatDeliveryDate, voucherMinimumNotice } from '../utils/checkoutSchedule'
import { maskPhone } from '../utils/privacy'
import {
  cartLineStatus, cartSelectionSignature, checkoutFingerprint, checkoutSelection, DELIVERY_NOTE_LENGTH,
  readCheckoutAttempt, saveCheckoutAttempt, VOUCHER_LENGTH,
} from '../utils/cartCheckout'
import { toast } from '../utils/toast'
import { cities, cityCenters, geocodeAddress, loadVietnamLocations, vietnamCenter } from '../data/locations'
import './checkout-delivery.css'
import { walletSpendingAvailable, codCheckoutAvailable } from '../utils/operationalMode'

const amount = value => {
  if (typeof value !== 'number' && (typeof value !== 'string' || !value.trim())) return null
  const numeric = Number(value)
  return Number.isFinite(numeric) && Math.abs(numeric) <= Number.MAX_SAFE_INTEGER ? numeric : null
}
const money = value => amount(value) == null ? 'Chưa xác định' : amount(value).toLocaleString('vi-VN') + 'đ'


function newCheckoutKey() {
  return crypto.randomUUID?.() || Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2, '0')).join('')
}

const orderDestination = (id, method) => ['PAYOS', 'DEMO'].includes(method)
  ? '/orders/' + id + '/payment' : '/orders/' + id

function addressApprovalMessage(address) {
  if (!address.routing_verified) {
    return address.location_review_required
      ? 'Vị trí này cần Admin rà soát.'
      : 'Điểm giao chưa được xác minh.'
  }
  switch (address.routing_verification_source) {
    case 'OWNER_CONFIRMED': return 'Vị trí đã được bạn xác nhận.'
    case 'ADMIN': return 'Địa chỉ đã được Admin xác minh.'
    case 'VIETMAP_PLACE_V4':
    case 'VIETMAP_REVERSE_V4': return 'Địa chỉ đã được VIETMAP xác minh tự động.'
    default: return 'Điểm giao đã được xác minh.'
  }
}

function InternalCheckout({ group } = {}) {
  const { cart, cartStatus, user, refreshCart, storefrontMode, storefrontModeStatus } = useStore()
  const walletAllowed = walletSpendingAvailable(COMMERCIAL_LIVE, storefrontMode, storefrontModeStatus)
  const codAllowed = codCheckoutAvailable(COMMERCIAL_LIVE, storefrontMode, storefrontModeStatus)
  const location = useLocation()
  const [voucherCode, setVoucherCode] = useState(() => String(location.state?.voucherCode || '').slice(0, VOUCHER_LENGTH))
  const [voucherPreview, setVoucherPreview] = useState(null)
  const [platformVoucherInput, setPlatformVoucherInput] = useState('')
  const shippingHoldId = group?.shippingHoldId
  const code = (group?.voucher ?? voucherCode).trim()
  const platformVoucherCode = shippingHoldId && code && !group?.voucherPlanId ? platformVoucherInput.trim() : ''
  const nav = useNavigate()
  const scope = group?.scope
  const container = group ? 'section' : 'main'
  const Container = container
  const fieldId = name => scope ? `${scope}-${name}` : name
  const [pendingAttempt, setPendingAttempt] = useState(() => readCheckoutAttempt(user?.id, scope))
  const attemptRef = useRef(pendingAttempt)
  const [recoveryMessage, setRecoveryMessage] = useState('')
  const [recovering, setRecovering] = useState(false)
  const recoveringRef = useRef(false)
  const persistAttempt = attempt => {
    attemptRef.current = attempt
    saveCheckoutAttempt(attempt && {
      key: attempt.key, accountId: user?.id, fingerprintHash: attempt.fingerprintHash,
    }, user?.id, scope)
    setPendingAttempt(attempt)
    group?.onPending(Boolean(attempt))
  }
  const recoverOrder = async () => {
    if (recoveringRef.current || submitting.current || !attemptRef.current?.key) return
    recoveringRef.current = true
    setRecovering(true)
    try {
      const result = await api.checkoutRecovery(attemptRef.current.key)
      if (Number.isSafeInteger(result?.order_id) && result.order_id > 0) {
        const order = group ? await api.order(result.order_id) : null
        if (group) group.onOrder(order)
        persistAttempt(null)
        void refreshCart()
        if (!group) nav(orderDestination(result.order_id, result.payment_method), { replace: true })
      } else {
        setRecoveryMessage('Chưa thấy đơn đã ghi cho yêu cầu này. Nếu giỏ và thông tin vẫn khớp, bạn có thể gửi lại cùng yêu cầu.')
      }
    } catch {
      setRecoveryMessage('Chưa kiểm tra được yêu cầu. Vui lòng thử tra cứu lại.')
    } finally {
      recoveringRef.current = false
      setRecovering(false)
    }
  }
  const submitting = useRef(false)

  const [searchParams] = useSearchParams()
  const selection = useMemo(() => group ? { ids: group.ids, error: false } : checkoutSelection(searchParams), [searchParams, group?.ids])
  const itemsParam = selection.ids?.join(',') || ''
  const checkoutCart = useMemo(() => selection.ids ? cart.filter(item => selection.ids.includes(item.cartId)) : cart, [cart, selection])
  const checkoutIds = useMemo(() => checkoutCart.map(x => x.cartId), [checkoutCart])
  const cartReady = cartStatus === 'ready'
  const missingLines = selection.ids && selection.ids.length !== checkoutIds.length
  const unavailableLines = checkoutCart.some(item => !cartLineStatus(item).canCheckout)
  const selectionReady = cartReady && !selection.error && !missingLines && !unavailableLines
  const cartSignature = cartSelectionSignature(checkoutCart)
  const [reviewedCart, setReviewedCart] = useState(location.state?.cartSignature || null)
  useEffect(() => {
    if (selectionReady && reviewedCart == null) setReviewedCart(cartSignature)
  }, [selectionReady, reviewedCart, cartSignature])
  const cartNeedsReview = reviewedCart != null && reviewedCart !== cartSignature
  const checkoutSubtotal = useMemo(() => checkoutCart.reduce((s, x) => s + (x.lineTotal ?? (x.price * x.quantity)), 0), [checkoutCart])

  const [name, setName] = useState(user?.full_name || '')
  const [contactAttempted, setContactAttempted] = useState(false)
  const [phone, setPhone] = useState('')
  const [addresses, setAddresses] = useState([])
  const [addressId, setAddressId] = useState('')
  const [editingAddress, setEditingAddress] = useState(false)
  const [address, setAddress] = useState('')
  const [ward, setWard] = useState('')
  const [city, setCity] = useState('')
  const [district, setDistrict] = useState('')
  const [deliveryDate, setDeliveryDate] = useState(() => businessDate())
  const [slot, setSlot] = useState('')
  const [selectedMethod, setMethod] = useState(ACADEMIC_DEMO ? 'DEMO' : COMMERCIAL_LIVE ? 'COD' : 'WALLET')
  const voucherMethod = shippingHoldId ? group?.shippingPaymentMethod ?? 'COD' : null
  const method = voucherMethod ?? selectedMethod
  useEffect(() => { if (!walletAllowed) setMethod(value => value === 'WALLET' ? 'COD' : value) }, [walletAllowed])
  const [note, setNote] = useState('')
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const [deliveryType, setDeliveryType] = useState('EXPRESS')
  const [latitude, setLatitude] = useState('')
  const [longitude, setLongitude] = useState('')
  const [locationVerificationToken, setLocationVerificationToken] = useState('')
  const [locationVerificationConfirmed, setLocationVerificationConfirmed] = useState(false)
  const [quoteSnapshot, setQuote] = useState(null)
  const [quoteError, setQuoteError] = useState('')
  const [quoteAttempt, setQuoteAttempt] = useState(0)
  const [loyaltyPoints, setLoyaltyPoints] = useState('')
  useEffect(() => { if (!walletAllowed) setLoyaltyPoints('') }, [walletAllowed])
  const [slotSnapshot, setSlotSnapshot] = useState(null)
  const [slotError, setSlotError] = useState(null)
  const [slotAttempt, retrySlots] = useState(0)
  const [clock, setClock] = useState(() => Date.now())
  const [clockOffset, setClockOffset] = useState(0)
  const [mapCoords, setMapCoords] = useState(null)
  const [locations, setLocations] = useState({})
  const [locating, setLocating] = useState(false)
  const [wallet, setWallet] = useState(null)
  const [walletStatus, setWalletStatus] = useState('loading')
  const [walletAttempt, setWalletAttempt] = useState(0)
  const [addressStatus, setAddressStatus] = useState('loading')
  const [addressAttempt, setAddressAttempt] = useState(0)
  const addressDraftTouched = useRef(false)
  const [scheduleNotice, setScheduleNotice] = useState('')
  const [quoteNeedsReview, setQuoteNeedsReview] = useState(false)
  const [payosAvailable, setPayosAvailable] = useState(false)
  const [savingAddress, setSavingAddress] = useState(false)
  const [addressSaveMessage, setAddressSaveMessage] = useState('')
  const [addressSaveError, setAddressSaveError] = useState('')
  const [estimateSnapshot, setEstimate] = useState(null)
  const [estimateAttempt, retryEstimate] = useState(0)
  const [refreshingAddress, setRefreshingAddress] = useState(false)

  useEffect(() => {
    let active = true
    setPayosAvailable(false)
    if (!user?.id || ACADEMIC_DEMO) return
    api.payosAvailability().then(result => {
      if (active) setPayosAvailable(result?.available === true)
    }).catch(() => { if (active) setPayosAvailable(false) })
    return () => { active = false }
  }, [user?.id])

  useEffect(() => {
    if (!user?.id) return
    let active = true
    setWalletStatus('loading')
    api.getMyWallet().then(value => {
      if (!active) return
      if (value?.balance == null || !Number.isFinite(Number(value.balance))) throw new Error('Invalid wallet balance')
      setWallet(value)
      setWalletStatus('ready')
    }).catch(() => { if (active) setWalletStatus('error') })
    return () => { active = false }
  }, [user?.id, walletAttempt])

  useEffect(() => { loadVietnamLocations().then(setLocations) }, [])

  const earliest = useMemo(() =>
    checkoutCart.reduce((max, x) => Math.max(max, x.selectedVariant?.minimum_preorder_days || 0, x.selectedVariant?.preparation_time_days || 0), 0),
    [checkoutCart]
  )

  useEffect(() => {
    let live = true
    if (!user) return
    setAddressStatus("loading")
    api.addresses().then(list => {
      if (live) {
        setAddresses(list)
        setAddressStatus("ready")
        const preferred = list.find(x => x.is_default) || list[0]
        if (preferred && !addressDraftTouched.current) {
          setAddressId(String(preferred.id))
          setName(preferred.recipient_name)
          setPhone(preferred.recipient_phone)
          const draft = COMMERCIAL_LIVE ? deliveryAddressDraft(preferred) : preferred
          setAddress(draft.address)
          setWard(draft.ward || '')
          setCity(preferred.city || '')
          setDistrict(preferred.district || '')
          setNote(preferred.note || '')
          setLatitude(preferred.latitude ?? '')
          setLongitude(preferred.longitude ?? '')
        }
      }
    }).catch(() => { if (live) setAddressStatus("error") })
    return () => { live = false }
  }, [user?.id, addressAttempt])

  useEffect(() => {
    const timer = window.setInterval(() => setClock(Date.now()), 15000)
    return () => window.clearInterval(timer)
  }, [])
  const cartKey = checkoutCart.map(x => [x.cartId, x.quantity, x.lineTotal].join(':')).join(',')
  const now = clock + clockOffset
  const minDate = businessDate(now, earliest)
  const changeDeliveryDate = (value, suggestedSlot = '') => {
    setScheduleNotice('')
    setDeliveryDate(value)
    setSlot(suggestedSlot)
    retrySlots(attempt => attempt + 1)
  }
  const slotKey = JSON.stringify([user?.id, deliveryDate, deliveryType, cartKey, slotAttempt])
  const canCheckSlots = Boolean(user && deliveryDate && deliveryDate >= minDate && checkoutCart.length && selectionReady && !cartNeedsReview)
  const slotResult = slotSnapshot?.key === slotKey ? slotSnapshot : null
  const loadingSlots = canCheckSlots && !slotResult && slotError !== slotKey
  useEffect(() => {
    if (!canCheckSlots) return
    const controller = new AbortController()
    api.deliverySlots(deliveryDate, itemsParam ? checkoutIds : undefined, deliveryType, COMMERCIAL_LIVE, controller.signal)
      .then(data => {
        if (controller.signal.aborted) return
        const serverTime = Date.parse(data.server_time)
        const receivedAt = Date.now()
        if (Number.isFinite(serverTime)) setClockOffset(serverTime - receivedAt)
        setClock(receivedAt)
        setSlotSnapshot({ key: slotKey, ...data })
      })
      .catch(() => { if (!controller.signal.aborted) setSlotError(slotKey) })
    return () => controller.abort()
  }, [slotKey, canCheckSlots])

  const slots = useMemo(() => canCheckSlots
    ? (slotResult?.slots || []).map(info => ({ ...info, status: deliverySlotStatus(info, deliveryDate, now) })) : [],
    [slotResult, canCheckSlots, deliveryDate, now])
  const slotAvailable = slots.some(info => info.slot === slot && info.status === 'available')
  const slotLoadError = slotError === slotKey
  useEffect(() => {
    if (deliveryDate && deliveryDate < minDate) {
      setScheduleNotice(`Ngày giao được chuyển sang ${formatDeliveryDate(minDate)} vì ngày trước đó không còn hợp lệ hoặc chưa đủ thời gian chuẩn bị. Hãy kiểm tra lại lịch.`)
      setDeliveryDate(minDate)
      setSlot('')
    }
  }, [deliveryDate, minDate])

  const deliveryParams = useMemo(() => ({
    delivery_type: deliveryType, delivery_date: deliveryDate, time_slot: slot,
    ...(COMMERCIAL_LIVE ? { payment_method: method } : {}),
    ...(COMMERCIAL_LIVE && !shippingHoldId && Number(loyaltyPoints) > 0 ? { loyalty_points: Number(loyaltyPoints) } : {}),
    ...(addressId ? { address_id: addressId } : {}),
    ...(!COMMERCIAL_LIVE ? { shipping_city: city, shipping_district: district,
      ...(latitude !== '' && longitude !== '' ? { latitude, longitude } : {}) } : {}),
    ...(itemsParam ? { cart_item_ids: itemsParam } : {}),
    ...(group ? { mixed_shop_id: group.shopId } : {}),
    ...(group?.voucherPlanId ? { mixed_voucher_plan_id: group.voucherPlanId } : {}),
    ...(shippingHoldId ? { shipping_voucher_hold_id: shippingHoldId, ...(code ? { voucher_code: code } : {}),
      ...(platformVoucherCode ? { platform_voucher_code: platformVoucherCode } : {}) } : {})
  }), [deliveryType, deliveryDate, slot, city, district, addressId, latitude, longitude, itemsParam, loyaltyPoints, method,
    group?.shopId, group?.voucherPlanId, shippingHoldId, shippingHoldId ? code : '', platformVoucherCode])
  const savedLocation = COMMERCIAL_LIVE ? addresses.find(item => String(item.id) === addressId) : null
  const storedPin = Boolean(savedLocation && hasLocationPin(savedLocation.latitude, savedLocation.longitude))
  const quoteAddressReady = COMMERCIAL_LIVE ? !editingAddress && storedPin && savedLocation.routing_verified
    : Boolean(addressId || (address.trim() && latitude !== '' && longitude !== ''))
  const estimateKey = JSON.stringify([user?.id, cartKey, addressId, estimateAttempt])
  const estimate = !editingAddress && estimateSnapshot?.key === estimateKey ? estimateSnapshot : null
  const estimateFee = estimate?.value?.fees?.[deliveryType]
  useEffect(() => {
    if (!COMMERCIAL_LIVE || !user || !cartKey || !storedPin || !selectionReady || cartNeedsReview) return
    const controller = new AbortController()
    const params = { address_id: addressId, ...(itemsParam ? { cart_item_ids: checkoutIds.join(',') } : {}) }
    api.deliveryEstimate(params, controller.signal)
      .then(value => { if (!controller.signal.aborted) setEstimate({ key: estimateKey, value }) })
      .catch(error => { if (!controller.signal.aborted) setEstimate({ key: estimateKey, error: checkoutErrorMessage(error) }) })
    return () => controller.abort()
  }, [estimateKey, storedPin, selectionReady, cartNeedsReview])
  const quoteAddress = [address, ward, city, district, latitude, longitude, savedLocation?.routing_verified,
    savedLocation?.address, savedLocation?.latitude, savedLocation?.longitude]
  const quoteKey = JSON.stringify([user?.id, cartKey, deliveryParams, quoteAddress, quoteAttempt])
  const baseQuote = slotAvailable && !editingAddress && quoteSnapshot?.key === quoteKey ? quoteSnapshot.value : null
  useEffect(() => {
    setQuote(null)
    setQuoteError('')
    if (!user || !cartKey || !slotAvailable || !quoteAddressReady || !selectionReady || cartNeedsReview) return
    const controller = new AbortController()
    api.deliveryQuote(deliveryParams, controller.signal)
      .then(value => { if (!controller.signal.aborted) setQuote({ key: quoteKey, value }) })
      .catch(err => { if (!controller.signal.aborted) setQuoteError(checkoutErrorMessage(err)) })
    return () => controller.abort()
  }, [quoteKey, slotAvailable, quoteAddressReady, selectionReady, cartNeedsReview])

  const previewKey = JSON.stringify([quoteKey, code])
  const currentPreview = baseQuote && voucherPreview?.key === previewKey ? voucherPreview : null
  const shopLayer = baseQuote?.goods_vouchers?.find(layer => layer.scope === 'SHOP')
  const platformLayer = baseQuote?.goods_vouchers?.find(layer => layer.scope === 'PLATFORM')
  const localShopVoucher = shippingHoldId && code && baseQuote?.eligible
    ? { code: shopLayer?.code ?? baseQuote.voucher_code, discount_amount: shopLayer?.discount_vnd ?? baseQuote.voucher_discount_vnd,
      total: baseQuote.total_amount } : null
  const voucher = shippingHoldId ? localShopVoucher : currentPreview?.result
  const quote = voucher?.delivery_quote ?? baseQuote
  const quoteDeadline = Date.parse(quote?.quote_expires_at)
  const quoteExpired = Number.isFinite(quoteDeadline) && quoteDeadline <= now
  const quoteMinutesLeft = Math.min(5, Math.max(1, Math.ceil((quoteDeadline - now) / 60000)))
  useEffect(() => {
    if (quoteExpired) {
      setQuoteNeedsReview(true)
      setQuoteAttempt(value => value + 1)
    }
  }, [quoteExpired])
  useEffect(() => {
    if (shippingHoldId || !code || code.length > VOUCHER_LENGTH || !baseQuote?.eligible || !cartKey || !user) return
    let live = true
    const timer = setTimeout(async () => {
      try {
        const result = await api.validateVoucher(code, deliveryParams)
        if (live) setVoucherPreview({ key: previewKey, result })
      } catch (err) {
        if (live) setVoucherPreview({ key: previewKey, error: checkoutErrorMessage(err) })
      }
    }, 250)
    return () => { live = false; clearTimeout(timer) }
  }, [code, deliveryParams, baseQuote, cartKey, user, previewKey, shippingHoldId])

  useEffect(() => {
    if (!slotResult || slotAvailable || (!slot && COMMERCIAL_LIVE)) return
    setSlot(COMMERCIAL_LIVE ? '' : (slots.find(info => info.status === 'available')?.slot || ''))
  }, [slots, slot, slotAvailable, slotResult])

  useEffect(() => {
    if (COMMERCIAL_LIVE) return
    if (!city) { setMapCoords(null); return }
    const controller = new AbortController()
    setLocating(true)
    const timer = setTimeout(() => {
      geocodeAddress({ address, district, city }, { signal: controller.signal }).then(coords => {
        if (controller.signal.aborted) return
        setMapCoords(coords)
        if (!addressId && coords?.precision === 'address' && coords?.source !== 'SIMULATED') {
          setLatitude(coords.lat)
          setLongitude(coords.lon)
        }
      }).catch(err => {
        if (err?.name !== 'AbortError') setMapCoords(null)
      }).finally(() => { if (!controller.signal.aborted) setLocating(false) })
    }, 700)
    return () => { clearTimeout(timer); controller.abort() }
  }, [address, district, city, addressId])

  const onPickAddress = resolved => {
    setAddressId('')
    setLatitude('')
    setLongitude('')
    setMapCoords(null)
    setAddress(resolved.address || '')
    const districtOptions = locations[resolved.city || city] || []
    if (resolved.city && cities.includes(resolved.city)) setCity(resolved.city)
    if (resolved.district && districtOptions.includes(resolved.district)) setDistrict(resolved.district)
    if (resolved.coords) {
      setMapCoords(resolved.coords)
      if (resolved.coords.precision === 'address' && resolved.coords.source !== 'SIMULATED') {
        setLatitude(resolved.coords.lat)
        setLongitude(resolved.coords.lon)
      }
    }
  }

  const deliveryFee = quote?.eligible && !quoteExpired ? amount(quote.fee) : null

  const selectAddress = id => {
    const selected = addresses.find(x => String(x.id) === String(id))
    setAddressId(String(id))
    setEditingAddress(false)
    setAddressSaveMessage('')
    setAddressSaveError('')
    if (selected) {
      setName(selected.recipient_name)
      setPhone(selected.recipient_phone)
      const draft = COMMERCIAL_LIVE ? deliveryAddressDraft(selected) : selected
      setAddress(draft.address)
      setWard(draft.ward || '')
      setCity(selected.city || '')
      setDistrict(selected.district || '')
      setNote(selected.note || '')
      setLatitude(selected.latitude ?? '')
      setLongitude(selected.longitude ?? '')
      setLocationVerificationToken('')
      setLocationVerificationConfirmed(false)
    } else if (COMMERCIAL_LIVE) {
      setAddress('')
      setWard('')
      setCity('')
      setDistrict('')
      setLatitude('')
      setLongitude('')
      setLocationVerificationToken('')
      setLocationVerificationConfirmed(false)
    }
  }

  const startAddressEdit = () => {
    setEditingAddress(true)
    setAddressSaveMessage('')
    setAddressSaveError('')
    setLocationVerificationConfirmed(false)
  }

  const setCommercialPin = ({ latitude: lat, longitude: lng }) => {
    startAddressEdit()
    setLocationVerificationToken('')
    setLatitude(lat)
    setLongitude(lng)
  }

  const clearCommercialPin = () => setCommercialPin({ latitude: '', longitude: '' })

  const refreshRoutingApproval = async () => {
    setRefreshingAddress(true)
    setAddressSaveError('')
    try {
      if (!savedLocation || !storedPin) return
      const resolved = await api.reverseAddress(Number(savedLocation.latitude), Number(savedLocation.longitude))
      if (!resolved.location_verification_token) {
        setAddressSaveMessage('VIETMAP chưa trả kết quả đủ tin cậy. Hãy kiểm tra lại ghim hoặc thử lại.')
        return
      }
      const next = mergeProviderLocation(deliveryAddressDraft(savedLocation), resolved)
      const canonical = formatDeliveryAddress(next.address, next.district, next.city, next.ward)
      if (!window.confirm(`Xác nhận ghim hiện tại đúng với địa chỉ nhận hàng:\n${canonical}`)) return
      const body = {
        recipient_name: savedLocation.recipient_name, recipient_phone: savedLocation.recipient_phone,
        address: deliveryAddressForStorage(next), city: next.city, district: next.district,
        latitude: resolved.latitude, longitude: resolved.longitude, note: savedLocation.note,
        is_default: savedLocation.is_default, location_verification_token: resolved.location_verification_token,
        location_verification_confirmed: true,
      }
      const issue = deliveryInputError(body) || contactError('name', body.recipient_name) || contactError('phone', body.recipient_phone)
      if (issue) { setAddressSaveError(issue); return }
      const updated = await api.updateAddress(savedLocation.id, body)
      setAddresses(current => current.map(item => item.id === updated.id ? updated : item))
      const draft = deliveryAddressDraft(updated)
      setAddress(draft.address); setWard(draft.ward); setCity(updated.city || ''); setDistrict(updated.district || '')
      setLatitude(updated.latitude ?? ''); setLongitude(updated.longitude ?? '')
      setAddressSaveMessage(addressApprovalMessage(updated))
      retryEstimate(value => value + 1)
      setQuoteAttempt(value => value + 1)
    } catch (error) {
      setAddressSaveError(checkoutErrorMessage(error))
    } finally {
      setRefreshingAddress(false)
    }
  }

  const saveCommercialAddress = async () => {
    if (savingAddress || refreshingAddress || (addressId && !editingAddress) || !hasLocationPin(latitude, longitude)) return
    setContactAttempted(true)
    if (contactError('name', name) || contactError('phone', phone)) return
    if (locationVerificationToken && !locationVerificationConfirmed) {
      setAddressSaveError('Hãy xác nhận ghim trên bản đồ khớp với địa chỉ trước khi lưu.')
      return
    }
    if (name.trim().length < 2 || phone.trim().length < 8 || address.trim().length < 5 || !city) {
      setAddressSaveError('Điền người nhận, số điện thoại, địa chỉ và tỉnh/thành phố trước khi lưu.')
      return
    }
    setAddressSaveError('')
    setSavingAddress(true)
    try {
      const body = {
        recipient_name: name.trim(), recipient_phone: phone.trim(),
        address: deliveryAddressForStorage({ address, ward, city, district }), city, district, note,
        latitude: Number(latitude), longitude: Number(longitude),
        is_default: savedLocation?.is_default ?? (addresses.length === 0),
        ...(locationVerificationToken ? { location_verification_token: locationVerificationToken } : {}),
        location_verification_confirmed: locationVerificationConfirmed,
      }
      const issue = deliveryInputError(body)
      if (issue) { setAddressSaveError(issue); return }
      const saved = addressId ? await api.updateAddress(addressId, body) : await api.createAddress(body)
      setAddresses(current => current.some(item => item.id === saved.id)
        ? current.map(item => item.id === saved.id ? saved : item) : [saved, ...current])
      const draft = deliveryAddressDraft(saved)
      setAddress(draft.address); setWard(draft.ward)
      setAddressId(String(saved.id))
      setEditingAddress(false)
      retryEstimate(value => value + 1)
      setQuoteAttempt(value => value + 1)
      setLocationVerificationToken('')
      setLocationVerificationConfirmed(false)
      const verification = addressApprovalMessage(saved)
      setAddressSaveMessage(saved.routing_verified
        ? `${verification} Hệ thống đang tính tuyến giao.`
        : `Địa chỉ đã lưu. ${verification}`)
    } catch (error) {
      setAddressSaveError(error.message || 'Chưa lưu được địa chỉ.')
    } finally {
      setSavingAddress(false)
    }
  }

  const quotedSubtotal = quote?.subtotal == null ? checkoutSubtotal : Number(quote.subtotal)
  const finalTotal = amount(code ? voucher?.total : quote?.total_amount)
  const checkoutAllowed = !COMMERCIAL_LIVE || slotSnapshot?.checkout_allowed === true
  const selectedSlots = slotResult
  const walletBadge = walletStatus === 'ready' ? 'Số dư: ' + money(wallet.balance)
    : walletStatus === 'error' ? 'Chưa tải được số dư' : 'Đang tải số dư…'
  const totalReady = deliveryFee != null && Number.isFinite(finalTotal) && finalTotal >= (quote?.minimum_payable_vnd ?? 0.01) && (!code || Boolean(voucher))
  const payosPilotMismatch = method === 'PAYOS' && quote?.pilot_amount_required_vnd > 0
  const minimumNotice = payosPilotMismatch ? exactPayosPilotNotice(quote.pilot_amount_required_vnd)
    : voucherMinimumNotice(quote, method)
  const isWalletInsufficient = totalReady && method === 'WALLET' && walletStatus === 'ready' && Number(wallet.balance) < finalTotal
  const noteInvalid = Array.from(note).length > DELIVERY_NOTE_LENGTH || note.includes('\0')
  const orderActionDisabled = busy || recovering || !selectionReady || cartNeedsReview || quoteNeedsReview
    || group?.voucherConflict
    || !checkoutAllowed || !slotAvailable || (method === 'COD' && !codAllowed) || (method === 'PAYOS' && !payosAvailable) || (method === 'WALLET' && !walletAllowed)
    || (method === 'WALLET' && walletStatus !== 'ready') || (COMMERCIAL_LIVE && addressStatus !== 'ready')
    || !checkoutCart.length || !quote?.eligible || !totalReady || payosPilotMismatch || isWalletInsufficient || noteInvalid
  const onGroupQuote = group?.onQuote
  const voucherProof = quote?.mixed_voucher_proof
  const shippingVoucherProof = quote?.shipping_voucher_proof
  const shopVoucherCode = group && voucher?.code
  const shopVoucherDiscount = voucher?.discount_amount
  useEffect(() => {
    onGroupQuote?.(!orderActionDisabled && Number.isFinite(quoteDeadline)
      ? { amount: finalTotal, method, expiresAt: quoteDeadline - clockOffset, voucherProof, shippingVoucherProof,
        ...(shopVoucherCode ? { goodsVoucher: { scope: 'SHOP', code: shopVoucherCode, discount_vnd: shopVoucherDiscount } } : {}),
        ...(platformLayer ? { stackedPlatformVoucher: platformLayer } : {}) }
      : payosPilotMismatch && Number.isFinite(quoteDeadline) ? {
        method, voucherProof, voucherProofExpiresAt: quoteDeadline - clockOffset,
        shippingVoucherProof, shippingProofExpiresAt: quoteDeadline - clockOffset,
      } : null)
  }, [onGroupQuote, orderActionDisabled, payosPilotMismatch, finalTotal, method, quoteDeadline, clockOffset, voucherProof, shippingVoucherProof,
    shopVoucherCode, shopVoucherDiscount, platformLayer])

  const placeOrder = async () => {
    if (submitting.current || recoveringRef.current || orderActionDisabled || group?.voucherBlocked) return
    if (Number.isFinite(quoteDeadline) && quoteDeadline <= Date.now() + clockOffset) {
      setQuoteNeedsReview(true)
      setQuoteAttempt(value => value + 1)
      return
    }
    setContactAttempted(true)
    if (!slotAvailable || (method === 'PAYOS' && !payosAvailable)) {
      setMessage('Vui lòng chọn khung giờ và phương thức thanh toán đang khả dụng.')
      return
    }
    if (!name || !phone || !address) {
      setMessage('Vui lòng nhập đủ họ tên, số điện thoại và địa chỉ.')
      return
    }
    if (contactError('name', name) || contactError('phone', phone)) {
      setMessage(addressId ? 'Hãy sửa thông tin người nhận trong sổ địa chỉ.' : 'Hãy kiểm tra thông tin người nhận.')
      return
    }
    const issue = deliveryInputError({ address: savedLocation?.address ?? address, city, district, note })
    if (issue) { setMessage(issue); return }
    if (deliveryDate < minDate) {
      setMessage(`Ngày giao sớm nhất là ${formatDeliveryDate(minDate)}.`)
      return
    }
    if (!quote?.eligible || deliveryFee == null) {
      setMessage('Chưa có báo phí giao cho địa chỉ và khung giờ đã chọn.')
      return
    }
    if (code && !voucher) {
      setMessage(currentPreview?.error || 'Vui lòng kiểm tra mã ưu đãi hoặc xóa mã để tiếp tục.')
      return
    }
    if (isWalletInsufficient) {
      setMessage(COMMERCIAL_LIVE
        ? 'Số dư Ví AI FLOWER không đủ. Vui lòng chọn phương thức thanh toán khác.'
        : 'Số dư Ví AI FLOWER không đủ để thanh toán. Vui lòng nạp thêm tiền vào ví.')
      return
    }

    submitting.current = true
    setBusy(true)
    setMessage('')
    const body = {
      address_id: addressId ? Number(addressId) : undefined,
      recipient_name: name,
      recipient_phone: phone,
      shipping_address: address,
      shipping_city: city,
      shipping_district: district,
      requested_delivery_date: deliveryDate,
      requested_time_slot: slot,
      delivery_type: deliveryType,
      latitude: latitude === '' ? undefined : Number(latitude),
      longitude: longitude === '' ? undefined : Number(longitude),
      payment_method: method,
      delivery_note: note,
      voucher_code: voucher?.code,
      ...(deliveryParams.loyalty_points ? { loyalty_points: deliveryParams.loyalty_points } : {}),
      ...(group ? { mixed_shop_id: group.shopId } : {}),
      ...(group?.voucherPlanId ? { mixed_voucher_plan_id: group.voucherPlanId } : {}),
      ...(shippingHoldId ? { shipping_voucher_hold_id: shippingHoldId } : {}),
      ...(platformVoucherCode ? { platform_voucher_code: platformVoucherCode } : {}),
      cart_item_ids: checkoutIds
    }

    let retried = false
    try {
      if (group && !globalThis.crypto?.subtle) {
        throw new Error('Trình duyệt hiện không hỗ trợ xác minh yêu cầu đặt nhóm an toàn.')
      }
      const fingerprintHash = crypto.subtle ? await checkoutFingerprint(body) : null
      const fingerprint = fingerprintHash ? undefined : JSON.stringify(body)
      const previous = attemptRef.current
      const matches = previous && (fingerprintHash
        ? previous.fingerprintHash === fingerprintHash
        : Boolean(previous.fingerprint && previous.fingerprint === fingerprint))
      if (previous && !matches) {
        setRecoveryMessage('Thông tin hiện tại khác yêu cầu đang chờ. Hãy tra cứu yêu cầu cũ trước khi đặt lại.')
        return
      }
      const attempt = previous || { fingerprintHash, fingerprint, key: newCheckoutKey() }
      persistAttempt(attempt)
      retried = Boolean(previous)
      const order = await api.checkout({
        ...body,
        delivery_quote_token: quote.delivery_quote_token || undefined,
        expected_total: finalTotal.toFixed(2)
      }, attempt.key)
      if (!Number.isSafeInteger(order?.id) || order.id <= 0) throw new Error('Incomplete checkout response')
      if (group) group.onOrder(order)
      persistAttempt(null)
      void refreshCart()
      if (!addressId && !group) {
        try {
          const saved = await api.createAddress({
            recipient_name: name,
            recipient_phone: phone,
            address,
            city,
            district,
            note,
            latitude: latitude === '' ? null : Number(latitude),
            longitude: longitude === '' ? null : Number(longitude),
            is_default: addresses.length === 0
          })
          setAddresses(x => [saved, ...x])
        } catch { toast.info('Đã đặt đơn. Địa chỉ này chưa được lưu vào sổ địa chỉ.') }
      }
      if (!group) nav(orderDestination(order.id, order.payment?.method || method))
    } catch (e) {
      const rejected = e.status >= 400 && e.status < 500 && ![408, 425, 429].includes(e.status)
      if (rejected && !retried) persistAttempt(null)
      if (!rejected && attemptRef.current) setRecoveryMessage('Chưa xác nhận được phản hồi đặt hàng. Hãy kiểm tra yêu cầu trước khi thao tác tiếp.')
      if (['DELIVERY_QUOTE_CHANGED', 'CHECKOUT_TOTAL_CHANGED'].includes(e.message)) {
        setQuote(null)
        setQuoteNeedsReview(true)
        void refreshCart()
        setQuoteAttempt(value => value + 1)
        setMessage('Báo phí đã hết hạn hoặc thay đổi. Vui lòng kiểm tra phí mới trước khi đặt lại.')
      } else {
        setMessage(checkoutErrorMessage(e))
      }
      group?.onFailure(checkoutErrorMessage(e))
    } finally {
      submitting.current = false
      setBusy(false)
    }
  }

  if (!user) return (
    <Container className="page checkoutPage" style={{ background: 'var(--c-canvas)' }}>
      <PaymentAvailabilityNotice />
      <div style={{ maxWidth: 480, margin: '80px auto', padding: '0 24px', textAlign: 'center' }}>
        <h2 style={{ fontFamily: 'var(--font-display)', color: 'var(--c-botanical)' }}>Bạn cần đăng nhập</h2>
        <p style={{ color: 'var(--c-muted)', marginBottom: 24 }}>Hãy đăng nhập để lưu giỏ hàng và tạo đơn.</p>
        <Link className="primary" to="/login">Đăng nhập</Link>
      </div>
    </Container>
  )

  const recoveryPanel = pendingAttempt && <section className="settingsNotice" aria-label="Khôi phục yêu cầu đặt hàng">
    <p role="status">{recoveryMessage || 'Có yêu cầu đặt hàng trước đó chưa xác nhận được kết quả.'}</p>
    <button type="button" className="secondary" disabled={busy || recovering} onClick={recoverOrder}>
      {recovering ? 'Đang kiểm tra…' : 'Kiểm tra yêu cầu đặt hàng'}
    </button>
    <Link to="/orders">Đơn hàng của tôi</Link>
  </section>

  if (!selectionReady || !checkoutCart.length) return (
    <Container className="page checkoutPage" style={{ background: 'var(--c-canvas)' }}>
      <PaymentAvailabilityNotice />
      <div style={{ maxWidth: 1100, margin: '40px auto', padding: '0 24px' }}>
        <span style={{ fontSize: '0.72rem', letterSpacing: '0.08em', textTransform: 'uppercase', color: 'var(--c-primary)', fontWeight: 700 }}>THANH TOÁN</span>
        <h1 style={{ fontFamily: 'var(--font-display)', fontSize: '2.4rem', color: 'var(--c-botanical)', margin: '4px 0 24px' }}>Đặt hàng & thanh toán</h1>
        {recoveryPanel}
        <div style={{ background: 'var(--c-surface)', borderRadius: 'var(--r-xl)', border: '1px solid var(--c-border)', padding: '60px 24px', textAlign: 'center' }}>
          <div style={{ fontSize: 48, marginBottom: 12 }}>🧺</div>
          <h2 style={{ fontFamily: 'var(--font-display)', color: 'var(--c-botanical)', marginBottom: 8 }}>{!cartReady
            ? (['error', 'stale'].includes(cartStatus) ? 'Chưa tải được giỏ mới nhất' : 'Đang tải giỏ hàng…')
            : selection.error || missingLines ? 'Danh sách thanh toán cần được chọn lại'
              : unavailableLines ? 'Có dòng hàng chưa thể đặt' : 'Không có sản phẩm nào để thanh toán'}</h2>
          <p style={{ color: 'var(--c-muted)', marginBottom: 24 }}>{cartReady && (selection.error || missingLines ? 'Một hoặc nhiều dòng đã chọn không hợp lệ hoặc không còn trong giỏ.'
            : unavailableLines ? 'Hãy kiểm tra lại tồn và số lượng trong giỏ hàng.' : 'Giỏ hàng của bạn đang trống.') }</p>
          {['error', 'stale'].includes(cartStatus) && <button type="button" className="secondary" onClick={refreshCart}>Tải lại giỏ</button>}
          <Link className="primary" to="/cart">Quay lại giỏ hàng</Link>
        </div>
      </div>
    </Container>
  )

  return (
    <Container className="page checkoutPage" style={{ background: 'var(--c-canvas)' }}>
      <PaymentAvailabilityNotice />
      <div style={{ maxWidth: 1100, margin: '0 auto', padding: '40px 24px' }}>

        {/* Top Header */}
        <div style={{ marginBottom: 28 }}>
          <span style={{ display: 'block', fontSize: '0.72rem', letterSpacing: '0.08em', textTransform: 'uppercase', color: 'var(--c-primary)', fontWeight: 700, marginBottom: 4 }}>THANH TOÁN</span>
          <h1 style={{ fontFamily: 'var(--font-display)', fontSize: 'clamp(1.8rem, 3.5vw, 2.5rem)', color: 'var(--c-botanical)', margin: 0 }}>
            Đặt hàng & thanh toán
          </h1>
          <p style={{ color: 'var(--c-muted)', fontSize: '0.9rem', marginTop: 4 }}>
            Hệ thống tự động kiểm tra tồn kho, ngày đặt trước và phí vận chuyển theo cự ly thực tế.
          </p>
        </div>

        {recoveryPanel}
        {location.state?.fromBuyNow && <p role="status">Số lượng bên dưới gồm cả phần đã có trong giỏ nếu cùng mẫu và tùy chọn. Hãy kiểm tra trước khi đặt hàng.</p>}
        {cartNeedsReview && <div className="settingsNotice" role="status">
          Giỏ hàng đã thay đổi. Hãy kiểm tra lại các dòng và số lượng bên dưới.
          <button type="button" className="secondary" onClick={() => setReviewedCart(cartSignature)}>Xác nhận giỏ hiện tại</button>
        </div>}
        <fieldset disabled={busy || recovering} style={{ border: 0, margin: 0, padding: 0, minWidth: 0 }}>
        <div className="customerSplitLayout">

          {/* Form column */}
          <div style={{ display: 'flex', flexDirection: 'column', gap: 24 }}>

            {addressStatus === 'loading' && <p role="status">Đang tải sổ địa chỉ…</p>}
            {addressStatus === 'error' && <div className="settingsNotice" role="alert">
              Chưa tải được sổ địa chỉ. <button type="button" className="secondary" onClick={() => setAddressAttempt(x => x + 1)}>Tải lại địa chỉ</button>
            </div>}
            {/* Recipient card */}
            <section id={fieldId('checkout-shipping-address')} onChangeCapture={() => { addressDraftTouched.current = true }} style={{ background: 'var(--c-surface)', borderRadius: 'var(--r-xl)', padding: 28, border: '1px solid var(--c-border)', boxShadow: 'var(--shadow-card)' }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 20 }}>
                <div style={{ width: 36, height: 36, borderRadius: 10, background: 'var(--c-primary-light)', color: 'var(--c-primary)', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                  <MapPin size={18} />
                </div>
                <div>
                  <h2 style={{ margin: 0, fontSize: '1.15rem', color: 'var(--c-botanical)', fontFamily: 'var(--font-display)' }}>Thông tin nhận hàng</h2>
                  <small style={{ color: 'var(--c-muted)', fontSize: '0.78rem' }}>Địa chỉ giao hoa và người liên hệ</small>
                </div>
              </div>

              {/* Saved addresses selector if any */}
              {addresses.length > 0 && (
                <div style={{ marginBottom: 18 }}>
                  <label htmlFor={fieldId('checkout-address-book')} style={{ display: 'block', fontSize: '0.82rem', fontWeight: 600, color: 'var(--c-muted)', marginBottom: 6 }}>Sổ địa chỉ đã lưu</label>
                  <select id={fieldId('checkout-address-book')} value={addressId} disabled={savingAddress || refreshingAddress} onChange={e => selectAddress(e.target.value)}
                    style={{ width: '100%', padding: '10px 14px', borderRadius: 10, border: '1px solid var(--c-border)', fontSize: '0.88rem', background: 'var(--c-canvas)' }}>
                    <option value="">+ Nhập địa chỉ mới</option>
                    {addresses.map(a => (
                      <option key={a.id} value={a.id}>{a.recipient_name} · {maskPhone(a.recipient_phone)} ({COMMERCIAL_LIVE ? formatDeliveryAddress(a.address, a.district, a.city) : [a.address, a.city].filter(Boolean).join(', ')})</option>
                    ))}
                  </select>
                </div>
              )}

              <div className="checkoutFields">
                <div>
                  <label htmlFor={fieldId('checkout-recipient')} style={{ display: 'block', fontSize: '0.82rem', fontWeight: 600, color: 'var(--c-muted)', marginBottom: 6 }}>Người nhận *</label>
                  <input id={fieldId('checkout-recipient')} autoComplete="name" value={name} onChange={e => setName(e.target.value)} placeholder="Nguyễn Văn A" required readOnly={Boolean(COMMERCIAL_LIVE && addressId)}
                    style={{ width: '100%', padding: '10px 14px', borderRadius: 10, border: '1px solid var(--c-border)', fontSize: '0.9rem', background: 'var(--c-canvas)', boxSizing: 'border-box' }} />
                  <ContactFieldError value={name} showEmpty={contactAttempted}/>
                </div>
                <div>
                  <label htmlFor={fieldId('checkout-phone')} style={{ display: 'block', fontSize: '0.82rem', fontWeight: 600, color: 'var(--c-muted)', marginBottom: 6 }}>Số điện thoại *</label>
                  <input id={fieldId('checkout-phone')} type="tel" autoComplete="tel" value={phone} onChange={e => setPhone(e.target.value)} placeholder="09xx xxx xxx" required readOnly={Boolean(COMMERCIAL_LIVE && addressId)}
                    style={{ width: '100%', padding: '10px 14px', borderRadius: 10, border: '1px solid var(--c-border)', fontSize: '0.9rem', background: 'var(--c-canvas)', boxSizing: 'border-box' }} />
                  <ContactFieldError kind="phone" value={phone} showEmpty={contactAttempted}/>
                </div>

                {COMMERCIAL_LIVE && addressId && <Link className="checkoutWideField" to="/settings#addresses">Sửa người nhận trong sổ địa chỉ</Link>}
                <div className="checkoutWideField">
                  {COMMERCIAL_LIVE ? <CommercialLocationPicker ownerConfirmationAllowed={storefrontModeStatus==='ready'&&!storefrontMode?.demo_read_only&&(!storefrontMode?.operations||storefrontMode.operations.operational_guard===false)} key={addressId || 'new'} address={address} ward={ward} city={city} district={district}
                    latitude={latitude} longitude={longitude} disabled={busy || savingAddress || refreshingAddress}
                    locationVerificationToken={locationVerificationToken}
                    locationVerificationConfirmed={locationVerificationConfirmed}
                    onInvalidateLocation={() => { setLocationVerificationToken(''); setLocationVerificationConfirmed(false); startAddressEdit() }}
                    onConfirmLocation={setLocationVerificationConfirmed}
                    onChangeAddress={value => { setAddress(value); startAddressEdit() }}
                    onChangeWard={value => { setWard(value); startAddressEdit() }}
                    onPickPlace={place => {
                      setAddress(place.address); setWard(place.ward); setCity(place.city); setDistrict(place.district); setCommercialPin(place)
                      setLocationVerificationToken(place.location_verification_token || '')
                      setLocationVerificationConfirmed(false)
                    }}
                    onPin={setCommercialPin}>
                    {(!addressId || editingAddress) && <div className="checkoutAddressSave">
                      <button type="button" className="primary"
                        disabled={savingAddress || !hasLocationPin(latitude, longitude) || Boolean(locationVerificationToken && !locationVerificationConfirmed)}
                        onClick={saveCommercialAddress}>
                        {savingAddress ? 'Đang lưu địa chỉ…' : 'Lưu địa chỉ để tính phí'}
                      </button>
                      {addressSaveError
                        ? <p className="formError" role="alert">{addressSaveError}</p>
                        : <small>Điểm giao đã lưu và xác minh sẽ được dùng để tính phí theo khung giờ.</small>}
                    </div>}
                  </CommercialLocationPicker> : <AddressField
                    value={address}
                    onChange={val => { setAddress(val); setAddressId(''); setLatitude(''); setLongitude('') }}
                    district={district}
                    city={city}
                    onPick={onPickAddress}
                    placeholder="Nhập số nhà hoặc tên đường, ví dụ 12 Trần Duy Hưng"
                    hint={import.meta.env?.MODE === 'demo' ? 'Nhập địa chỉ tổng hợp; vị trí dùng tọa độ thành phố mô phỏng.' : 'Chọn gợi ý để bản đồ ghim đúng vị trí giao hàng.'}
                  />}
                </div>

                <div>
                  <label htmlFor={fieldId('checkout-city')} style={{ display: 'block', fontSize: '0.82rem', fontWeight: 600, color: 'var(--c-muted)', marginBottom: 6 }}>Tỉnh / Thành phố *</label>
                  <select id={fieldId('checkout-city')} value={city} disabled={savingAddress || refreshingAddress} onChange={e => { setCity(e.target.value); setDistrict(''); setWard(''); clearCommercialPin() }}
                    style={{ width: '100%', padding: '10px 14px', borderRadius: 10, border: '1px solid var(--c-border)', fontSize: '0.88rem', background: 'var(--c-canvas)', boxSizing: 'border-box' }}>
                    <option value="">Chọn tỉnh / thành phố</option>
                    {(COMMERCIAL_LIVE && city && !cities.includes(city) ? [...cities, city] : cities).map(item => <option key={item}>{item}</option>)}
                  </select>
                </div>

                <div>
                  <label htmlFor={fieldId('checkout-district')} style={{ display: 'block', fontSize: '0.82rem', fontWeight: 600, color: 'var(--c-muted)', marginBottom: 6 }}>Quận / Huyện</label>
                  {COMMERCIAL_LIVE ? <input id={fieldId('checkout-district')} value={district} maxLength={100} disabled={savingAddress || refreshingAddress}
                    onChange={e => { setDistrict(e.target.value); clearCommercialPin() }}
                    style={{ width: '100%', padding: '10px 14px', borderRadius: 10, border: '1px solid var(--c-border)', boxSizing: 'border-box' }}/>
                    : <select id={fieldId('checkout-district')} value={district} disabled={!city} onChange={e => { setDistrict(e.target.value); clearCommercialPin() }}
                    style={{ width: '100%', padding: '10px 14px', borderRadius: 10, border: '1px solid var(--c-border)', fontSize: '0.88rem', background: 'var(--c-canvas)', boxSizing: 'border-box' }}>
                    <option value="">Chọn quận / huyện</option>
                    {(locations[city] || []).map(item => <option key={item}>{item}</option>)}
                  </select>}
                </div>

                {COMMERCIAL_LIVE && <div className="checkoutWideField">
                  {addressId && !editingAddress && <div className="checkoutAddressStatus" role="status">
                    <span>{!storedPin ? 'Địa chỉ đã lưu chưa có ghim. Hãy chọn vị trí trên bản đồ và lưu lại.'
                      : savedLocation.routing_verified ? 'Điểm giao đã được xác minh.'
                      : addressApprovalMessage(savedLocation)}</span>
                    {storedPin && !savedLocation.routing_verified && <button type="button" className="secondary smallBtn"
                      disabled={refreshingAddress} onClick={refreshRoutingApproval}>
                      {refreshingAddress ? 'Đang kiểm tra…' : 'Kiểm tra xác minh'}
                    </button>}
                  </div>}
                  {addressSaveError && addressId && !editingAddress && <p className="formError" role="alert">{addressSaveError}</p>}
                  {addressSaveMessage && <p role="status">{addressSaveMessage}</p>}
                </div>}
                {!COMMERCIAL_LIVE && city && (
                  <div className="checkoutWideField" style={{ background: 'var(--c-canvas)', borderRadius: 12, padding: 14, border: '1px solid var(--c-border)' }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
                      <b style={{ fontSize: '0.82rem', color: 'var(--c-text)' }}>Vị trí khu vực giao hàng</b>
                      {locating ? <span style={{ fontSize: '0.75rem', color: 'var(--c-muted)' }}>Đang định vị...</span> :
                        mapCoords && <span style={{ fontSize: '0.75rem', color: '#276749', fontWeight: 600 }}>✓ {mapCoords.precision === 'city' ? 'Ở mức thành phố' : mapCoords.precision === 'district' ? 'Ở mức quận/huyện' : 'Đã ghim chính xác'}</span>}
                    </div>
                    <small style={{ fontSize: '0.75rem', color: 'var(--c-muted)' }}>
                      {mapCoords ? mapCoords.displayName : `Đang hiển thị khu vực ${city}.`}
                    </small>
                  </div>
                )}
              </div>
            </section>

            {/* Delivery scheduling card */}
            <section style={{ background: 'var(--c-surface)', borderRadius: 'var(--r-xl)', padding: 28, border: '1px solid var(--c-border)', boxShadow: 'var(--shadow-card)' }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 20 }}>
                <div style={{ width: 36, height: 36, borderRadius: 10, background: 'var(--c-primary-light)', color: 'var(--c-primary)', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                  <Truck size={18} />
                </div>
                <div>
                  <h2 style={{ margin: 0, fontSize: '1.15rem', color: 'var(--c-botanical)', fontFamily: 'var(--font-display)' }}>Giao hàng</h2>
                  <small style={{ color: 'var(--c-muted)', fontSize: '0.78rem' }}>Chi phí theo tuyến xe máy và lịch nhận hoa</small>
                </div>
              </div>

              <div className="checkoutFields">
                <div className={COMMERCIAL_LIVE ? 'checkoutWideField checkoutDeliveryDate' : undefined}>
                  <label htmlFor={fieldId('checkout-date')} style={{ display: 'block', fontSize: '0.82rem', fontWeight: 600, color: 'var(--c-muted)', marginBottom: 6 }}>Ngày giao hàng</label>
                  <div className="checkoutDateControl">
                    <input id={fieldId('checkout-date')} type="date" lang="vi" min={minDate} value={deliveryDate}
                      aria-describedby={fieldId('checkout-date-hint')} onChange={e => changeDeliveryDate(e.target.value)} />
                    <span className="checkoutDateDisplay" aria-hidden="true">{formatDeliveryDate(deliveryDate) || 'dd/MM/yyyy'}</span>
                  </div>
                  <small id={fieldId('checkout-date-hint')} className="checkoutDateHint">Ngày sớm nhất: {formatDeliveryDate(minDate)}</small>
                  {scheduleNotice && <small role="status">{scheduleNotice}</small>}
                </div>

                {COMMERCIAL_LIVE ? <fieldset className="checkoutWideField checkoutSlots">
                  <legend>Khung giờ giao · Giờ Việt Nam</legend>
                  {loadingSlots && <p role="status">Đang kiểm tra khung giờ…</p>}
                  {!loadingSlots && selectedSlots?.reason && <p role="status">{deliveryReason(selectedSlots.reason, 'Chưa có lịch giao.')}</p>}
                  <div className="checkoutSlotGrid">
                    {slots.map(info => <button key={info.slot} type="button" disabled={info.status !== 'available'}
                      aria-pressed={slot === info.slot} onClick={() => setSlot(info.slot)}>
                      <strong>{info.slot}</strong>
                      <small>{info.status === 'available' ? `Còn ${info.remaining_capacity} chỗ` : info.status === 'past' ? 'Đã qua'
                        : info.status === 'cutoff' ? 'Hết giờ nhận đặt'
                        : deliveryReason(info.shops?.find(shop => !shop.available)?.reason, 'Chưa khả dụng')}</small>
                    </button>)}
                  </div>
                  {!loadingSlots && slots.length > 0 && !slots.some(info => info.status === 'available') && (
                    <div className="checkoutSlotHelp">
                      <p role="status">Chưa có khung giờ đáp ứng toàn bộ giỏ hàng cho ngày này.</p>
                      {[...new Map(slots.flatMap(info => info.shops || []).filter(shop => !shop.available && shop.reason)
                        .map(shop => [`${shop.shop_id}:${shop.inventory_reason || shop.reason}`, shop])).values()].map(shop => (
                        <small key={`${shop.shop_id}:${shop.inventory_reason || shop.reason}`}>
                          {shop.shop_name} · {deliveryReason(shop.inventory_reason || shop.reason, 'Cần kiểm tra lịch giao')}
                        </small>
                      ))}
                      {selectedSlots?.next_available && <button type="button" className="secondary"
                        onClick={() => changeDeliveryDate(selectedSlots.next_available.delivery_date, selectedSlots.next_available.slot)}>
                        Thử {formatDeliveryDate(selectedSlots.next_available.delivery_date)} · {selectedSlots.next_available.slot}
                      </button>}
                    </div>
                  )}
                </fieldset> : <div>
                  <label htmlFor={fieldId('checkout-slot')} style={{ display: 'block', fontSize: '0.82rem', fontWeight: 600, color: 'var(--c-muted)', marginBottom: 6 }}>Khung giờ giao mong muốn (1 tiếng)</label>
                  <select id={fieldId('checkout-slot')} disabled={loadingSlots || !slots.length} value={slot} onChange={e => setSlot(e.target.value)}
                    style={{ width: '100%', padding: '10px 14px', borderRadius: 10, border: '1px solid var(--c-border)', fontSize: '0.88rem', background: 'var(--c-canvas)', boxSizing: 'border-box' }}>
                    {!slot && <option value="">Chọn khung giờ</option>}
                    {[[0, 12, 'Sáng'], [12, 18, 'Chiều'], [18, 24, 'Tối']].map(([from, to, label]) => {
                      const period = slots.filter(info => Number(info.slot.slice(0, 2)) >= from && Number(info.slot.slice(0, 2)) < to)
                      return period.length ? <optgroup key={label} label={label}>{period.map(info => (
                        <option key={info.slot} value={info.slot} disabled={info.status !== 'available'}>
                          {info.slot}{info.status === 'available' ? ' · còn ' + info.remaining_capacity
                            : info.status === 'past' ? ' · Đã qua' : info.status === 'cutoff' ? ' · Hết giờ nhận đặt'
                              : info.status === 'full' ? ' · Đầy' : ' · Không khả dụng'}
                        </option>
                      ))}</optgroup> : null
                    })}
                  </select>
                  <small style={{ fontSize: '0.72rem', color: 'var(--c-muted)', marginTop: 4, display: 'block' }}>
                    {loadingSlots ? 'Đang kiểm tra khung giờ…' : slotLoadError ? 'Chưa tải được lịch giao.' : slotAvailable ? 'Giờ Việt Nam (UTC+7). Theo dõi đơn để xem tiến độ giao thực tế.' : 'Hãy chọn ngày có khung giờ khả dụng.'}
                  </small>
                </div>}

                {slotLoadError && <button type="button" className="secondary smallBtn" onClick={() => retrySlots(value => value + 1)}>Tải lại lịch giao</button>}
                <div className="checkoutWideField">
                  <label style={{ display: 'block', fontSize: '0.82rem', fontWeight: 600, color: 'var(--c-muted)', marginBottom: 8 }}>Gói dịch vụ vận chuyển</label>
                  <div className="checkoutDeliveryMethods">
                    {['STANDARD', 'EXPRESS'].map(code => (
                      <label className="checkoutDeliveryOption" key={code} style={{
                        padding: '14px', borderRadius: 12, border: `2px solid ${deliveryType === code ? 'var(--c-primary)' : 'var(--c-border)'}`,
                        background: deliveryType === code ? 'var(--c-primary-light)' : 'var(--c-canvas)',
                        cursor: 'pointer', display: 'flex', gap: 10, alignItems: 'flex-start'
                      }}>
                        <input type="radio" name={fieldId('deliveryType')} aria-label={deliveryMethodLabel(code)} checked={deliveryType === code}
                          onChange={() => { setDeliveryType(code); setSlot(''); retrySlots(attempt => attempt + 1) }}
                          style={{ accentColor: 'var(--c-primary)', marginTop: 3 }} />
                        <span>
                          <b style={{ display:'block', fontSize: '0.88rem', color: 'var(--c-text)' }}>{deliveryMethodLabel(code)}</b>
                          <small>{code === 'STANDARD'
                            ? 'Có thể ghép chuyến. Phí mỗi kiện bằng 60% phí giao nhanh trên cùng tuyến.'
                            : 'Ưu tiên điều phối, mục tiêu trong 120 phút kể từ khi xác nhận đơn đủ điều kiện.'}</small>
                          {COMMERCIAL_LIVE && estimate?.value?.fees?.[code] != null &&
                            <strong className="checkoutEstimatePrice">{money(estimate.value.fees[code])} dự kiến</strong>}
                        </span>
                      </label>
                    ))}
                  </div>
                  {COMMERCIAL_LIVE && <div className="checkoutEstimate" aria-label="Phí vận chuyển dự kiến">
                    {storedPin && !estimate && <small role="status">Đang tính phí cả hai gói…</small>}
                    {!storedPin && <small role="status">Lưu điểm giao đã ghim để xem phí dự kiến.</small>}
                    {(estimate?.error || estimate?.value?.reason) && <div className="checkoutSlotHelp">
                      <small role="status">{estimate.error || deliveryReason(estimate.value.reason)}</small>
                      <button type="button" className="secondary smallBtn" onClick={() => retryEstimate(value => value + 1)}>Tính lại phí dự kiến</button>
                    </div>}
                    {Boolean(estimate?.value?.shops?.length) && <ul className="checkout-parcels" aria-label="Phí dự kiến theo kiện">
                      {estimate.value.shops.map(shop => <li key={shop.shop_id}>
                        <strong>{shop.shop_name}</strong>
                        {shop.distance_source === 'ROAD' && <span>{Number(shop.distance_km).toLocaleString('vi-VN')} km · {shop.estimated_minutes} phút</span>}
                        <small>{shop.reason ? deliveryReason(shop.reason)
                          : `Tiêu chuẩn ${money(shop.fees.STANDARD)} · Giao nhanh ${money(shop.fees.EXPRESS)}`}</small>
                      </li>)}
                    </ul>}
                    {estimateFee != null && <small>Phí và thời gian thực tế được xác nhận theo khung giờ đã chọn.</small>}
                  </div>}
                </div>

                <div className="checkoutWideField">
                  <label htmlFor={fieldId('checkout-note')} style={{ display: 'block', fontSize: '0.82rem', fontWeight: 600, color: 'var(--c-muted)', marginBottom: 6 }}>Lời nhắn gửi kèm / Ghi chú giao hàng</label>
                  <textarea id={fieldId('checkout-note')} maxLength={DELIVERY_NOTE_LENGTH} aria-invalid={noteInvalid} value={note} onChange={e => setNote(e.target.value)} rows={2} placeholder="Ví dụ: Gọi trước khi giao, để hoa tại quầy lễ tân tầng 1..."
                    style={{ width: '100%', padding: '10px 14px', borderRadius: 10, border: '1px solid var(--c-border)', fontSize: '0.88rem', background: 'var(--c-canvas)', boxSizing: 'border-box' }} />
                </div>
              </div>
            </section>

            {/* Payment methods card */}
            <section style={{ background: 'var(--c-surface)', borderRadius: 'var(--r-xl)', padding: 28, border: '1px solid var(--c-border)', boxShadow: 'var(--shadow-card)' }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 20 }}>
                <div style={{ width: 36, height: 36, borderRadius: 10, background: 'var(--c-primary-light)', color: 'var(--c-primary)', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                  <CreditCard size={18} />
                </div>
                <div>
                  <h2 style={{ margin: 0, fontSize: '1.15rem', color: 'var(--c-botanical)', fontFamily: 'var(--font-display)' }}>Phương thức thanh toán</h2>
                  <small style={{ color: 'var(--c-muted)', fontSize: '0.78rem' }}>Chọn một phương thức đang khả dụng</small>
                </div>
              </div>

              {walletStatus === 'error' && <p role="alert">
                Chưa tải được thông tin ví. <button type="button" className="secondary" onClick={() => setWalletAttempt(x => x + 1)}>Tải lại số dư</button>
              </p>}
              <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                {(ACADEMIC_DEMO ? [
                  { id: 'DEMO', title: 'Thanh toán mô phỏng', desc: 'Chọn kết quả thử nghiệm sau khi đặt đơn. Không chuyển tiền.' },
                  {
                    id: 'WALLET',
                    title: `Ví điện tử AI FLOWER`,
                    badge: walletBadge,
                    disabled: walletStatus !== 'ready',
                    desc: 'Thanh toán tức thì từ ví mô phỏng, tự động hoàn tiền khi hủy đơn.',
                    icon: <WalletIcon size={18} style={{ color: 'var(--c-botanical)' }} />,
                    warn: isWalletInsufficient ? 'Số dư không đủ để thanh toán đơn hàng này. Vui lòng nạp thêm tiền.' : null
                  },
                  { id: 'COD', title: 'Thanh toán tiền mặt khi nhận hoa (COD)', desc: 'Trả tiền hoa và phí giao hàng cho tài xế một lần khi nhận hoa.', icon: <Truck size={18} style={{ color: 'var(--c-sage)' }} /> },
                ] : [
                  {
                    id: 'WALLET',
                    title: `Ví điện tử AI FLOWER`,
                    badge: walletBadge,
                    disabled: walletStatus !== 'ready' || !walletAllowed,
                    desc: COMMERCIAL_LIVE ? (walletAllowed ? 'Dùng số dư ví để thanh toán đơn đủ điều kiện.' : 'Thanh toán bằng ví chưa được mở. Số dư và lịch sử được giữ nguyên.') : 'Thanh toán tức thì, tự động hoàn tiền về ví khi hủy đơn.',
                    icon: <WalletIcon size={18} style={{ color: 'var(--c-botanical)' }} />,
                    warn: isWalletInsufficient ? (COMMERCIAL_LIVE ? 'Số dư không đủ. Hãy chọn phương thức thanh toán khác.' : 'Số dư không đủ để thanh toán đơn hàng này. Vui lòng nạp thêm tiền.') : null
                  },
                  {
                    id: 'COD',
                    title: 'Thanh toán tiền mặt khi nhận hoa (COD)',
                    desc: 'Trả tiền hoa và phí giao hàng cho tài xế một lần khi nhận hoa.',
                    icon: <Truck size={18} style={{ color: 'var(--c-sage)' }} />
                  },
                  { id: 'PAYOS', title: 'Chuyển khoản ngân hàng — payOS', desc: 'Quét mã VietQR dành riêng cho đơn hàng.', disabled: !payosAvailable },
                  ...(!COMMERCIAL_LIVE ? [
                    { id: 'MOMO', title: 'Ví MoMo', disabled: true },
                    { id: 'CARD', title: 'Thẻ ngân hàng', disabled: true },
                  ] : []),
                ]).map(opt => (
                  <label key={opt.id} style={{
                    padding: '16px 20px', borderRadius: 14,
                    border: `2px solid ${method === opt.id ? 'var(--c-primary)' : 'var(--c-border)'}`,
                    background: method === opt.id ? 'var(--c-primary-light)' : 'var(--c-canvas)',
                    cursor: opt.disabled ? 'not-allowed' : 'pointer', display: 'flex', gap: 14, alignItems: 'flex-start', transition: 'all 0.2s'
                  }}>
                    <input type="radio" name={fieldId('payMethod')} disabled={opt.disabled || Boolean(voucherMethod && opt.id !== voucherMethod)} checked={method === opt.id} onChange={() => setMethod(opt.id)} style={{ accentColor: 'var(--c-primary)', marginTop: 4 }} />
                    <div style={{ flex: 1 }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                        {opt.icon}
                        <b style={{ fontSize: '0.92rem', color: 'var(--c-text)' }}>{opt.title}</b>
                        {opt.disabled && <small style={{ color: 'var(--c-muted)' }}>Chưa khả dụng</small>}
                        {opt.badge && (
                          <span style={{ fontSize: '0.75rem', padding: '2px 8px', borderRadius: 12, background: isWalletInsufficient ? '#fee2e2' : 'var(--c-primary-glow)', color: isWalletInsufficient ? '#991b1b' : 'var(--c-primary)', fontWeight: 700 }}>
                            {opt.badge}
                          </span>
                        )}
                      </div>
                      <p style={{ margin: '4px 0 0', fontSize: '0.78rem', color: 'var(--c-muted)', lineHeight: 1.4 }}>{opt.desc}</p>
                      {opt.warn && (
                        <div style={{ marginTop: 6, color: '#c53030', fontSize: '0.78rem', fontWeight: 600, display: 'flex', alignItems: 'center', gap: 4 }}>
                          <AlertCircle size={13} /> {opt.warn}
                          <Link to="/wallet" style={{ color: 'var(--c-primary)', textDecoration: 'underline', marginLeft: 6 }}>Nạp tiền ngay</Link>
                        </div>
                      )}
                    </div>
                  </label>
                ))}
              </div>

              {message && (
                <div style={{ padding: '12px 16px', background: '#fff5f5', border: '1px solid #fed7d7', borderRadius: 10, color: '#c53030', fontSize: '0.88rem', marginTop: 16 }}>
                  {message}
                </div>
              )}
            </section>
          </div>

          {/* Sticky Summary Column */}
          <aside className="customerSummary" style={{ background: 'var(--c-surface)', borderRadius: 'var(--r-xl)', border: '1px solid var(--c-border)', boxShadow: 'var(--shadow-hover)', overflow: 'hidden' }}>
            <div style={{ background: 'linear-gradient(135deg, var(--c-botanical) 0%, var(--c-sage) 100%)', padding: '20px 24px' }}>
              <span style={{ fontSize: '0.68rem', letterSpacing: '0.08em', textTransform: 'uppercase', color: 'rgba(255,255,255,0.7)', fontWeight: 700 }}>TÓM TẮT ĐƠN HÀNG</span>
              <h3 style={{ margin: '2px 0 0', color: '#fff', fontSize: '1.15rem', fontFamily: 'var(--font-display)' }}>Chi tiết thanh toán</h3>
            </div>

            <div style={{ padding: '20px 24px', display: 'flex', flexDirection: 'column', gap: 14 }}>
              {/* Product items mini list */}
              <div style={{ display: 'flex', flexDirection: 'column', gap: 8, maxHeight: 180, overflowY: 'auto' }}>
                {checkoutCart.map(x => (
                  <div key={x.cartId} style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.85rem' }}>
                    <span style={{ color: 'var(--c-text)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', maxWidth: 200 }}>
                      {x.name} <small style={{ color: 'var(--c-muted)' }}>×{x.quantity}</small>
                    </span>
                    <b style={{ color: 'var(--c-text)' }}>{money(x.lineTotal)}</b>
                  </div>
                ))}
              </div>

              <div style={{ borderTop: '1px solid var(--c-border)', paddingTop: 12, display: 'flex', flexDirection: 'column', gap: 8 }}>
                <span>Phương thức giao: <b>{deliveryMethodLabel(deliveryType)}</b></span>
                <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.88rem' }}>
                  <span style={{ color: 'var(--c-muted)' }}>Tạm tính ({checkoutCart.length} món)</span>
                  <b style={{ color: 'var(--c-text)' }}>{money(quotedSubtotal)}</b>
                </div>

                <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.88rem' }}>
                  <span style={{ color: 'var(--c-muted)' }}>Phí vận chuyển</span>
                  <b role="status" style={{ color: deliveryFee == null ? 'var(--c-muted)' : 'var(--c-text)' }}>
                    {deliveryFee != null ? money(deliveryFee) : estimateFee != null ? `${money(estimateFee)} dự kiến` : !quoteAddressReady ? (COMMERCIAL_LIVE ? 'Cần điểm giao đã xác minh' : 'Cần địa chỉ có tọa độ')
                      : !slotAvailable ? 'Cần khung giờ khả dụng'
                      : quote || quoteError ? 'Chưa có báo giá' : 'Đang tính…'}
                  </b>
                </div>
                {quote?.eligible && !quoteExpired && Number.isFinite(quoteDeadline) && (
                  <small style={{ fontSize: '0.75rem', color: 'var(--c-muted)' }} role="status">
                    Báo giá hiệu lực 5 phút (tới {new Date(quoteDeadline).toLocaleTimeString('vi-VN', { hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Ho_Chi_Minh' })}, còn khoảng {quoteMinutesLeft} phút).
                  </small>
                )}
                {COMMERCIAL_LIVE && quote?.eligible && deliveryFee != null && Boolean(quote.shops?.length) &&
                  <ul className="checkout-parcels" aria-label="Báo phí theo kiện">{quote.shops.map(shop => <li key={shop.shop_id}>
                    <strong>{shop.shop_name}</strong><span>{money(shop.fee)}</span>
                    {shop.distance_source === 'ROAD' && (shop.distance_km != null || shop.estimated_minutes != null) &&
                      <small>{[
                        shop.distance_km == null ? '' : `${Number(shop.distance_km).toLocaleString('vi-VN')} km đường xe máy`,
                        shop.estimated_minutes == null ? '' : `Ước tính chạy xe ${shop.estimated_minutes} phút`,
                      ].filter(Boolean).join(' · ')}</small>}
                  </li>)}</ul>}
                {!COMMERCIAL_LIVE && quote?.eligible && deliveryFee != null && quote.shops?.map(shop => (
                  <div key={shop.shop_id} style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
                    <small style={{ overflowWrap: 'anywhere', minWidth: 0 }}>{shop.shop_name}</small><small>{money(shop.fee)}</small>
                  </div>
                ))}

                {!group && <label className="checkoutVoucher">Mã ưu đãi
                  <input value={voucherCode} placeholder="Nhập mã nếu có" maxLength={VOUCHER_LENGTH} autoComplete="off" onChange={e => setVoucherCode(e.target.value)} />
                </label>}
                {shippingHoldId && code && !group?.voucherPlanId && <label className="checkoutVoucher">Voucher toàn sàn của nhóm
                  <input value={platformVoucherInput} maxLength={VOUCHER_LENGTH} autoComplete="off"
                    onChange={e => setPlatformVoucherInput(e.target.value)} />
                </label>}
                {COMMERCIAL_LIVE && !shippingHoldId && walletAllowed && (quote?.loyalty_rate_vnd > 0 || loyaltyPoints) && (
                  <div className="checkoutVoucher">
                    <label htmlFor={fieldId('checkout-loyalty-points')}>Điểm thưởng muốn đổi</label>
                    <input id={fieldId('checkout-loyalty-points')} inputMode="numeric" value={loyaltyPoints} placeholder="0" maxLength={10}
                      aria-describedby={quote?.loyalty_rate_vnd > 0 ? fieldId('checkout-loyalty-limit') : undefined}
                      onChange={e => { if (/^\d*$/.test(e.target.value)) setLoyaltyPoints(e.target.value) }} />
                    {quote?.loyalty_rate_vnd > 0 && <small id={fieldId('checkout-loyalty-limit')}>Tối đa {quote.loyalty_limit_points} điểm · 1 điểm giảm {money(quote.loyalty_rate_vnd)}</small>}
                  </div>
                )}
                {Number(quote?.loyalty_discount_vnd) > 0 && <div>Giảm từ điểm thưởng <b>−{money(quote.loyalty_discount_vnd)}</b></div>}
                {code && !voucher && <small role="status">{currentPreview?.error || (quote?.eligible
                  ? 'Đang kiểm tra mã ưu đãi…' : 'Mã sẽ được kiểm tra khi có báo giá giao hàng.')}</small>}
                {minimumNotice && <small role="status">{minimumNotice}</small>}
                {voucher && (
                  <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.88rem', color: '#276749' }}>
                    <span>Giảm giá voucher ({voucher.code})</span>
                    <b>-{money(voucher.discount_amount)}</b>
                  </div>
                )}
                {(platformLayer || quote?.shipping_voucher) && <ul className="checkout-parcels" aria-label="Ưu đãi của nhóm">
                  {platformLayer && <li><span>Voucher toàn sàn ({platformLayer.code})</span>
                    <strong>−{money(platformLayer.discount_vnd)}</strong></li>}
                  {quote?.shipping_voucher && <li><span>Voucher cước ({quote.shipping_voucher.voucher_code})</span>
                    <strong>−{money(quote.shipping_voucher.shipping_discount_vnd)}</strong></li>}
                </ul>}
              </div>

              <div style={{ borderTop: '2px solid var(--c-border)', paddingTop: 12, display: 'flex', justifyContent: 'space-between', alignItems: 'baseline' }}>
                <span style={{ fontWeight: 700, color: 'var(--c-text)' }}>{deliveryFee == null && estimateFee != null ? 'Tổng dự kiến' : 'Tổng thanh toán'}</span>
                <strong style={{ fontSize: '1.35rem', color: 'var(--c-primary)', fontWeight: 800 }}>
                  {deliveryFee == null ? (estimateFee == null ? 'Chưa thể tính' : money(checkoutSubtotal + Number(estimateFee))) : totalReady ? money(finalTotal) : 'Chưa xác nhận'}
                </strong>
              </div>

              {(quoteError || (quote && !quote.eligible)) && <div role="status" className="settingsNotice">
                <span>{quoteError || (quote?.reason === 'DESTINATION_UNVERIFIED'
                  ? 'Hãy chọn địa chỉ đã được xác minh. Bạn có thể lưu địa chỉ trong phần tài khoản và liên hệ hỗ trợ để xác minh.'
                  : quote?.reason === 'PICKUP_UNVERIFIED'
                    ? 'Điểm lấy hàng của shop đang chờ xác minh.'
                    : deliveryReason(quote?.reason, 'Chưa thể báo phí giao cho địa chỉ và khung giờ đã chọn.'))}</span>
                <button type="button" className="secondary smallBtn" onClick={() => setQuoteAttempt(x => x + 1)}>Tính lại phí giao</button>
              </div>}
              {quoteNeedsReview && totalReady && <div className="settingsNotice" role="status">
                Báo giá mới đã tải. Hãy kiểm tra tổng thanh toán trước khi tiếp tục.
                <button type="button" className="secondary" onClick={() => setQuoteNeedsReview(false)}>Xác nhận báo giá mới</button>
              </div>}
              {deliveryFee != null && Number.isFinite(finalTotal) && finalTotal <= 0 && <p role="status">
                Đơn cần có tổng thanh toán lớn hơn 0 ₫. Hãy giảm ưu đãi hoặc điểm đổi.
              </p>}
              {noteInvalid && <p role="alert">Ghi chú tối đa 2.000 ký tự. Hãy bỏ ký tự không được hỗ trợ nếu có.</p>}
              {!slotAvailable && <p role="status">Chọn ngày và khung giờ còn chỗ để đặt hàng.</p>}
              {COMMERCIAL_LIVE && !quoteAddressReady && <div className="settingsNotice" role="status">
                <span>{addressId ? 'Điểm giao cần xác minh trước khi tính phí.' : 'Lưu điểm giao để tính phí.'}</span>
                <a href={'#' + fieldId('checkout-shipping-address')}>Xem thông tin nhận hàng</a>
              </div>}
              {slotAvailable && quoteAddressReady && !quote && !quoteError && <p role="status">Đang tính phí giao hàng…</p>}
              {COMMERCIAL_LIVE && selectedSlots?.checkout_allowed === false && <p role="status">Tài khoản này chưa được phép đặt hàng trong đợt thử nghiệm.</p>}
              <button
                disabled={orderActionDisabled || group?.voucherBlocked}
                onClick={placeOrder}
                style={{
                  width: '100%', padding: '16px', borderRadius: 12, border: 'none',
                  background: orderActionDisabled ? 'var(--c-border)' : 'linear-gradient(135deg, var(--c-primary) 0%, var(--c-primary-dark) 100%)',
                  color: orderActionDisabled ? 'var(--c-muted)' : '#fff', fontWeight: 800, fontSize: '1rem',
                  cursor: orderActionDisabled ? 'not-allowed' : 'pointer',
                  boxShadow: orderActionDisabled ? 'none' : '0 8px 24px var(--c-primary-glow)',
                  transition: 'all 0.2s', marginTop: 6
                }}>
                {busy ? 'Đang khởi tạo đơn...' : `Xác nhận đặt hàng (${checkoutCart.length} món)`}
              </button>

              <Link to="/cart" style={{ textAlign: 'center', fontSize: '0.85rem', color: 'var(--c-muted)', textDecoration: 'none', display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 4 }}>
                <ArrowLeft size={14} /> Quay lại giỏ hàng
              </Link>

            </div>
          </aside>
        </div>
        </fieldset>
      </div>
    </Container>
  )
}

export default function Checkout(){
  const [params]=useSearchParams()
  if (params.get('fulfillment') === 'mixed') return <MixedCheckout Internal={InternalCheckout} External={ExternalCheckout}/>
  return params.get('fulfillment')==='external'?<ExternalCheckout/>:<InternalCheckout/>
}
