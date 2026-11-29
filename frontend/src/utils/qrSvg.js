import QRCode from 'qrcode'

export function encodeQrMatrix(text) {
  if (typeof text !== 'string' || !text.length) return null

  try {
    const { modules, version, maskPattern } = QRCode.create(text, { errorCorrectionLevel: 'M' })
    const { size, data } = modules
    const grid = Array.from({ length: size }, (_, row) => data.subarray(row * size, (row + 1) * size))
    return { size, version, mask: maskPattern, grid }
  } catch {
    return null
  }
}

export function qrSvgPath(text, quietZone = 4) {
  const matrix = encodeQrMatrix(text)
  if (!matrix) return null

  const parts = []
  matrix.grid.forEach((row, y) => {
    row.forEach((module, x) => {
      if (module) parts.push(`M${x + quietZone},${y + quietZone}h1v1h-1z`)
    })
  })
  return {
    viewBoxSize: matrix.size + quietZone * 2,
    path: parts.join(''),
    size: matrix.size,
    version: matrix.version,
  }
}
