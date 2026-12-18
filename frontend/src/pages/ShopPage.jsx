import { reviewRating } from '../services/reviewRating'
import { useEffect, useMemo, useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { Clock3, Loader2, MessageCircle, Pin, Sparkles, Star, Store, Truck } from 'lucide-react'
import { api, COMMERCIAL_LIVE } from '../services/api'
import { catalogPageNumber } from '../utils/storefrontSearch'
import ProductCard from '../components/ProductCard'
import ShopFollowButton from '../components/ShopFollowButton'
import { useStore } from '../context/StoreContext'

/* Public shop storefront — guests, customers and the owner (preview) all see
   the same page: hero decor, announcement, promo banners, pinned products and
   the full catalogue. */

import { absoluteMedia } from '../services/media'
const fallbackEmoji = ['🌹', '🌻', '🌷', '💐', '🌸', '🌺']

const normalizeProduct = (p, i = 0) => ({
  ...p,
  image_url: absoluteMedia(p.image_url),
  image_urls: (p.image_urls || []).map(absoluteMedia),
  shop: p.shop_name || 'AI FLOWER Seller',
  emoji: p.emoji || fallbackEmoji[i % fallbackEmoji.length],
  rating: reviewRating(p),
  reviews: p.review_count || 0,
  category: p.occasion || 'Khác',
  variants: (p.variants || []).map(v => ({ ...v, price: Number(v.price), image_urls: (v.image_urls || []).map(absoluteMedia) })),
  options: (p.options || []).map(o => ({ ...o, price: Number(o.price) })),
})

export default function ShopPage() {
  const { id } = useParams()
  const [params, setParams] = useSearchParams()
  const page = COMMERCIAL_LIVE ? catalogPageNumber(params.get('page')) : 1
  const { user, storefrontMode, storefrontModeStatus } = useStore()
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [failedImages, setFailedImages] = useState([])
  const failImage = url => setFailedImages(current => [...current, url])
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    let active = true
    setLoading(true); setError(null); setData(null)
    api.shop(id, COMMERCIAL_LIVE ? page : undefined)
      .then(d => { if (active) setData(d) })
      .catch(e => { if (active) setError(e) })
      .finally(() => active && setLoading(false))
    return () => { active = false }
  }, [id, page, attempt])

  const shop = data?.shop
  const products = useMemo(() => (data?.products || []).map(normalizeProduct), [data])
  const featuredIds = useMemo(() => shop?.featured_product_ids || [], [shop])
  const candidates = data?.featured_products ? data.featured_products.map(normalizeProduct) : products
  const featured = featuredIds.map(pid => candidates.find(p => p.id === pid)).filter(Boolean)
  const featuredSet = new Set(featured.map(p => p.id))
  const rest = products.filter(p => !featuredSet.has(p.id))
  const promos = (shop?.promo_banners || []).filter(b => b && b.title && (b.image_url || b.subtitle))
  const gallery = (shop?.image_urls || []).map(absoluteMedia)
  const hero = absoluteMedia(shop?.hero_image_url)
  const logo = absoluteMedia(shop?.image_url)

  if (loading) {
    return <main className="page"><div className="dataCard sellerLoading"><Loader2 size={18} className="addressInputSpin" /> Đang tải trang shop...</div></main>
  }
  if (error || !shop) {
    return <main className="page"><div className="empty"><div>🌸</div><h2>{error?.status === 404 ? 'Không tìm thấy cửa hàng' : 'Không thể tải cửa hàng'}</h2>
      {error?.status !== 404 && <button className="secondary" type="button" onClick={() => setAttempt(n => n + 1)}>Thử lại</button>}<Link className="primary" to="/sellers">← Danh sách shop</Link></div></main>
  }

  const open = shop.status === 'ACTIVE'
  const canChat = !user || user.role === 'CUSTOMER'
  const chatTarget = user ? `/messages?shop=${shop.id}&name=${encodeURIComponent(shop.name)}` : '/login'

  return <main className="page shopPage">
    <section className={`shopHero ${hero && !failedImages.includes(hero) ? 'hasImage' : ''}`}>
      {hero && !failedImages.includes(hero) && <img className="shopHeroBg" src={hero} alt="" aria-hidden="true" onError={() => failImage(hero)} />}
      <div className="shopHeroOverlay" />
      <div className="shopHeroBody">
        <div className="shopAvatar">{logo && !failedImages.includes(logo) ? <img src={logo} alt={shop.name} onError={() => failImage(logo)} /> : <Store size={26} />}</div>
        <div className="shopHeroText">
          <span className="eyebrow">CỬA HÀNG TRÊN AI FLOWER</span>
          <h1>{shop.name}</h1>
          <p>{shop.tagline || shop.description || 'Xem các mẫu hoa của cửa hàng.'}</p>
          <div className="shopHeroMeta">
            {reviewRating(shop) != null && <span><Star size={13} fill="currentColor" /> {reviewRating(shop).toFixed(1)}</span>}
            <span className={`shopStatusPill ${open ? 'isOpen' : 'isClosed'}`}>{open ? 'Đang hoạt động' : 'Tạm đóng cửa'}</span>
          </div>
        </div>
        <div className="shopHeroActions">
          <ShopFollowButton shopId={shop.id} enabled={storefrontModeStatus === 'ready' && storefrontMode?.community_enabled === true}/>
          {canChat && <Link className="shopHeroChat" to={chatTarget}><MessageCircle size={15} /> Nhắn shop</Link>}
          <a className="shopHeroBrowse" href="#shop-products">Xem tất cả sản phẩm</a>
        </div>
      </div>
    </section>

    {shop.announcement && <div className="shopAnnounce"><Sparkles size={15} /> <span>{shop.announcement}</span></div>}
    {promos.length > 0 && <section className="shopSection">
      <div className="sectionHeading"><div><h2>🎉 Khuyến mãi & sự kiện</h2><span>Thông tin do cửa hàng đăng</span></div></div>
      <div className="promoGrid">
        {promos.map((banner, index) => {
          const inner = <>
            {banner.image_url && <img src={absoluteMedia(banner.image_url)} alt={banner.title} />}
            <div className="promoCardBody"><b>{banner.title}</b>{banner.subtitle && <small>{banner.subtitle}</small>}</div>
          </>
          const key = banner.id || index
          if (banner.link && banner.link.startsWith('/') && !banner.link.startsWith('//')) return <Link key={key} className="promoCard" to={banner.link}>{inner}</Link>
          if (/^https?:\/\//i.test(banner.link || '')) return <a key={key} className="promoCard" href={banner.link} target="_blank" rel="noreferrer">{inner}</a>
          return <article key={key} className="promoCard">{inner}</article>
        })}
      </div>
    </section>}

    {gallery.length > 0 && <section className="shopSection">
      <div className="sectionHeading"><div><h2>Không gian shop</h2><span>Hình ảnh shop tự đăng</span></div></div>
      <div className="shopGallery">
        {gallery.filter(url => !failedImages.includes(url)).map((url, index) => <img key={`${url}-${index}`} src={url} alt={`Hình shop ${index + 1}`} loading="lazy" onError={() => failImage(url)} />)}
      </div>
    </section>}

    {featured.length > 0 && <section className="shopSection">
      <div className="sectionHeading"><div><h2><Pin size={16} /> Sản phẩm nổi bật</h2><span>Được shop ghim ở trang chủ</span></div></div>
      <div className="grid marketplaceProductGrid">{featured.map(p => <ProductCard p={p} key={p.id} />)}</div>
    </section>}

    <section className="shopSection" id="shop-products">
      <div className="sectionHeading"><div><h2>Tất cả sản phẩm</h2><span>{COMMERCIAL_LIVE ? `Trang ${page}` : `${products.length} sản phẩm đang bán`}</span></div></div>
      {rest.length > 0
        ? <div className="grid marketplaceProductGrid">{rest.map(p => <ProductCard p={p} key={p.id} />)}</div>
        : featured.length === 0 && <div className="empty"><div>💐</div><h2>{page > 1 ? 'Trang này không còn sản phẩm' : 'Shop chưa đăng sản phẩm'}</h2>{page === 1 && <p>Quay lại sau nhé!</p>}</div>}
      {COMMERCIAL_LIVE && (page > 1 || data.has_more) && (
        <nav className="searchTips searchPagination" aria-label="Phân trang sản phẩm của shop">
          <button type="button" disabled={page === 1} onClick={() => setParams({ page: page - 1 })}>Trang trước</button>
          <button type="button" disabled={!data.has_more || page >= 5000} onClick={() => setParams({ page: page + 1 })}>Trang sau</button>
        </nav>
      )}
    </section>

    <section className="shopInfoRow">
      <div className="dataCard"><b><Clock3 size={14} /> Giờ mở cửa</b><p>{shop.opening_time && shop.closing_time ? `${shop.opening_time} – ${shop.closing_time}` : 'Giờ mở cửa chưa được công bố'}</p></div>
      <div className="dataCard"><b><Pin size={14} /> Khu vực</b><p>{[shop.district, shop.city].filter(Boolean).join(', ') || 'Đang cập nhật'}</p></div>
      <div className="dataCard"><b><Truck size={14} /> Giao hàng</b><p>Phí do hệ thống tính khi nhập địa chỉ{shop.delivery_radius_km ? ` · bán kính ${shop.delivery_radius_km}km` : ''}{shop.service_area ? ` · ${shop.service_area}` : ''}</p></div>
    </section>
  </main>
}
