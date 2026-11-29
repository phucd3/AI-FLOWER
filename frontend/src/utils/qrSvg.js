// Pure-JS ISO/IEC 18004 QR Code (Byte mode, EC Level M, Versions 1-16) SVG path generator.
// Used for rendering VietQR payloads locally without external QR image requests.

const EXP = new Uint8Array(512)
const LOG = new Uint8Array(256)
for (let i = 0, x = 1; i < 255; i++) {
  EXP[i] = x
  EXP[i + 255] = x
  LOG[x] = i
  x = (x << 1) ^ (x & 128 ? 0x11d : 0)
}

function gfMul(a, b) {
  return a === 0 || b === 0 ? 0 : EXP[LOG[a] + LOG[b]]
}

function rsGenerator(degree) {
  let poly = [1]
  for (let i = 0; i < degree; i++) {
    const next = new Array(poly.length + 1).fill(0)
    const root = EXP[i]
    for (let j = 0; j < poly.length; j++) {
      next[j] ^= poly[j]
      next[j + 1] ^= gfMul(poly[j], root)
    }
    poly = next
  }
  return poly
}

function rsRemainder(data, ecCount) {
  const gen = rsGenerator(ecCount)
  const buf = new Uint8Array(data.length + ecCount)
  buf.set(data)
  for (let i = 0; i < data.length; i++) {
    const factor = buf[i]
    if (factor === 0) continue
    for (let j = 0; j < gen.length; j++) {
      buf[i + j] ^= gfMul(gen[j], factor)
    }
  }
  return buf.slice(data.length)
}

// [version, ecPerBlock, [[count, dataWords], ...]] for Error Correction Level M
const VERSION_SPEC_M = [
  null,
  [1, 10, [[1, 16]]],
  [2, 16, [[1, 28]]],
  [3, 26, [[1, 44]]],
  [4, 18, [[2, 32]]],
  [5, 24, [[2, 43]]],
  [6, 16, [[4, 27]]],
  [7, 18, [[4, 31]]],
  [8, 22, [[2, 38], [2, 39]]],
  [9, 22, [[3, 36], [2, 37]]],
  [10, 26, [[4, 43], [1, 44]]],
  [11, 30, [[1, 50], [4, 51]]],
  [12, 22, [[6, 36], [2, 37]]],
  [13, 22, [[8, 37], [1, 38]]],
  [14, 24, [[4, 40], [5, 41]]],
  [15, 24, [[5, 41], [5, 42]]],
  [16, 28, [[7, 45], [3, 46]]],
]

const ALIGNMENT_POS = [
  [], [], [6, 18], [6, 22], [6, 26], [6, 30], [6, 34],
  [6, 22, 38], [6, 24, 42], [6, 26, 46], [6, 28, 50],
  [6, 30, 54], [6, 32, 58], [6, 34, 62], [6, 26, 46, 66],
  [6, 26, 48, 70], [6, 26, 50, 74],
]

function bchFormat(bits5) {
  let d = bits5 << 10
  const g = 0x537
  for (let i = 14; i >= 10; i--) {
    if ((d >> i) & 1) d ^= g << (i - 10)
  }
  return ((bits5 << 10) | d) ^ 0x5412
}

function bchVersion(version) {
  let d = version << 12
  const g = 0x1f25
  for (let i = 17; i >= 12; i--) {
    if ((d >> i) & 1) d ^= g << (i - 12)
  }
  return (version << 12) | d
}

function chooseVersion(byteLen) {
  for (let v = 1; v < VERSION_SPEC_M.length; v++) {
    const [, , groups] = VERSION_SPEC_M[v]
    const totalDataBytes = groups.reduce((s, [c, k]) => s + c * k, 0)
    const headerBits = 4 + (v <= 9 ? 8 : 16)
    const capacity = Math.floor((totalDataBytes * 8 - headerBits) / 8)
    if (byteLen <= capacity) return v
  }
  return null
}

