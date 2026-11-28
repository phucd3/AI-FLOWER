import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { Star, Search, SlidersHorizontal } from 'lucide-react'
import { api } from '../services/api'
import { sellers as demoSellers } from '../data/products'

const POPULAR_CITIES = ['Tất cả', 'Hà Nội', 'Hồ Chí Minh', 'Đà Nẵng', 'Cần Thơ', 'Hải Phòng', 'Nha Trang', 'Huế']

export default function Sellers(){
  const [city, setCity] = useState('Tất cả')
  const [query, setQuery] = useState('')
  const [shops, setShops] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  useEffect(() => {
    let active = true
    setLoading(true); setError('')
    api.shops(city === 'Tất cả' ? '' : city, query).then(rows => {
      if (!active) return
      setShops(rows)
    }).catch(err => {
      if (!active) return
      setError(err.message || 'Không tải được danh sách shop')
      const q = query.trim().toLowerCase()
      const filtered = demoSellers.filter(s => (city === 'Tất cả' || s.location.toLowerCase().includes(city.toLowerCase())) && (!q || s.name.toLowerCase().includes(q) || s.location.toLowerCase().includes(q)))
      setShops(filtered.map(s => ({id:s.id,seller_id:s.sellerId,name:s.name,description:s.description,rating:s.rating,city:s.location||null})))
    }).finally(() => active && setLoading(false))
    return () => { active = false }
  }, [city, query])

  return <main className="page">
    <div className="pageHeader"><span className="eyebrow">MULTI-VENDOR</span><h1>Tìm cửa hàng theo khu vực</h1><p>Chọn Hà Nội, Hồ Chí Minh hoặc bất kỳ thành phố nào có shop trên AI FLOWER.</p></div>
    <div className="shopSearchBar"><Search size={17}/><input value={query} onChange={e=>setQuery(e.target.value)} placeholder="Tìm tên shop, khu vực..."/></div>
    <div className="cityFilters"><SlidersHorizontal size={16}/>{POPULAR_CITIES.map(c=><button key={c} className={city===c?'selected':''} onClick={()=>setCity(c)}>{c}</button>)}</div>
    {loading ? <div className="empty"><div>🌸</div><h2>Đang tìm shop...</h2></div> : shops.length === 0 ? <div className="empty"><div>📍</div><h2>Chưa có shop ở khu vực này</h2><p>Thử thành phố khác hoặc tìm bằng tên shop.</p></div> : <div className="sellerGrid">{shops.map(s=><article className="sellerCard" key={s.id}><div className="sellerAvatar">🌸</div><div className="shop">FLOWER SHOP</div><h2>{s.name}</h2><p>{s.description || 'Cửa hàng hoa trên AI FLOWER.'}</p><div className="rating">{s.review_count > 0 && s.rating != null && <><Star fill="currentColor" size={15}/>{s.rating} · </>}<span>{[s.district, s.city].filter(Boolean).join(', ') || 'Shop địa phương'}</span></div><div className="sellerCardActions"><Link to={`/shop/${s.id}`}>Xem trang shop →</Link><Link className="sellerChatLink" to={`/messages?shop=${s.id}&name=${encodeURIComponent(s.name)}`}>💬 Nhắn shop</Link></div></article>)}</div>}
    {error && <p className="apiFallbackNote">{error} · Đang hiển thị dữ liệu demo nếu có.</p>}
  </main>
}
