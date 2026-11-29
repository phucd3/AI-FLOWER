import { useEffect, useState } from 'react'
import { Star } from 'lucide-react'
import { api } from '../services/api'
import ProductReviewForm from './ProductReviewForm'

export default function OrderReviews({ orderId, revision }) {
  const [items, setItems] = useState(null)
  const [error, setError] = useState('')
  const [selected, setSelected] = useState(null)
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    let active = true
    setError('')
    api.reviewableOrders(orderId).then(rows => {
      if (!active) return
      const products = rows.find(row => row.order_id === orderId)?.items || []
      setItems([...new Map(products.map(item => [item.product_id, item])).values()])
    }).catch(err => { if (active) setError(err.message) })
    return () => { active = false }
  }, [orderId, revision, attempt])

  function openReceipt() {
    const receipt = document.getElementById('order-receipt')
    if (receipt) {
      receipt.open = true
      receipt.querySelector('summary')?.focus()
      receipt.scrollIntoView({ block: 'nearest' })
    }
  }

  return <section className="orderReviews" aria-label="Đánh giá đơn hàng">
    <h2><Star size={18}/> Đánh giá đơn hàng</h2>
    {error ? <div role="alert">
      <p>{error}</p><button type="button" className="secondary smallBtn" onClick={() => setAttempt(value => value + 1)}>Thử lại</button>
    </div> : items === null ? <p role="status">Đang tải sản phẩm có thể đánh giá…</p>
      : !items.length ? <div>
        <p>Sản phẩm có thể được đánh giá sau khi số lượng đã nhận được xác minh trong biên nhận giao hàng.</p>
        <button type="button" className="secondary smallBtn" onClick={openReceipt}>Mở biên nhận để xác nhận</button>
      </div> : <ul className="orderReviewList">
        {items.map(item => <li key={item.product_id}>
          <div className="orderReviewRow">
            <strong>{item.product_name}</strong>
            {item.reviewed ? <span role="status">Đã đánh giá</span> : <button className="secondary smallBtn" type="button"
              onClick={() => setSelected(item.product_id)}>Đánh giá</button>}
          </div>
          {!item.reviewed && selected === item.product_id && <ProductReviewForm orderId={orderId} product={item}
            onCancel={() => setSelected(null)} onSaved={() => {
              setItems(current => current.map(row => row.product_id === item.product_id ? { ...row, reviewed: true } : row))
              setSelected(null)
            }}/>}
        </li>)}
      </ul>}
  </section>
}
