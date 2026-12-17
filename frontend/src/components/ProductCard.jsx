import { Star, ShoppingBag, Zap } from 'lucide-react'
import { Link } from 'react-router-dom'
import { useState } from 'react'
import { formatProductPrice, productPrice, materialLabel } from '../utils/storefrontProduct'
import SoldQuantity from './SoldQuantity'

export default function ProductCard({ p, detailLabel = 'Xem chi tiết', detailPath = `/product/${p.id}` }) {
  const [failedImage, setFailedImage] = useState(null)
  const price = productPrice(p)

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
            <Zap size={9} /> Có hỗ trợ giao nhanh
          </span>
        )}
        {p.category && <span className="tag">{p.category}</span>}
        {p.image_url && p.image_url !== failedImage
          ? <img className="productImage" src={p.image_url} alt={p.name} loading="lazy" onError={() => setFailedImage(p.image_url)} />
          : <div className="flower">{p.emoji}</div>
        }
      </div>

      {/* Body */}
      <div className="cardBody">
        <div className="shop">{p.shop}</div>
        <h3><Link className="productCardLink" to={detailPath} aria-label={`Xem chi tiết ${p.name}`}>{p.name}</Link></h3>
        <p className="marketplaceCardDescription">{p.description}</p>

        {/* Rating */}
        <div className="rating">
          {p.reviews > 0 && p.rating != null ? <>
            <Star size={13} fill="currentColor" style={{ color: '#F59E0B' }} /> {p.rating} · {p.reviews} đánh giá
          </> : 'Chưa có đánh giá'}
        </div>

        {p.material_type&&<small>{materialLabel(p.material_type)}</small>}
        <SoldQuantity value={p.sold_quantity} status={p.sold_quantity_status}/>

        {/* Footer */}
        <div className="cardBottom">
          <strong>{price ? (price.min !== price.max ? 'Từ ' : '') + formatProductPrice(price.min) : 'Chưa thể đặt'}</strong>
          <Link
            className="cardHint"
            to={detailPath}
            aria-label={`Xem chi tiết và chọn mẫu ${p.name}`}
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
            <span>{detailLabel}</span>
          </Link>
        </div>
      </div>
    </article>
  )
}
