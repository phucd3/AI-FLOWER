import { useEffect, useState } from 'react'
import { API_BASE } from '../services/media'
import { authHeaders } from '../services/api'

export function reviewImageForm(fields, files) {
  const data = new FormData()
  for (const [key, value] of Object.entries(fields)) data.append(key, String(value ?? ''))
  for (const file of files) data.append('images', file)
  return data
}

export function ReviewFilePicker({ files, kept = 0, onChange }) {
  const [error, setError] = useState('')
  function choose(event) {
    const selected = Array.from(event.target.files || [])
    event.target.value = ''
    if (selected.length + kept + files.length > 5) {
      setError('Mỗi đánh giá được dùng tối đa 5 ảnh.')
    } else if (selected.some(file => file.size > 5 * 1024 * 1024 ||
        !['image/jpeg', 'image/png', 'image/webp'].includes(file.type))) {
      setError('Chọn ảnh JPG, PNG hoặc WebP, tối đa 5 MB mỗi ảnh.')
    } else {
      onChange([...files, ...selected])
      setError('')
    }
  }
  return <div>
    <label>Ảnh đánh giá (tối đa 5 ảnh, 5 MB mỗi ảnh)
      <input type="file" multiple accept="image/jpeg,image/png,image/webp" disabled={kept + files.length >= 5} onChange={choose} />
    </label>
    {files.map((file, index) => <div key={index}>{file.name}{' '}
      <button type="button" aria-label={`Bỏ ảnh ${file.name}`} onClick={() => onChange(files.filter((_, i) => i !== index))}>Bỏ ảnh</button>
    </div>)}
    {error && <small role="alert">{error}</small>}
  </div>
}

function Photo({ reviewId, id, managed }) {
  const [url, setUrl] = useState(null)
  const [failedSource, setFailedSource] = useState(null)
  const route = `${API_BASE}/reviews/${reviewId}/images/${id}`
  useEffect(() => {
    if (!managed) return
    const abort = new AbortController()
    let blobURL
    setUrl(null)
    fetch(route + '/preview', { headers: authHeaders(),
      redirect: 'error', cache: 'no-store', signal: abort.signal })
      .then(response => { if (!response.ok) throw new Error(); return response.blob() })
      .then(blob => {
        if (!abort.signal.aborted) { blobURL = URL.createObjectURL(blob); setUrl(blobURL) }
      }).catch(() => { if (!abort.signal.aborted) setUrl(null) })
    return () => { abort.abort(); if (blobURL) URL.revokeObjectURL(blobURL) }
  }, [route, managed])
  const source = managed ? url : route
  return source && failedSource !== source ? <a href={source} target="_blank" rel="noreferrer">
    <img src={source} alt={`Ảnh đánh giá ${id}`} width="90" height="90" loading="lazy" onError={() => setFailedSource(source)} style={{ objectFit: 'cover', borderRadius: 8 }} />
  </a> : <span className="reviewImageFallback">Ảnh #{id} chưa hiển thị</span>
}

export function ReviewImages({ row, managed = false, remove }) {
  return row.image_ids?.length > 0 && <div style={{ display: 'flex', flexWrap: 'wrap', gap: 10 }}>
    {row.image_ids.map(id => <div key={id}>
      <Photo reviewId={row.id} id={id} managed={managed} />
      {remove && <button type="button" aria-label={`Bỏ ảnh đã lưu ${id}`} onClick={() => remove(id)}>Bỏ ảnh</button>}
    </div>)}
  </div>
}
