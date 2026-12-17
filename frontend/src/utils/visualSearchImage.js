import { validateLocalImageBytes } from './localImageQuality'

export const IMAGE_TYPES = 'image/jpeg,image/png,image/webp'
export const ORIGINAL_FRAME = Object.freeze({ rotation: 0, zoom: 1, x: 50, y: 50 })

export async function decodeSearchPhoto(file) {
  if (!IMAGE_TYPES.split(',').includes(file.type) || file.size < 1 || file.size > 8 * 1024 * 1024) {
    throw new Error('Chọn ảnh JPG, PNG hoặc WebP tối đa 8 MB.')
  }
  validateLocalImageBytes(new Uint8Array(await file.arrayBuffer()), file.type)
  let bitmap
  try { bitmap = await createImageBitmap(file, { imageOrientation: 'from-image' }) }
  catch { throw new Error('Không đọc được ảnh này. Hãy chọn ảnh khác.') }
  if (bitmap.width * bitmap.height > 20_000_000) {
    bitmap.close()
    throw new Error('Ảnh vượt quá 20 triệu điểm ảnh.')
  }
  return bitmap
}

export function renderSearchFrame(canvas, bitmap, frame, maxEdge) {
  const sideways = frame.rotation % 180 !== 0
  const width = sideways ? bitmap.height : bitmap.width
  const height = sideways ? bitmap.width : bitmap.height
  const cropWidth = width / frame.zoom
  const cropHeight = height / frame.zoom
  const scale = Math.min(1, maxEdge / Math.max(cropWidth, cropHeight))
  canvas.width = Math.max(1, Math.round(scale * cropWidth))
  canvas.height = Math.max(1, Math.round(scale * cropHeight))
  const context = canvas.getContext('2d')
  context.scale(canvas.width / cropWidth, canvas.height / cropHeight)
  context.translate(width / 2 - (width - cropWidth) * frame.x / 100,
    height / 2 - (height - cropHeight) * frame.y / 100)
  context.rotate(frame.rotation * Math.PI / 180)
  context.drawImage(bitmap, -bitmap.width / 2, -bitmap.height / 2)
}

export function canvasPhoto(canvas, type = 'image/png') {
  return new Promise((resolve, reject) => canvas.toBlob(blob => {
    if (blob) resolve(blob)
    else reject(new Error('Không thể tạo ảnh. Hãy chọn lại.'))
  }, type, .92))
}

export async function confirmedSearchPhoto({ file, bitmap }, frame) {
  if (frame.rotation === 0 && frame.zoom === 1) return file
  const canvas = document.createElement('canvas')
  renderSearchFrame(canvas, bitmap, frame, 1600)
  try {
    const png = await canvasPhoto(canvas)
    return png.size <= 8 * 1024 * 1024 ? png : await canvasPhoto(canvas, 'image/jpeg')
  } finally {
    canvas.width = canvas.height = 1
  }
}
