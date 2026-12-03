import { Link, useNavigate } from 'react-router-dom'
import { Search, Sparkles, Image, ArrowRight, Camera, WandSparkles, LoaderCircle, Zap, MessageCircle } from 'lucide-react'
import { useState } from 'react'
import ProductCard from '../components/ProductCard'
import { useStore } from '../context/StoreContext'
import { COMMERCIAL_LIVE } from '../services/api'

const FeatureHeading = COMMERCIAL_LIVE ? 'h2' : 'h3'

export default function Home() {
  const [q, setQ] = useState('')
  const [focus, setFocus] = useState(false)
  const { products, catalogLoading, error, retryCatalog } = useStore()
  const navigate = useNavigate()

  const quickSearch = value => {
    value = value.trim().slice(0, 200)
    setQ(value)
    navigate(`/search?q=${encodeURIComponent(value)}`)
  }

  const suggestions = [
    'Hoa tặng mẹ dưới 500.000đ',
    'Hoa sinh nhật pastel',
    'Bó hoa hồng đỏ',
    'Hoa khai trương sang trọng',
  ]

  const features = [
    {
      icon: <Sparkles size={22} />,
      title: 'AI tư vấn theo nhu cầu',
      text: 'Nói ngân sách, người nhận, dịp tặng và phong cách. Bạn có thể yêu cầu AI gợi ý sản phẩm.',
    },
    {
      icon: <Image size={22} />,
      title: 'Tìm bằng hình ảnh',
      text: 'Gửi ảnh mẫu bạn thích. Kết quả được đưa thẳng vào AI Chat để bạn hỏi tiếp.',
    },
    {
      icon: <span style={{ fontSize: 22 }}>🏪</span>,
      title: 'Sàn hoa nhiều cửa hàng',
      text: 'Xem sản phẩm, giá, đánh giá và dịch vụ của các cửa hàng đang hoạt động.',
    },
  ]

  return (
    <main>
      {/* ── HERO ─────────────────────────────────────────────── */}
      <section className="hero">
        <div className="heroText">
          <span className="eyebrow"><Sparkles size={13} /> MUA HOA THÔNG MINH VỚI AI</span>
          <h1>
            Tìm đúng bó hoa,<br />
            <em>trao đúng cảm xúc.</em>
          </h1>
          <p>
            Tìm kiếm bằng văn bản hoặc hình ảnh. AI sẽ tư vấn, so sánh và đưa
            sản phẩm phù hợp trực tiếp vào cuộc trò chuyện.
          </p>

          {/* Search bar */}
          <div
            className={`search premiumSearch ${focus ? 'isFocused' : ''}`}
            onFocus={() => setFocus(true)}
            onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget)) setFocus(false) }}
            style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '8px 10px', marginTop: 24 }}
          >
            <Search size={20} style={{ color: 'var(--c-muted)', flexShrink: 0 }} />
            <input
              value={q}
              maxLength={200}
              onChange={e => setQ(e.target.value)}
              onKeyDown={e => e.key === 'Enter' && quickSearch(q)}
              aria-label="Tìm kiếm sản phẩm"
              placeholder="Bạn đang tìm bó hoa cho ai?"
              style={{ border: 'none', outline: 'none', flex: 1, fontSize: 14, background: 'transparent', color: 'var(--c-title)' }}
            />
            <button
              type="button"
              className="voiceHint"
              title="Tìm bằng hình ảnh"
              onClick={() => navigate('/ai')}
              style={{ display: 'grid', placeItems: 'center', width: 36, height: 36, borderRadius: 'var(--r-md)', color: 'var(--c-primary)', background: 'var(--c-primary-light)', border: '1px solid rgba(157,92,101,.15)' }}
            >
              <Camera size={16} />
            </button>
            <button
              type="button"
              onClick={() => quickSearch(q)}
            >
              Tìm kiếm
            </button>

            {focus && (
              <div className="searchSuggest">
                <div className="suggestLabel"><WandSparkles size={12} /> Gợi ý cho bạn</div>
                {suggestions.map(item => (
                  <button key={item} type="button" onClick={() => quickSearch(item)}>
                    <Search size={13} style={{ marginRight: 6, color: 'var(--c-muted)' }} />
                    {item}
                  </button>
                ))}
              </div>
            )}
          </div>

          <div className="searchMicrocopy">Tìm theo dịp, màu sắc hoặc ngân sách</div>

          {/* Quick chips */}
          <div className="chips" aria-label="Tìm kiếm nhanh" style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 16 }}>
            {[
              { emoji: '🌹', label: 'Hoa tình yêu', q: 'hoa tình yêu' },
              { emoji: '🌻', label: 'Sinh nhật', q: 'sinh nhật' },
              { emoji: '🎉', label: 'Khai trương', q: 'khai trương' },
              { emoji: '💍', label: 'Cưới', q: 'cưới' },
            ].map(item => (
              <button key={item.q} type="button" onClick={() => quickSearch(item.q)}>
                {item.emoji} {item.label}
              </button>
            ))}
          </div>

          {/* Trust row */}
          <div className="heroTrust" style={{ display: 'flex', gap: 20, flexWrap: 'wrap', marginTop: 24 }}>
            <span>✓ Xem cửa hàng đang hoạt động</span>
            <span>✓ Chọn khung giờ giao hoa</span>
            <span>✓ Tư vấn bằng AI</span>
          </div>
        </div>

        {/* Hero Visual */}
        <div className="heroVisual" style={{ position: 'relative', display: 'flex', justifyContent: 'center', alignItems: 'center' }}>
          <div className="blob" style={{ width: 320, height: 320, background: 'linear-gradient(145deg, #F9E5E0 0%, #EDD9CF 100%)', borderRadius: '70% 30% 60% 40% / 40% 60% 30% 70%', display: 'grid', placeItems: 'center' }}>
            💐
          </div>
          <div
            className="floating two"
            style={{ position: 'absolute', bottom: 30, left: -10, zIndex: 5 }}
          >
            <Zap size={14} style={{ color: 'var(--c-primary)' }} /> Tìm hoa theo ảnh
          </div>
          <div
            className="floating"
            style={{ position: 'absolute', bottom: -10, right: 10, zIndex: 5 }}
          >
            <MessageCircle size={14} style={{ color: 'var(--c-sage)' }} /> Trò chuyện với AI
          </div>
        </div>
      </section>

      {/* ── FEATURES ─────────────────────────────────────────── */}
      <section className="featureGrid">
        {features.map((f, i) => (
          <div key={i}>
            <div className="featureIcon">{f.icon}</div>
            <FeatureHeading>{f.title}</FeatureHeading>
            <p>{f.text}</p>
          </div>
        ))}
      </section>

      {/* ── PRODUCTS ─────────────────────────────────────────── */}
      <section className="products">
        <div className="sectionRow">
          <div>
            <span className="eyebrow">KHÁM PHÁ</span>
            <h2>Sản phẩm nổi bật</h2>
          </div>
          <Link className="textLink" to="/search">
            Xem tất cả <ArrowRight size={15} />
          </Link>
        </div>

        {error ? (
          <div className="notice" role="alert">Không thể tải danh mục sản phẩm. <button type="button" onClick={retryCatalog}>Thử lại</button></div>
        ) : catalogLoading ? (
          <div className="empty" role="status">
            <LoaderCircle className="spin" size={28} />
            <p>Đang tải sản phẩm...</p>
          </div>
        ) : products.length === 0 ? (
          <div className="empty" role="status">
            <p>Hiện chưa có sản phẩm để hiển thị. Vui lòng quay lại sau.</p>
          </div>
        ) : (
          <div className="grid marketplaceProductGrid">
            {products.slice(0, 6).map(p => <ProductCard p={p} key={p.id} />)}
          </div>
        )}
      </section>

      {/* ── SELLER CTA STRIP ─────────────────────────────────── */}
      <section className="sellerStrip">
        <div>
          <span className="eyebrow">MULTI-VENDOR</span>
          <h2>Khám phá các cửa hàng hoa</h2>
          <p>Mỗi cửa hàng có phong cách, mức giá, biến thể và dịch vụ riêng.</p>
        </div>
        <Link to="/sellers">
          Khám phá cửa hàng <ArrowRight size={18} />
        </Link>
      </section>
    </main>
  )
}
