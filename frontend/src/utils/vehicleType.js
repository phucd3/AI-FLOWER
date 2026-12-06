const vehicleTypes = { MOTORBIKE: 'Xe máy', MOTORCYCLE: 'Xe máy', BICYCLE: 'Xe đạp', CAR: 'Ô tô' }

export function vehicleTypeLabel(value) {
  const name = String(value ?? '').trim()
  return vehicleTypes[name.toUpperCase()] || name || 'Chưa cập nhật phương tiện'
}
