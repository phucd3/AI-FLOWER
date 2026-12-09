export function purchaseLimit(variant) {
  if (!variant || variant.is_active === false) return 0
  if (variant.availability_type === 'IN_STOCK') {
    const stock = Number(variant.stock_quantity)
    return Number.isSafeInteger(stock) && stock > 0 ? stock : 0
  }
  return ['PRE_ORDER', 'MADE_TO_ORDER'].includes(variant.availability_type) ? Infinity : 0
}

export function variantPrice(variant) {
  const price = Number(variant?.price)
  return Number.isFinite(price) && price > 0 ? price : null
}

export function productPrice(product) {
  const prices = (product.variants || []).filter(variant => purchaseLimit(variant) > 0)
    .map(variantPrice).filter(price => price !== null)
  return prices.length ? { min: Math.min(...prices), max: Math.max(...prices) } : null
}

export function formatProductPrice(price) {
  return price == null ? 'Chưa có giá mua' : price.toLocaleString('vi-VN') + 'đ'
}

export function soldQuantity(value) {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0 ? value : null
}

export function soldQuantityLabel(value, status) {
  const quantity = soldQuantity(value)
  if (status==='UNAVAILABLE') return 'Đã bán: chưa đủ dữ liệu xác minh'
  if (status==='PARTIAL') return `Đã xác minh ${quantity?.toLocaleString('vi-VN')||0} đã bán`
  return quantity == null ? 'Đã bán: chưa xác định' : `Đã bán ${quantity.toLocaleString('vi-VN')}`
}
