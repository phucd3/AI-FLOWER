import assert from 'node:assert/strict'
import test from 'node:test'
import jsQR from 'jsqr'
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

test('an independent scanner decodes the displayed VietQR SVG exactly', () => {
  const payload = '00020101021238570010A00000072701270006970422011311336666888802089999888853037045405662005802VN62230819AIFLOWER FIXTURE 016304BE36'
  const qr = qrSvgPath(payload)
  const scale = 5
  const pixels = qr.viewBoxSize * scale
  const rgba = new Uint8ClampedArray(pixels * pixels * 4).fill(255)
  for (const [, column, row] of qr.path.matchAll(/M(\d+),(\d+)h1v1h-1z/g)) {
    for (let y = Number(row) * scale; y < (Number(row) + 1) * scale; y++) {
      for (let x = Number(column) * scale; x < (Number(column) + 1) * scale; x++) {
        const offset = (y * pixels + x) * 4
        rgba.fill(0, offset, offset + 3)
      }
    }
  }
  assert.equal(jsQR(rgba, pixels, pixels)?.data, payload)
})
