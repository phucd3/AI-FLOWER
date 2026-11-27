import { Star, ShoppingBag, Zap } from 'lucide-react'
import { Link, useNavigate } from 'react-router-dom'
import { useState } from 'react'
import { useStore } from '../context/StoreContext'
import { toast } from '../utils/toast'

const money = n => Number(n || 0).toLocaleString('vi-VN') + 'đ'

export default function ProductCard({ p }) {
  const nav = useNavigate()
  const { addToCart } = useStore()
  const [failedImage, setFailedImage] = useState(null)
  const price = Number(p.variants?.[0]?.price ?? p.base_price ?? 0)

  const handleAddToCart = async () => {
    if (addToCart && p.variants?.[0]) {
      try { await addToCart(p, p.variants[0], [], 1) }
      catch (error) { toast.info(error.message || 'Chưa thể thêm sản phẩm vào giỏ.') }
    } else {
      nav(`/product/${p.id}`)
    }
  }

  return (
    <article className="card productCard">
      {/* Photo */}
      <div className="photo">
        {/* Express badge */}
        {p.express_delivery && (
          <span style={{
            position: 'absolute',
            top: 12,
            right: 12,
            zIndex: 3,
            background: 'linear-gradient(135deg, #E8703A 0%, #C0432B 100%)',
            color: '#fff',
            fontSize: 9,
            fontWeight: 800,
            padding: '4px 8px',
            borderRadius: 999,
            display: 'flex',
            alignItems: 'center',
            gap: 4,
            letterSpacing: '0.3px',
            boxShadow: '0 3px 10px rgba(192,67,43,.35)',
          }}>
            <Zap size={9} /> Giao nhanh
          </span>
        )}
        <span className="tag">{p.category}</span>
        {p.image_url && p.image_url !== failedImage
          ? <img className="productImage" src={p.image_url} alt={p.name} loading="lazy" onError={() => setFailedImage(p.image_url)} />
          : <div className="flower">{p.emoji}</div>
        }
      </div>

      {/* Body */}
      <div className="cardBody">
        <div className="shop">{p.shop}</div>
        <h3><Link className="productCardLink" to={`/product/${p.id}`} aria-label={`Xem chi tiết ${p.name}`}>{p.name}</Link></h3>
        <p className="marketplaceCardDescription">{p.description}</p>

        {/* Rating */}
        <div className="rating">
          {p.reviews > 0 && p.rating != null ? <>
            <Star size={13} fill="currentColor" style={{ color: '#F59E0B' }} /> {p.rating} · {p.reviews} đánh giá
          </> : 'Chưa có đánh giá'}
        </div>

        {/* Footer */}
        <div className="cardBottom">
          <strong>{money(price)}</strong>
          <button
            className="cardHint"
            type="button"
            onClick={handleAddToCart}
            aria-label={`Thêm ${p.name} vào giỏ hàng`}
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 5,
              fontSize: 11,
              fontWeight: 700,
              padding: '7px 13px',
              borderRadius: 999,
              cursor: 'pointer',
            }}
          >
            <ShoppingBag size={12} />
            <span>Thêm vào giỏ</span>
          </button>
        </div>
      </div>
    </article>
  )
}
