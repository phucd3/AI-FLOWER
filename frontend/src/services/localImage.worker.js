import * as ort from 'onnxruntime-web/wasm'
import wasmUrl from 'onnxruntime-web/ort-wasm-simd-threaded.wasm?url'
import { imagePixels, normalizedImageVector, MODEL_BYTES, MODEL_URL, LOCAL_IMAGE_MODEL } from '../utils/localImageModel'

import { imageQuality, validateLocalImageBytes } from '../utils/localImageQuality'

let session
const hex = bytes => Array.from(new Uint8Array(bytes), value => value.toString(16).padStart(2, '0')).join('')
const status = text => self.postMessage({ status: text })

async function weights() {
  let cache
  try { cache = await caches.open('ai-flower-public-model-v1') } catch { /* Storage may be unavailable. */ }
  let response = await cache?.match(MODEL_URL)
  const cached=Boolean(response)
  if (!response) {
    status('Đang tải mô hình miễn phí về thiết bị (khoảng 63 MB)…')
    response = await fetch(MODEL_URL, { credentials: 'omit', referrerPolicy: 'no-referrer' })
    if (!response.ok) throw new Error('Chưa tải được mô hình. Bạn có thể tìm bằng mô tả.')
  }
  const reader = response.body.getReader(), parts = []
  let size = 0
  while (true) {
    const { done, value } = await reader.read()
    if (done) break
    size += value.length
    if (size > MODEL_BYTES) { await reader.cancel(); throw new Error('Kích thước mô hình không hợp lệ.') }
    parts.push(value)
    status({phase:cached?'cache':'download',text:cached?'Đang kiểm tra model đã lưu…':'Đang tải model về thiết bị…',loaded:size,total:MODEL_BYTES})
  }
  status({phase:'verify',text:'Đang xác minh checksum mô hình…',loaded:size,total:MODEL_BYTES})
  if (size !== MODEL_BYTES) throw new Error('Tải mô hình chưa hoàn tất.')
  const buffer = new Uint8Array(size)
  let position = 0
  for (const part of parts) { buffer.set(part, position); position += part.length }
  if (hex(await crypto.subtle.digest('SHA-256', buffer)) !== LOCAL_IMAGE_MODEL.weights_sha256) {
    await cache?.delete(MODEL_URL)
    throw new Error('Checksum mô hình không khớp. Hãy thử lại sau.')
  }
  try { await cache?.put(MODEL_URL, new Response(buffer, { headers: { 'Content-Type': 'application/octet-stream' } })) } catch { /* Quota does not block inference. */ }
  return buffer
}

self.onmessage = async ({ data }) => {
  let bitmap
  try {
    const file = data.file
    if (!file || !['image/jpeg', 'image/png', 'image/webp'].includes(file.type) || file.size <= 0 || file.size > 8 * 1024 * 1024) throw new Error('Chọn ảnh JPG, PNG hoặc WebP tối đa 8 MB.')
    validateLocalImageBytes(new Uint8Array(await file.arrayBuffer()),file.type)
    bitmap = await createImageBitmap(file, { imageOrientation: 'from-image' })
    if (bitmap.width * bitmap.height > 20000000) throw new Error('Ảnh có độ phân giải quá lớn.')
    const canvas = new OffscreenCanvas(bitmap.width, bitmap.height)
    const context = canvas.getContext('2d', { willReadFrequently: true })
    context.drawImage(bitmap, 0, 0)
    const rgba = context.getImageData(0, 0, bitmap.width, bitmap.height).data
    const quality = imageQuality(rgba, bitmap.width, bitmap.height)
    if (quality) { self.postMessage(quality); return }
    const pixels = imagePixels(rgba, bitmap.width, bitmap.height)
    bitmap.close(); bitmap = null
    canvas.width = canvas.height = 1
    if (!session) {
      ort.env.wasm.numThreads = 1
      ort.env.wasm.proxy = false
      ort.env.wasm.wasmPaths = { wasm: wasmUrl }
      ort.env.wasm.initTimeout = 30000
      const model = await weights()
      status('Đang khởi tạo mô hình trên CPU của thiết bị…')
      session = await ort.InferenceSession.create(model, { executionProviders: ['wasm'], graphOptimizationLevel: 'all' })
    }
    status('Đang so sánh đặc trưng ảnh trên thiết bị…')
    const start = performance.now()
    const result = await session.run({ pixel_values: new ort.Tensor('float32', pixels, [1, 3, 224, 224]) })
    const vector = normalizedImageVector(result.pooler_output?.data || result.image_embeds?.data)
    for (const tensor of Object.values(result)) tensor.dispose()
    const image_sha256 = hex(await crypto.subtle.digest('SHA-256', await file.arrayBuffer()))
    self.postMessage({ vector, model: LOCAL_IMAGE_MODEL, image_sha256, latency_ms: performance.now() - start })
  } catch (error) {
    self.postMessage({ error: error.message || 'Thiết bị chưa hỗ trợ tìm ảnh. Bạn có thể tìm bằng mô tả.' })
  } finally { bitmap?.close() }
}