function buildCodewords(bytes, version) {
  const [, ecPerBlock, groups] = VERSION_SPEC_M[version]
  const totalDataBytes = groups.reduce((s, [c, k]) => s + c * k, 0)
  const bits = []
  const pushBits = (val, len) => {
    for (let i = len - 1; i >= 0; i--) bits.push((val >> i) & 1)
  }
  pushBits(0b0100, 4) // Byte mode
  pushBits(bytes.length, version <= 9 ? 8 : 16)
  for (const b of bytes) pushBits(b, 8)
  const maxBits = totalDataBytes * 8
  pushBits(0, Math.min(4, maxBits - bits.length))
  while (bits.length % 8 !== 0) bits.push(0)
  const data = []
  for (let i = 0; i < bits.length; i += 8) {
    let byte = 0
    for (let j = 0; j < 8; j++) byte = (byte << 1) | bits[i + j]
    data.push(byte)
  }
  for (let pad = 0; data.length < totalDataBytes; pad++) {
    data.push(pad % 2 === 0 ? 0xec : 0x11)
  }

  const dataBlocks = []
  const ecBlocks = []
  let offset = 0
  for (const [count, k] of groups) {
    for (let i = 0; i < count; i++) {
      const block = Uint8Array.from(data.slice(offset, offset + k))
      offset += k
      dataBlocks.push(block)
      ecBlocks.push(rsRemainder(block, ecPerBlock))
    }
  }
  const interleaved = []
  const maxK = Math.max(...dataBlocks.map(b => b.length))
  for (let i = 0; i < maxK; i++) {
    for (const b of dataBlocks) if (i < b.length) interleaved.push(b[i])
  }
  for (let i = 0; i < ecPerBlock; i++) {
    for (const b of ecBlocks) interleaved.push(b[i])
  }
  return interleaved
}

function createMatrix(version) {
  const size = version * 4 + 17
  const modules = Array.from({ length: size }, () => new Uint8Array(size))
  const reserved = Array.from({ length: size }, () => new Uint8Array(size))

  const setModule = (r, c, dark) => {
    modules[r][c] = dark ? 1 : 0
    reserved[r][c] = 1
  }

  const placeFinder = (top, left) => {
    for (let r = -1; r <= 7; r++) {
      for (let c = -1; c <= 7; c++) {
        const rr = top + r
        const cc = left + c
        if (rr < 0 || rr >= size || cc < 0 || cc >= size) continue
        const inBox = r >= 0 && r <= 6 && c >= 0 && c <= 6
        const border = r === 0 || r === 6 || c === 0 || c === 6
        const center = r >= 2 && r <= 4 && c >= 2 && c <= 4
        setModule(rr, cc, inBox && (border || center))
      }
    }
  }

  placeFinder(0, 0)
  placeFinder(0, size - 7)
  placeFinder(size - 7, 0)

  const align = ALIGNMENT_POS[version]
  for (const r of align) {
    for (const c of align) {
      if (reserved[r][c]) continue
      for (let dr = -2; dr <= 2; dr++) {
        for (let dc = -2; dc <= 2; dc++) {
          const dark = Math.abs(dr) === 2 || Math.abs(dc) === 2 || (dr === 0 && dc === 0)
          setModule(r + dr, c + dc, dark)
        }
      }
    }
  }

  for (let i = 8; i < size - 8; i++) {
    const dark = i % 2 === 0
    if (!reserved[6][i]) setModule(6, i, dark)
    if (!reserved[i][6]) setModule(i, 6, dark)
  }
  setModule(size - 8, 8, true)

  for (let i = 0; i < 9; i++) {
    if (i !== 6) {
      reserved[8][i] = 1
      reserved[i][8] = 1
    }
  }
  for (let i = 0; i < 8; i++) {
    reserved[8][size - 1 - i] = 1
    reserved[size - 1 - i][8] = 1
  }
  if (version >= 7) {
    const vBits = bchVersion(version)
    for (let i = 0; i < 18; i++) {
      const dark = Boolean((vBits >> i) & 1)
      const r = Math.floor(i / 3)
      const c = (size - 11) + (i % 3)
      setModule(r, c, dark)
      setModule(c, r, dark)
    }
  }
  return { size, modules, reserved }
}

