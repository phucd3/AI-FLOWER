// Pinned image-only space. It is never interchangeable with Gemini text vectors.
export const LOCAL_IMAGE_MODEL = Object.freeze({
  model_id: 'onnx-community/siglip2-base-patch16-224-ONNX',
  model_revision: 'dedd1e35000301332db9d8d769b3c0f9d5af72ad',
  weights_sha256: '03e61be280fb24114facd87a1e1e6b2b654aad49845686da2f930c72740914aa',
  preprocessing_version: 'siglip2-rgb-bilinear224-mean05-std05-v1',
})
export const MODEL_BYTES = 63267466
export const MODEL_URL = `https://huggingface.co/${LOCAL_IMAGE_MODEL.model_id}/resolve/${LOCAL_IMAGE_MODEL.model_revision}/onnx/vision_model_q4.onnx`

export function matchesLocalImageModel(value) {
  return value && Object.keys(LOCAL_IMAGE_MODEL).every(key => value[key] === LOCAL_IMAGE_MODEL[key])
}

// Pixel-center bilinear interpolation, replicated at the image edges. Explicit
// arithmetic keeps browser queries and workstation product indexing identical.
export function imagePixels(rgba, width, height, edge = 224) {
  if (!Number.isSafeInteger(width) || !Number.isSafeInteger(height) || width < 1 || height < 1
    || width * height > 20000000 || rgba.length !== width * height * 4 || edge !== 224) throw new Error('Ảnh không hợp lệ.')
  const tensor = new Float32Array(3 * edge * edge)
  const sample = (x, y, channel) => {
    const at = (y * width + x) * 4
    // Composite alpha over white, matching a metadata-free RGB image.
    return rgba[at + channel] * rgba[at + 3] / 255 + 255 - rgba[at + 3]
  }
  for (let y = 0; y < edge; y++) {
    const sy = Math.max(0, Math.min(height - 1, (y + .5) * height / edge - .5))
    const y0 = Math.floor(sy), y1 = Math.min(y0 + 1, height - 1), dy = sy - y0
    for (let x = 0; x < edge; x++) {
      const sx = Math.max(0, Math.min(width - 1, (x + .5) * width / edge - .5))
      const x0 = Math.floor(sx), x1 = Math.min(x0 + 1, width - 1), dx = sx - x0
      for (let c = 0; c < 3; c++) {
        const top = sample(x0, y0, c) * (1 - dx) + sample(x1, y0, c) * dx
        const bottom = sample(x0, y1, c) * (1 - dx) + sample(x1, y1, c) * dx
        tensor[c * edge * edge + y * edge + x] = (top * (1 - dy) + bottom * dy) / 127.5 - 1
      }
    }
  }
  return tensor
}

export function normalizedImageVector(values) {
  if (!values || values.length !== 768 || !Array.from(values).every(Number.isFinite)) throw new Error('Chưa tạo được vector ảnh.')
  const norm = Math.sqrt(Array.from(values).reduce((sum, value) => sum + value * value, 0))
  if (!(norm > 0)) throw new Error('Vector ảnh không hợp lệ.')
  return Array.from(values, value => value / norm)
}
