import { CART_INTEGER_MAX } from './cartCheckout.js'
import { purchaseLimit, variantPrice } from './storefrontProduct.js'

export function quickAddVariants(product) {
  return (product.variants || []).filter(variant =>
    Number.isSafeInteger(variant.id) && variant.id > 0 && purchaseLimit(variant) > 0 && variantPrice(variant) !== null
  )
}

export function quickAddQuantity(raw, product, variant, cart) {
  if (!variant) return { quantity: null, error: 'Hãy chọn một mẫu còn có thể đặt.' }
  const quantity = /^[0-9]{1,10}$/.test(raw) ? Number(raw) : 0
  if (quantity < 1 || quantity > CART_INTEGER_MAX) {
    return { quantity: null, error: 'Số lượng phải là số nguyên dương và không vượt giới hạn của giỏ.' }
  }

  const existing = cart.filter(item => item.productId === product.id && item.variantId === variant.id)
    .reduce((total, item) => total + item.quantity, 0)
  if (quantity + existing > Math.min(CART_INTEGER_MAX, purchaseLimit(variant))) {
    return { quantity: null, error: 'Số lượng vượt mức còn có thể thêm, tính cả sản phẩm đã có trong giỏ.' }
  }
  return { quantity, error: '' }
}

export function catalogCardDescription(product, academic) {
  if (!academic) return product.description
  // The Academic catalog has a shared fixture description. Show recorded
  // product attributes without inferring a flower variety, color or occasion.
  return [...new Set([product.flower_type, product.color]
    .filter(value => typeof value === 'string' && value.trim())
    .map(value => value.trim()))].join(' · ')
}
