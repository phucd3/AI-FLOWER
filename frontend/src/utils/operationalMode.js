export function walletSpendingAvailable(commercial, mode, status) {
  if (!commercial) return true
  if (status !== 'ready' || typeof mode?.demo_read_only !== 'boolean') return false
  if (mode.demo_read_only) return false
  // Only the historical contract omits operations. A present malformed or
  // contradictory capability object must never enable a financial mutation.
  if (!Object.prototype.hasOwnProperty.call(mode, 'operations')) return true
  return mode.operations?.operational_guard === false && mode.operations?.wallet_spending === true
}

export function operationalNotice(mode, status) {
  if (status === 'error') return 'Chưa kiểm tra được trạng thái vận hành. Hãy tải lại trước khi thực hiện giao dịch.'
  if (mode?.demo_read_only || !mode?.operations?.operational_guard) return ''
  if (mode.operations.cod_checkout === true) return 'Đang mở đặt hàng COD và giao hàng. Ví, payOS và các chức năng chi tiền chưa được mở.'
  return 'Đã mở quản lý tài khoản, danh mục, tồn kho và hỗ trợ. Đặt hàng, giao hàng và giao dịch tài chính chưa được mở.'
}

export function financialActionsAvailable(commercial, mode, status) {
  if (!commercial) return true
  if (status !== 'ready' || mode?.demo_read_only !== false) return false
  if (!Object.prototype.hasOwnProperty.call(mode, 'operations')) return true
  return mode.operations?.operational_guard === false && mode.operations?.financial_decisions === true
}

export function codCheckoutAvailable(commercial, mode, status) {
  if (!commercial) return true
  if (status !== 'ready' || mode?.demo_read_only !== false) return false
  if (!Object.prototype.hasOwnProperty.call(mode, 'operations')) return true
  return mode.operations?.operational_guard === true && mode.operations?.cod_checkout === true
}
