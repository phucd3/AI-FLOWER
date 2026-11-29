import { Search, SlidersHorizontal, Sparkles, LoaderCircle, X } from 'lucide-react'
import { useSearchParams } from 'react-router-dom'
import { useEffect, useState } from 'react'
import { useStore } from '../context/StoreContext'
import { api } from '../services/api'
import ProductCard from '../components/ProductCard'

const CATEGORIES = ['Tất cả', 'Sinh nhật', 'Tình yêu', 'Kỷ niệm', 'Tốt nghiệp', 'Giáng sinh', 'Khai trương']

function normVi(text) {
  return String(text || '')
    .toLowerCase()
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .replace(/đ/g, 'd')
    .replace(/\s+/g, ' ')
    .trim()
}

function parseSearchQuery(raw) {
  let text = normVi(raw)
  let queryMax = null
  const budgetMatch = text.match(/(?:duoi|toi da|khong qua|<=)\s*([0-9]+(?:[.,][0-9]+)?)\s*(k|nghin|ngan|trieu|tr|d|vnd)?\b/)
  if (budgetMatch) {
    const rawNum = budgetMatch[1]
    const unit = budgetMatch[2] || ''
    let val = /^[0-9]{1,3}(?:[.,][0-9]{3})+$/.test(rawNum)
      ? Number(rawNum.replace(/[.,]/g, ''))
      : Number(rawNum.replace(/,/g, '.'))
    if (unit === 'k' || unit === 'nghin' || unit === 'ngan') val *= 1000
    else if (unit === 'trieu' || unit === 'tr') val *= 1000000
    else if (val < 10000 && !unit) val *= 1000
    if (Number.isFinite(val) && val > 0) queryMax = val
    text = (text.slice(0, budgetMatch.index) + ' ' + text.slice(budgetMatch.index + budgetMatch[0].length)).trim()
  }
  const tokens = text.split(' ').filter(t => t && !['hoa', 'bo', 'tang', 'mua', 'tim', 'cho', 'mau'].includes(t))
  return { queryMax, tokens }
}

