import { matchesLocalImageModel } from '../utils/localImageModel'

export function embedLocalImage(file, { signal, onStatus = () => {}, model } = {}) {
  if (!matchesLocalImageModel(model)) return Promise.reject(new Error('Chưa có mô hình tìm ảnh phù hợp.'))
  return new Promise((resolve, reject) => {
    if (signal?.aborted) { reject(new DOMException('Aborted', 'AbortError')); return }
    const worker = new Worker(new URL('./localImage.worker.js', import.meta.url), { type: 'module' })
    const finish = (error, value) => { clearTimeout(timer); worker.terminate(); signal?.removeEventListener('abort', abort); error ? reject(error) : resolve(value) }
    const abort = () => finish(new DOMException('Aborted', 'AbortError'))
    const timer = setTimeout(() => finish(new Error('Thiết bị xử lý quá lâu. Bạn có thể tìm bằng mô tả.')), 180000)
    signal?.addEventListener('abort', abort, { once: true })
    worker.onerror = () => finish(new Error('Thiết bị chưa hỗ trợ mô hình tìm ảnh.'))
    worker.onmessage = ({ data }) => {
      if (data.status) { onStatus(data.status); return }
      if (data.image_status === 'LOW_QUALITY_IMAGE') { finish(null, data); return }
      if (data.error) { finish(new Error(data.error)); return }
      if (!matchesLocalImageModel(data.model) || !Array.isArray(data.vector) || data.vector.length !== 768) { finish(new Error('Phản hồi mô hình không hợp lệ.')); return }
      finish(null, data)
    }
    worker.postMessage({ file })
  })
}
