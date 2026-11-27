import { useEffect, useState } from 'react'
import { api } from '../services/api'
import { ReviewImages, ReviewFilePicker, reviewImageForm } from './ReviewImages'

const states = { ACTIVE: 'Đang hiển thị', RESTORED: 'Đã khôi phục', HIDDEN: 'Đã ẩn', DISABLED: 'Đã tạm khóa', DELETED: 'Đã xóa' }
const actions = {
  HIDE: 'Ẩn đánh giá', DISABLE: 'Tạm khóa', DELETE: 'Xóa đánh giá',
  RESTORE: 'Hiển thị lại', RECOVER: 'Khôi phục đánh giá bị xóa nhầm', REJECT_RECOVERY: 'Từ chối khôi phục'
}
const availableActions = {
  ACTIVE: ['HIDE', 'DISABLE', 'DELETE'], RESTORED: ['HIDE', 'DISABLE', 'DELETE'],
  HIDDEN: ['RESTORE', 'DELETE'], DISABLED: ['RESTORE', 'DELETE'], DELETED: ['RECOVER', 'REJECT_RECOVERY']
}
const pageSize = 25

function ReviewRow({ row, admin, onSaved }) {
  const [editing, setEditing] = useState(false)
  const [rating, setRating] = useState(row.rating)
  const [comment, setComment] = useState(row.comment || '')
  const [files, setFiles] = useState([])
  const [kept, setKept] = useState(row.image_ids || [])
  const [action, setAction] = useState('')
  const [reason, setReason] = useState('')
  const [confirmed, setConfirmed] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const deadline = row.expires_at ? new Date(row.expires_at) : null

  async function save(event) {
    event.preventDefault()
    if (busy) return
    if (action === 'DELETE' && !window.confirm('Xóa đánh giá này khỏi trang sản phẩm?')) return
    setBusy(true)
    setError('')
    try {
      let value
      if (admin) {
        value = await api.moderateReview(row.id, { action, reason: reason.trim(),
          ...(action === 'RECOVER' ? { mistaken_deletion_approved: confirmed } : {}) })
      } else if (files.length || kept.length !== (row.image_ids || []).length) {
        const body = reviewImageForm({ rating, comment: comment.trim(), original_ids: row.image_ids.join(','),
          keep_ids: kept.join(',') }, files)
        value = await api.editReviewWithImages(row.id, body)
      } else {
        value = await api.editReview(row.id, { rating: Number(rating), comment: comment.trim() })
      }
      onSaved(value)
      setEditing(false)
      setAction('')
      setReason('')
      setConfirmed(false)
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  return <article className="review-management-row" aria-label={`Đánh giá ${row.id}`}>
    <div><strong>{row.product_name}</strong> · Đơn #{row.order_id}</div>
    <div>{row.rating}/5 · {states[row.state] || row.state}</div>
    {row.comment && <p>{row.comment}</p>}
    {!editing && <ReviewImages row={row} managed />}
    {row.receipt_verified === false && <small>Chờ xác minh việc nhận hàng.</small>}
    {!admin && deadline && <small>Hạn sửa: {deadline.toLocaleString('vi-VN')}</small>}
    {admin ? <form onSubmit={save}>
      <label>Thao tác<select value={action} required disabled={busy} onChange={e => {
        setAction(e.target.value); setReason(''); setConfirmed(false); setError('')
      }}>
        <option value="">Chọn thao tác</option>
        {(availableActions[row.state] || []).map(key => <option key={key} value={key}>{actions[key]}</option>)}
      </select></label>
      {action && <>
        <label>Lý do quyết định<textarea required maxLength={500} value={reason}
          onChange={e => setReason(e.target.value)} /></label>
        {action === 'RECOVER' && <label><input type="checkbox" required checked={confirmed}
          onChange={e => setConfirmed(e.target.checked)} /> Tôi đã kiểm tra bằng chứng đánh giá này bị xóa nhầm.</label>}
        <button className="primary" disabled={busy || !reason.trim()}>{busy ? 'Đang lưu…' : 'Lưu quyết định'}</button>
      </>}
    </form> : editing ? <form onSubmit={save}>
      <label>Số sao<select value={rating} onChange={e => setRating(e.target.value)}>
        {[1, 2, 3, 4, 5].map(n => <option key={n} value={n}>{n}</option>)}
      </select></label>
      <label>Nhận xét<textarea maxLength={2000} value={comment} onChange={e => setComment(e.target.value)} /></label>
      <ReviewImages row={{ ...row, image_ids: kept }} managed remove={id => setKept(ids => ids.filter(i => i !== id))} />
      <ReviewFilePicker files={files} kept={kept.length} onChange={setFiles} />
      <div><button className="primary" disabled={busy}>{busy ? 'Đang lưu…' : 'Lưu đánh giá'}</button>{' '}
      <button type="button" disabled={busy} onClick={() => { setEditing(false); setError('') }}>Hủy sửa</button></div>
    </form> : row.editable && <button onClick={() => {
      setRating(row.rating); setComment(row.comment || ''); setFiles([]); setKept(row.image_ids || []); setError(''); setEditing(true)
    }}>Sửa đánh giá</button>}
    {error && <p role="alert">{error}</p>}
  </article>
}

export default function ReviewManagement({ admin = false, revision = 0 }) {
  const [offset, setOffset] = useState(0)
  const [reload, setReload] = useState(0)
  const [rows, setRows] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const title = admin ? 'Quản lý đánh giá' : 'Đánh giá của tôi'
  useEffect(() => {
    let active = true
    setLoading(true)
    setError('')
    const request = admin ? api.adminReviews(offset, pageSize) : api.myReviews(offset, pageSize)
    request.then(data => { if (active) setRows(data) })
      .catch(err => { if (active) setError(err.message) })
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [admin, offset, revision, reload])
  return <section className="review-management" aria-label={title}>
    <h2>{title}</h2>
    {loading ? <p role="status">Đang tải đánh giá…</p> : error ?
      <div role="alert">{error} <button onClick={() => setReload(n => n + 1)}>Thử lại</button></div> : <>
      {rows.length === 0 && <p>Chưa có đánh giá.</p>}
      {rows.map(row => <ReviewRow key={row.id} row={row} admin={admin}
        onSaved={updated => setRows(items => items.map(item => item.id === updated.id ? updated : item))} />)}
      {(offset > 0 || rows.length === pageSize) && <nav aria-label="Trang đánh giá">
        <button disabled={!offset} onClick={() => setOffset(n => n - pageSize)}>Trang trước</button>{' '}
        <button disabled={rows.length < pageSize} onClick={() => setOffset(n => n + pageSize)}>Trang sau</button>
      </nav>}
    </>}
  </section>
}
