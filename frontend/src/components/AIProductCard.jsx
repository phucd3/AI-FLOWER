import { useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { ChevronRight, GitCompare, Package, Sparkles, Star, Truck } from 'lucide-react'
import { formatMoney } from '../services/aiService'
import { getAIEligibility, unitLabel } from '../utils/aiEligibility'
import SoldQuantity from './SoldQuantity'
import { useStore } from '../context/StoreContext'
import { productSoldEvidence, materialLabel } from '../utils/storefrontProduct'

export default function AIProductCard({ p, compact = false, onAdd, onCompare }) {
  const { products, user, storefrontMode } = useStore() || {}
  const storeProduct = products?.find(item => item.id === p.id)
  const sold = productSoldEvidence(p, storeProduct)
  const imageUrl = p.image_url || (p.image_urls && p.image_urls[0]) || storeProduct?.image_url || (storeProduct?.image_urls && storeProduct.image_urls[0]) || null
  const [imgFailed, setImgFailed] = useState(false)
  const addInFlight = useRef(false)
  const [adding, setAdding] = useState(false)
  const [addError, setAddError] = useState('')
  const [addNotice, setAddNotice] = useState('')
  const selection = {
    variantId: p.selected_variant_id ?? '',
    quantity: p.requested_quantity ?? '',
    unit: p.requested_unit ?? '',
  }
  const eligibility = getAIEligibility(p, selection)
  const customerCopy = value => String(value || '').replace(/\bAPI\b/g, 'hệ thống').replace(/\bvariant\b/gi, 'biến thể')
  const eligibilityLabel = eligibility.label === 'Chưa đủ điều kiện theo API' ? 'Cần kiểm tra mẫu và ngày giao' : customerCopy(eligibility.label)
  const selectedVariant = p.variants?.find(v => String(v.id) === String(p.selected_variant_id))
  const orderQuantity = p.selected_variant_order_quantity
  const canAdd = user?.role === 'CUSTOMER' && storefrontMode?.demo_read_only !== true
    && eligibility.canAddToCart && Boolean(selectedVariant) && Number.isInteger(Number(orderQuantity)) && Number(orderQuantity) > 0

  const addSelectedVariant = async event => {
    if (!canAdd || !onAdd || addInFlight.current || event.detail > 1) return
    addInFlight.current = true
    setAdding(true)
    setAddError('')
    setAddNotice('')
    try {
      const result = await onAdd(p, selectedVariant, [], Number(orderQuantity))
      setAddNotice(result?.refreshed ? 'Đã thêm vào giỏ.' : 'Đã ghi vào giỏ. Hãy mở giỏ để kiểm tra.')
    } catch (error) {
      setAddError(error.status === 409 ? error.message : 'Chưa xác nhận được việc thêm. Hãy kiểm tra giỏ trước khi thử lại.')
    } finally {
      addInFlight.current = false
      setAdding(false)
    }
  }

  const matchedVariantId = p.selected_variant_id || p.displayVariantId || null
  const detailPath = matchedVariantId ? `/product/${p.id}?variant=${encodeURIComponent(matchedVariantId)}` : `/product/${p.id}`
  const hasMadeToOrder = (p.variants || []).some(v => v.availability_type === 'MADE_TO_ORDER')
  const hasPreorder = (p.variants || []).some(v => v.availability_type === 'PRE_ORDER')
  const hasKnownStock = Boolean(p.variants?.length) && p.variants.every(v => v.stock_quantity != null && Number.isFinite(Number(v.stock_quantity)) && Number(v.stock_quantity) >= 0)
  const stockLabel = hasKnownStock && Number.isFinite(p.stock) && p.stock > 0 ? `${p.stock} sản phẩm`
    : hasMadeToOrder ? 'Làm theo đơn' : hasPreorder ? 'Có lựa chọn đặt trước'
      : hasKnownStock && p.stock === 0 ? 'Hết hàng có sẵn' : 'Chưa xác minh tồn kho'
  const priceLabel = p.displayPrice != null
    ? formatMoney(p.displayPrice)
    : (p.minPrice === p.maxPrice ? formatMoney(p.minPrice) : `${formatMoney(p.minPrice)} – ${formatMoney(p.maxPrice)}`)

  return <div className={`chatProduct ${compact ? 'compactProduct' : 'richProduct'}`} data-testid="ai-product-card">
    {p.material_type&&<small>{materialLabel(p.material_type)}</small>}
    <div className="chatProductTop">
      <Link to={detailPath} className="chatProductMain">
        {imageUrl && !imgFailed ? (
          <div className="chatProductThumbWrap">
            <img className="chatProductThumb" src={imageUrl} alt={p.name} onError={() => setImgFailed(true)} />
          </div>
        ) : (
          <span className="chatProductEmoji">{p.emoji || '🌸'}</span>
        )}
        <div className="chatProductInfo"><b>{p.name}</b><small>{p.shop}</small></div>
      </Link>
    </div>
    <SoldQuantity value={sold.value} status={sold.status}/>
    <div className="chatMetaGrid">
      <div><strong>{priceLabel}</strong><small>{p.selected_variant_name || p.displayVariant?.name || (p.variants?.length > 1 ? `${p.variants.length} biến thể` : 'Khoảng giá')}</small></div>
      <div>{p.reviews > 0 && p.rating != null ? <><strong><Star size={12} fill="currentColor"/> {p.rating}</strong><small>{p.reviews} đánh giá</small></> : <small>Chưa có đánh giá</small>}</div>
      <div><strong><Truck size={12}/> {p.deliveryLabel}</strong><small>Ngày giao</small></div>
      {!compact && <div><strong><Package size={12}/> {stockLabel}</strong><small>Tồn tổng tham khảo</small></div>}
    </div>
    {!compact && p.recommendationReason && <div className="reason"><Sparkles size={11}/> {p.recommendationReason}</div>}
    {eligibility.canAddToCart ? (
      <div className="aiEligibility confirmed" role="status" aria-live="polite">
        <b>{eligibilityLabel}</b>
        <small>{customerCopy(eligibility.message)}</small>
        {p.selected_variant_name && <small>{`${p.selected_variant_name} · Số lượng đặt ${orderQuantity ?? '—'} · ${unitLabel(p.requested_unit)}`}</small>}
      </div>
    ) : compact ? (
      <div className="aiEligibility compactEligibility" role="status" aria-live="polite">
        <small>{eligibility.label === 'Chưa xác minh' || eligibility.label === 'Chưa xác minh khả năng đặt hàng' ? 'Chọn mẫu & ngày giao tại trang chi tiết' : eligibilityLabel}</small>
      </div>
    ) : (
      <details className="aiEligibility">
        <summary>{eligibilityLabel}</summary>
        <small>{customerCopy(eligibility.message)}</small>
        {p.selected_variant_name && <small>{`${p.selected_variant_name} · Số lượng đặt ${orderQuantity ?? '—'} · ${unitLabel(p.requested_unit)}`}</small>}
      </details>
    )}
    <div className="chatProductActions">
      <Link className="chatDetail" to={detailPath}>Xem chi tiết <ChevronRight size={13}/></Link>
      {onCompare && <button type="button" className="chatCompare" onClick={() => onCompare(p)} aria-label={`So sánh ${p.name}`}><GitCompare size={13}/> So sánh</button>}
      {canAdd && onAdd && <button className="primary" type="button" onClick={addSelectedVariant} disabled={adding}>
        {adding ? 'Đang thêm vào giỏ…' : 'Thêm vào giỏ'}
      </button>}
    </div>
    {addError && <div className="formError" role="alert">{addError}</div>}
    {addNotice && <small role="status">{addNotice}</small>}
  </div>
}
