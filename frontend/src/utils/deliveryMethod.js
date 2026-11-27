export function deliveryMethodLabel(code) {
  switch (String(code ?? '').trim().toUpperCase()) {
    case 'STANDARD':
    case 'SCHEDULED':
      return 'Giao tiêu chuẩn'
    case 'EXPRESS':
    case 'FAST':
      return 'Giao nhanh'
    default:
      return 'Chưa xác định phương thức giao'
  }
}
