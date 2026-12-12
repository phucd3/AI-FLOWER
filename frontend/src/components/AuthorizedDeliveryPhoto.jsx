import { useEffect, useState } from 'react'
import { fetchAuthorizedDeliveryPhoto } from '../services/api'

export default function AuthorizedDeliveryPhoto({ url, alt, ...props }) {
  const [photo, setPhoto] = useState(null)
  const [loadError, setLoadError] = useState('')
  const [retryCount, setRetryCount] = useState(0)
  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    let objectUrl = ''
    setPhoto(null)
    setLoadError('')
    fetchAuthorizedDeliveryPhoto(url, signal)
      .then(blob => {
        if (signal.aborted) return
        objectUrl = URL.createObjectURL(blob)
        setPhoto({ url, src: objectUrl })
      })
      .catch(error => {
        if (!signal.aborted && error.name !== 'AbortError') setLoadError(error.status === 429 ? error.message : 'Ảnh không khả dụng.')
      })
    return () => {
      controller.abort()
      if (objectUrl) URL.revokeObjectURL(objectUrl)
    }
  }, [url, retryCount])
  if (photo?.url === url) return <img src={photo.src} alt={alt || 'Ảnh bằng chứng giao hàng'} {...props}
    onError={event => { setPhoto(null); setLoadError('Ảnh không khả dụng.'); props.onError?.(event) }} />
  if (loadError) return (
    <span role="alert" className={`deliveryPhotoUnavailable ${props.className || ""}`} style={props.style}>
      <span>{loadError}</span>
      <button type="button" onClick={() => setRetryCount(count => count + 1)}>Thử tải lại ảnh</button>
    </span>
  )
  return <span role="status" aria-label="Đang tải ảnh" className={`deliveryPhotoUnavailable ${props.className || ""}`} style={props.style}>Đang tải ảnh…</span>
}
