export function deliveryPhotoPhaseLabel(phase) {
  if (phase === 'PICKUP') return 'Ảnh nhận hàng tại shop'
  if (phase === 'DELIVERY') return 'Ảnh giao hàng'
  if (phase === 'FAILED_CALL') return 'Bằng chứng liên hệ người nhận'
  if (phase === 'RETURN_TO_SHOP') return 'Bằng chứng trả hoa về shop'
  return 'Không xác định loại ảnh'
}
