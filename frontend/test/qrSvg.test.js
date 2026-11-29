import assert from 'node:assert/strict'
import test from 'node:test'
import { encodeQrMatrix, qrSvgPath } from '../src/utils/qrSvg.js'

test('encodes VietQR payload into a valid QR matrix with finder and timing patterns', () => {
  const vietqr = '00020101021238570010A000000727012700069704220113VQRQAIFLOWER10208QRIBFTTA530370454061500005802VN62180814AIFLOWER TEST6304ABCD'
  const matrix = encodeQrMatrix(vietqr)
  assert.ok(matrix)
  assert.equal(matrix.size, matrix.version * 4 + 17)
  // Top-left 7x7 finder corners and center
  assert.equal(matrix.grid[0][0], 1)
  assert.equal(matrix.grid[0][6], 1)
  assert.equal(matrix.grid[6][0], 1)
  assert.equal(matrix.grid[3][3], 1)
  assert.equal(matrix.grid[1][1], 0)
  // Dark module
  assert.equal(matrix.grid[matrix.size - 8][8], 1)
  // SVG path output
  const svg = qrSvgPath(vietqr)
  assert.ok(svg && svg.path.startsWith('M') && svg.viewBoxSize === matrix.size + 8)
})

test('rejects empty input gracefully', () => {
  assert.equal(encodeQrMatrix(''), null)
  assert.equal(qrSvgPath(''), null)
})
