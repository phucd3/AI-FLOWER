import { useState } from 'react'
import { api } from '../services/api'
import { ReviewFilePicker, reviewImageForm } from './ReviewImages'
import './OrderReviews.css'

export default function ProductReviewForm({ orderId, product, onSaved, onCancel }) {
  const [rating, setRating] = useState(5)
  const [comment, setComment] = useState('')
  const [files, setFiles] = useState([])
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')

  async function submit(event) {
    event.preventDefault()
    if (saving) return
    setSaving(true)
    setError('')
    try {
      const fields = { order_id: orderId, rating, comment }
      if (files.length) await api.createReviewWithImages(product.product_id, reviewImageForm(fields, files))
      else await api.createReview(product.product_id, fields)
      onSaved()
    } catch (err) {
      setError(err.message)
    } finally {
      setSaving(false)
    }
  }

  return <form className="orderReviewForm" aria-label="Viết đánh giá" onSubmit={submit}>
    <strong>Đánh giá sản phẩm: {product.product_name}</strong>
    <label>Số sao
      <select value={rating} onChange={event => setRating(Number(event.target.value))}>
        {[5, 4, 3, 2, 1].map(value => <option key={value} value={value}>{value} sao</option>)}
      </select>
    </label>
    <label>Nhận xét
      <textarea value={comment} onChange={event => setComment(event.target.value)}
        maxLength={2000} rows={3} placeholder="Chia sẻ trải nghiệm với sản phẩm…"/>
    </label>
    <ReviewFilePicker files={files} onChange={setFiles}/>
    {error && <p className="formError" role="alert">{error}</p>}
    <div className="orderReviewActions">
      <button type="button" className="secondary" onClick={onCancel} disabled={saving}>Hủy</button>
      <button type="submit" className="primary" disabled={saving}>{saving ? 'Đang gửi…' : 'Gửi đánh giá'}</button>
    </div>
  </form>
}
