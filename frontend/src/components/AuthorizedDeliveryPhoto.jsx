import { useEffect, useState } from 'react'
import { fetchAuthorizedDeliveryPhoto } from '../services/api'

export default function AuthorizedDeliveryPhoto({ url, alt, ...props }) {
  const [src, setSrc] = useState('')
  const [loadError, setLoadError] = useState(false)
  const [retryCount, setRetryCount] = useState(0)
  useEffect(() => {
    let active = true
    let objectUrl = ''
    setSrc('')
    setLoadError(false)
    fetchAuthorizedDeliveryPhoto(url)
      .then(blob => {
        if (!active) return
        objectUrl = URL.createObjectURL(blob)
        setSrc(objectUrl)
      })
      .catch(() => { if (active) { setSrc(''); setLoadError(true) } })
    return () => {
      active = false
      if (objectUrl) URL.revokeObjectURL(objectUrl)
    }
  }, [url, retryCount])
  if (src) return <img src={src} alt={alt || 'Ảnh bằng chứng giao hàng'} {...props} onError={event => { setSrc(''); setLoadError(true); props.onError?.(event) }} />
  if (loadError) return (
    <span role="alert" className={`deliveryPhotoUnavailable ${props.className || ""}`} style={props.style}>
      <span>Ảnh không khả dụng.</span>
      <button type="button" onClick={() => setRetryCount(count => count + 1)}>Thử tải lại ảnh</button>
    </span>
  )
  return <span role="status" aria-label="Đang tải ảnh" className={`deliveryPhotoUnavailable ${props.className || ""}`} style={props.style}>Đang tải ảnh…</span>
}