export default function SearchPage() {
  const { products, loading, error, user } = useStore()
  const [params, setParams] = useSearchParams()

  const [q, setQ] = useState(params.get('q') || '')
  const [cat, setCat] = useState(params.get('category') || 'Tất cả')
  const [sort, setSort] = useState(params.get('sort') || 'relevance')
  const [maxPrice, setMaxPrice] = useState(params.get('max') || '')
  const [minRating, setMinRating] = useState(params.get('rating') || '')
  const [showFilters, setShowFilters] = useState(false)
  const [searching, setSearching] = useState(false)
  const [semanticState, setSemanticState] = useState({ query: '', ids: null, mode: '' })

  const activeQuery = (params.get('q') ?? q).trim()

  useEffect(() => {
    if (user?.role !== 'CUSTOMER' || !activeQuery) {
      setSemanticState({ query: '', ids: null, mode: '' })
      return undefined
    }
    let alive = true
    api.aiSearch({ message: activeQuery, max_products: 12 })
      .then(result => {
        if (!alive) return
        if (result?.semantic_enabled && Array.isArray(result.products) && result.products.length > 0) {
          setSemanticState({ query: activeQuery, ids: result.products.map(p => p.id), mode: result.retrieval_mode || 'semantic' })
        } else {
          setSemanticState({ query: activeQuery, ids: null, mode: '' })
        }
      })
      .catch(() => {
        if (alive) setSemanticState({ query: activeQuery, ids: null, mode: '' })
      })
    return () => { alive = false }
  }, [activeQuery, user?.role])

  const updateParams = (next = {}) => {
    setSearching(true)
    const values = { q, ...next }
    Object.keys(values).forEach(key => {
      if (!values[key] || values[key] === 'Tất cả' || values[key] === 'relevance') delete values[key]
    })
    setParams(values)
    setTimeout(() => setSearching(false), 300)
  }

  const priceOf = p => {
    const prices = (p.variants || []).map(v => Number(v.price)).filter(v => Number.isFinite(v) && v > 0)
    return prices.length ? Math.min(...prices) : Number(p.base_price ?? 0)
  }

  const { queryMax, tokens } = parseSearchQuery(q)
  const semanticIds = semanticState.query === activeQuery && semanticState.ids ? new Set(semanticState.ids) : null
  const semanticOrder = semanticIds ? new Map(semanticState.ids.map((id, idx) => [id, idx])) : null

  const filtered = products.filter(p => {
    const catNorm = normVi(cat)
    const occasionHay = normVi(`${p.category || ''} ${p.occasion || ''}`)
    if (cat !== 'Tất cả' && !occasionHay.includes(catNorm)) return false
    const pPrice = priceOf(p)
    if (maxPrice && pPrice > Number(maxPrice)) return false
    if (queryMax != null && pPrice > queryMax) return false
    if (minRating && Number(p.rating) < Number(minRating)) return false
    if (semanticIds && semanticIds.has(p.id)) return true
    if (!tokens.length) return true
    const hay = normVi(`${p.name} ${p.shop} ${p.description} ${p.flower_type} ${p.color} ${p.occasion} ${p.category}`)
    return tokens.every(tok => hay.includes(tok))
  })

  const list = [...filtered].sort((a, b) =>
    sort === 'priceAsc' ? priceOf(a) - priceOf(b) :
    sort === 'priceDesc' ? priceOf(b) - priceOf(a) :
    sort === 'rating' ? Number(b.rating) - Number(a.rating) :
    semanticOrder ? ((semanticOrder.get(a.id) ?? 999) - (semanticOrder.get(b.id) ?? 999)) : 0
  )

  const clearSearch = () => {
    setQ('')
    updateParams({ q: '' })
  }

  return (
    <main className="page searchPage">
      {/* Header */}
      <div className="pageHeader">
        <span className="eyebrow"><Sparkles size={13} /> KHÁM PHÁ MARKETPLACE</span>
        <h1>Tìm bó hoa phù hợp</h1>
        <p>Gõ điều bạn mong muốn, AI FLOWER sẽ giúp bạn tìm nhanh hơn.</p>
      </div>

      {/* Search bar */}
      <div
        className={`search large premiumSearch ${searching ? 'isSearching' : ''}`}
        style={{
          display: 'flex', alignItems: 'center', gap: 10,
          padding: '10px 14px', marginBottom: 16,
        }}
      >
        <Search size={18} style={{ color: 'var(--c-muted)', flexShrink: 0 }} />
        <input
          value={q}
          onChange={e => setQ(e.target.value)}
          onKeyDown={e => e.key === 'Enter' && updateParams()}
          placeholder="Tìm hoa, shop, màu sắc..."
          style={{ border: 'none', outline: 'none', flex: 1, fontSize: 14, background: 'transparent', color: 'var(--c-title)' }}
        />
        {q && (
          <button
            type="button"
            onClick={clearSearch}
            style={{ display: 'grid', placeItems: 'center', color: 'var(--c-muted)' }}
            aria-label="Xóa từ khóa"
          >
            <X size={16} />
          </button>
        )}
        {searching
          ? <LoaderCircle className="searchSpinner" size={18} style={{ color: 'var(--c-primary)', flexShrink: 0 }} />
          : null
        }
        <button
          onClick={() => updateParams()}
          style={{
            flexShrink: 0,
            background: 'var(--c-primary)',
            color: '#fff',
            border: 'none',
            borderRadius: 'var(--r-lg)',
            padding: '10px 20px',
            fontWeight: 700,
            fontSize: 13,
            cursor: 'pointer',
          }}
        >
          {searching ? 'Đang tìm…' : 'Tìm kiếm'}
        </button>
      </div>

      {/* Quick tips */}
      <div className="searchTips">
        ✨ Thử:{' '}
        <button onClick={() => { setQ('hoa sinh nhật'); updateParams({ q: 'hoa sinh nhật' }) }}>hoa sinh nhật</button>
        <button onClick={() => { setQ('hoa tặng mẹ'); updateParams({ q: 'hoa tặng mẹ' }) }}>hoa tặng mẹ</button>
        <button onClick={() => { setQ('dưới 500.000đ'); updateParams({ q: 'dưới 500.000đ' }) }}>dưới 500.000đ</button>
      </div>

      {/* Category + filter toggle row */}
      <div className="filters">
        {CATEGORIES.map(c => (
          <button
            key={c}
            className={cat === c ? 'selected' : ''}
            onClick={() => { setCat(c); updateParams({ category: c }) }}
          >
            {c}
          </button>
        ))}
        <button
          className={`filter ${showFilters ? 'selected' : ''}`}
          onClick={() => setShowFilters(v => !v)}
          style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}
        >
          <SlidersHorizontal size={15} /> Bộ lọc
        </button>
      </div>

      {/* Collapsible filter panel */}
      {showFilters && (
        <div className="filterPanel">
          <label>
            Sắp xếp
            <select value={sort} onChange={e => { setSort(e.target.value); updateParams({ sort: e.target.value }) }}>
              <option value="relevance">Phù hợp nhất</option>
              <option value="rating">Đánh giá cao</option>
              <option value="priceAsc">Giá thấp đến cao</option>
              <option value="priceDesc">Giá cao đến thấp</option>
            </select>
          </label>
          <label>
            Giá tối đa
            <input
              inputMode="numeric"
              value={maxPrice}
              onChange={e => setMaxPrice(e.target.value)}
              onBlur={() => updateParams({ max: maxPrice })}
              placeholder="Ví dụ: 500000"
            />
          </label>
          <label>
            Đánh giá từ
            <select value={minRating} onChange={e => { setMinRating(e.target.value); updateParams({ rating: e.target.value }) }}>
              <option value="">Tất cả</option>
              <option value="4">4 sao trở lên</option>
              <option value="4.5">4.5 sao trở lên</option>
            </select>
          </label>
        </div>
      )}

      {/* Result meta toolbar */}
      <div className="resultToolbar">
        <p className="resultCount">
          {searching ? 'Đang sắp xếp kết quả…' : `${list.length} sản phẩm`}
        </p>
        <span style={{ fontSize: 11, color: 'var(--c-muted)' }}>
          {semanticIds ? 'Tìm kiếm ngữ nghĩa AI' : sort === 'relevance' ? 'Đề xuất cho bạn' : 'Đã áp dụng sắp xếp'}
        </span>
      </div>

      {/* Results */}
      {error ? (
        <div className="notice" role="alert">Không thể tải catalog. {error}</div>
      ) : loading ? (
        <div className="empty" role="status">
          <LoaderCircle className="spin" size={28} />
          <p>Đang tải sản phẩm...</p>
        </div>
      ) : list.length ? (
        <div className="grid resultGrid marketplaceProductGrid">
          {list.map((p, index) => (
            <div
              className="resultReveal"
              style={{ '--delay': `${index * 40}ms` }}
              key={p.id}
            >
              <ProductCard p={p} />
            </div>
          ))}
        </div>
      ) : (
        <div className="empty">
          <div>🌷</div>
          <h3>Chưa tìm thấy bó hoa phù hợp</h3>
          <p>Thử từ khóa khác hoặc mở bộ lọc để điều chỉnh nhu cầu.</p>
        </div>
      )}
    </main>
  )
}