function placeData(size, modules, reserved, codewords) {
  let bitIdx = 0
  const totalBits = codewords.length * 8
  let up = true
  for (let col = size - 1; col > 0; col -= 2) {
    if (col === 6) col--
    for (let step = 0; step < size; step++) {
      const r = up ? size - 1 - step : step
      for (let dc = 0; dc < 2; dc++) {
        const c = col - dc
        if (reserved[r][c]) continue
        let bit = 0
        if (bitIdx < totalBits) {
          bit = (codewords[bitIdx >> 3] >> (7 - (bitIdx & 7))) & 1
          bitIdx++
        }
        modules[r][c] = bit
      }
    }
    up = !up
  }
}

const MASK_FN = [
  (r, c) => (r + c) % 2 === 0,
  (r) => r % 2 === 0,
  (_, c) => c % 3 === 0,
  (r, c) => (r + c) % 3 === 0,
  (r, c) => (Math.floor(r / 2) + Math.floor(c / 3)) % 2 === 0,
  (r, c) => ((r * c) % 2) + ((r * c) % 3) === 0,
  (r, c) => (((r * c) % 2) + ((r * c) % 3)) % 2 === 0,
  (r, c) => (((r + c) % 2) + ((r * c) % 3)) % 2 === 0,
]

function applyFormat(size, modules, maskId) {
  const fmt = bchFormat((0b00 << 3) | maskId) // EC M = 00
  for (let i = 0; i < 15; i++) {
    const dark = (fmt >> i) & 1
    if (i < 6) modules[8][i] = dark
    else if (i === 6) modules[8][7] = dark
    else modules[8][size - 15 + i] = dark

    if (i < 7) modules[size - 1 - i][8] = dark
    else if (i === 7) modules[8][8] = dark
    else if (i === 8) modules[7][8] = dark
    else modules[14 - i][8] = dark
  }
}

function penaltyScore(size, m) {
  let score = 0
  for (let r = 0; r < size; r++) {
    let runColor = m[r][0], runLen = 1
    let colColor = m[0][r], colLen = 1
    for (let c = 1; c < size; c++) {
      if (m[r][c] === runColor) {
        runLen++
        if (runLen === 5) score += 3
        else if (runLen > 5) score += 1
      } else { runColor = m[r][c]; runLen = 1 }
      if (m[c][r] === colColor) {
        colLen++
        if (colLen === 5) score += 3
        else if (colLen > 5) score += 1
      } else { colColor = m[c][r]; colLen = 1 }
    }
  }
  for (let r = 0; r < size - 1; r++) {
    for (let c = 0; c < size - 1; c++) {
      const v = m[r][c]
      if (v === m[r][c + 1] && v === m[r + 1][c] && v === m[r + 1][c + 1]) score += 3
    }
  }
  let dark = 0
  for (let r = 0; r < size; r++) for (let c = 0; c < size; c++) dark += m[r][c]
  const pct = (dark * 100) / (size * size)
  score += Math.floor(Math.abs(pct - 50) / 5) * 10
  return score
}

export function encodeQrMatrix(text) {
  if (typeof text !== 'string' || !text.length) return null
  const bytes = new TextEncoder().encode(text)
  const version = chooseVersion(bytes.length)
  if (!version) return null
  const codewords = buildCodewords(bytes, version)
  const { size, modules, reserved } = createMatrix(version)
  placeData(size, modules, reserved, codewords)

  let bestMask = 0
  let bestScore = Infinity
  let bestGrid = null
  for (let mask = 0; mask < 8; mask++) {
    const fn = MASK_FN[mask]
    const grid = modules.map((row, r) => row.map((v, c) => (reserved[r][c] ? v : v ^ (fn(r, c) ? 1 : 0))))
    applyFormat(size, grid, mask)
    const score = penaltyScore(size, grid)
    if (score < bestScore) {
      bestScore = score
      bestMask = mask
      bestGrid = grid
    }
  }
  return { version, size, mask: bestMask, grid: bestGrid }
}

export function qrSvgPath(text, quietZone = 4) {
  const matrix = encodeQrMatrix(text)
  if (!matrix) return null
  const parts = []
  for (let r = 0; r < matrix.size; r++) {
    for (let c = 0; c < matrix.size; c++) {
      if (matrix.grid[r][c]) parts.push(`M${c + quietZone},${r + quietZone}h1v1h-1z`)
    }
  }
  return {
    viewBoxSize: matrix.size + quietZone * 2,
    path: parts.join(''),
    size: matrix.size,
    version: matrix.version,
  }
}
