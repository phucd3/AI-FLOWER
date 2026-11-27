/**
 * MIS data boundary.
 * The only wired source is an explicitly empty DEMO source. This module does
 * not import the API client, read the legacy catalog fixture, or write data.
 */
import { BASELINE_SIMULATED_DATASET } from './misDemoScenarios.js'

export const DEMO_MIS_DATASET = Object.freeze({
  sourceMode: 'DEMO',
  sourceStatus: 'NOT_CONFIGURED',
  provenance: 'No order, product, or shop MIS dataset is configured for this demo.',
  currencyCode: null,
  minorUnitScale: null,
  orders: null,
  orderItems: null,
  products: null,
  shops: null,
})

export const SIMULATED_MIS_DATASET = BASELINE_SIMULATED_DATASET

export function loadMISDataset(sourceMode = (typeof import.meta !== 'undefined' && import.meta?.env?.VITE_MIS_DATA_SOURCE) || 'DEMO') {
  if (sourceMode === 'SIMULATED' || sourceMode === 'DEMO_SIMULATED') {
    return BASELINE_SIMULATED_DATASET
  }
  if (sourceMode !== 'DEMO') {
    throw new Error(`MIS source is not configured: ${sourceMode}`)
  }
  return DEMO_MIS_DATASET
}

const parseMinorAmount = (value, scale) => {
  if (value === null || value === undefined || typeof value === 'string' && value.trim() === '') return null
  const text = String(value).trim()
  const match = text.match(/^(0|[1-9]\d*)(?:\.(\d+))?$/)
  if (!match || (match[2]?.length || 0) > scale) return null
  const fraction = (match[2] || '').padEnd(scale, '0')
  return BigInt(`${match[1]}${fraction}`)
}

const formatMinorAmount = (value, scale) => {
  const digits = value.toString().padStart(scale + 1, '0')
  if (scale === 0) return digits
  return `${digits.slice(0, -scale)}.${digits.slice(-scale)}`
}

const roundAverage = (total, count) => {
  const divisor = BigInt(count)
  const quotient = total / divisor
  const remainder = total % divisor
  return remainder * 2n >= divisor ? quotient + 1n : quotient
}

const countActive = (rows, idKey) => {
  if (!Array.isArray(rows)) return null
  const ids = rows.map(row => row[idKey])
  if (ids.some(id => id === null || id === undefined || id === '') || new Set(ids.map(String)).size !== ids.length) return null
  if (rows.some(row => !['ACTIVE', 'INACTIVE', 'HIDDEN'].includes(row.status))) return null
  return rows.filter(row => row.status === 'ACTIVE').length
}

/**
 * Summarize a normalized, explicitly selected dataset. `total_amount` is
 * treated as completed paid order value, not accounting revenue. Product
 * line totals are gross of any order-level discount/refund allocation.
 */
export function summarizeMIS(dataset) {
  const ordersAvailable = Array.isArray(dataset?.orders)
  const orders = ordersAvailable ? dataset.orders : []
  const orderIds = orders.map(order => order.id)
  const ordersHaveUniqueIds = ordersAvailable
    && orderIds.every(id => id !== null && id !== undefined && id !== '')
    && new Set(orderIds.map(String)).size === orderIds.length
  const currencyCode = /^[A-Z]{3}$/.test(dataset?.currencyCode || '') ? dataset.currencyCode : null
  const minorUnitScale = Number.isInteger(dataset?.minorUnitScale)
    && dataset.minorUnitScale >= 0 && dataset.minorUnitScale <= 4
    ? dataset.minorUnitScale
    : null
  const moneySemanticsAvailable = Boolean(currencyCode) && minorUnitScale !== null
  const orderById = new Map(orders.map(order => [String(order.id), order]))
  const completedPaidOrders = ordersHaveUniqueIds ? orders.filter(order =>
    order.status === 'DELIVERED' && order.payment_status === 'PAID',
  ) : []
  const completedOrderAmounts = completedPaidOrders.map(order =>
    moneySemanticsAvailable ? parseMinorAmount(order.total_amount, minorUnitScale) : null,
  )
  const completedPaidMinorValue = ordersHaveUniqueIds && moneySemanticsAvailable
    ? completedOrderAmounts.every(value => value !== null)
      ? completedOrderAmounts.reduce((sum, value) => sum + value, 0n)
      : null
    : null

  let statusCounts = null
  if (ordersHaveUniqueIds) {
    statusCounts = orders.reduce((counts, order) => {
      const status = String(order.status || 'UNKNOWN')
      counts[status] = (counts[status] || 0) + 1
      return counts
    }, {})
  }

  let topProducts = null
  if (ordersHaveUniqueIds && Array.isArray(dataset.orderItems)) {
    const products = new Map()
    let complete = true
    for (const item of dataset.orderItems) {
      const order = orderById.get(String(item.order_id))
      if (!order) {
        complete = false
        continue
      }
      if (order.status !== 'DELIVERED' || order.payment_status !== 'PAID') continue
      const quantity = parseMinorAmount(item.quantity, 0)
      const lineValue = moneySemanticsAvailable ? parseMinorAmount(item.line_total, minorUnitScale) : null
      if (((item.product_id === null || item.product_id === undefined || item.product_id === '')
        && !item.product_name) || quantity === null || lineValue === null) {
        complete = false
        continue
      }
      const key = String(item.product_id ?? item.product_name ?? 'UNKNOWN')
      const current = products.get(key) || {
        product_id: item.product_id ?? null,
        product_name: item.product_name || 'Sản phẩm không tên',
        quantity: 0,
        gross_line_value_before_order_adjustments: 0n,
      }
      current.quantity += Number(quantity)
      current.gross_line_value_before_order_adjustments += lineValue
      products.set(key, current)
    }
    topProducts = complete
      ? [...products.values()].sort(
        (left, right) => right.quantity - left.quantity || (
          left.gross_line_value_before_order_adjustments === right.gross_line_value_before_order_adjustments
            ? 0
            : left.gross_line_value_before_order_adjustments > right.gross_line_value_before_order_adjustments ? -1 : 1
        ),
      ).map(product => ({
        ...product,
        gross_line_value_before_order_adjustments: formatMinorAmount(
          product.gross_line_value_before_order_adjustments,
          minorUnitScale,
        ),
      }))
      : null
  }

  return {
    sourceMode: dataset?.sourceMode || 'UNKNOWN',
    sourceStatus: dataset?.sourceStatus || 'UNKNOWN',
    provenance: dataset?.provenance || '',
    orderCount: ordersHaveUniqueIds ? orders.length : null,
    statusCounts,
    completedPaidOrderCount: ordersHaveUniqueIds ? completedPaidOrders.length : null,
    currencyCode: moneySemanticsAvailable ? currencyCode : null,
    completedPaidOrderValue: completedPaidMinorValue !== null
      ? formatMinorAmount(completedPaidMinorValue, minorUnitScale)
      : null,
    averageCompletedPaidOrderValue: completedPaidOrders.length && completedPaidMinorValue !== null
      ? formatMinorAmount(roundAverage(completedPaidMinorValue, completedPaidOrders.length), minorUnitScale)
      : null,
    productCount: countActive(dataset?.products, 'id'),
    shopCount: countActive(dataset?.shops, 'id'),
    topProducts,
  }
}
