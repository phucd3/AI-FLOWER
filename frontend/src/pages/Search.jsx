import { SlidersHorizontal, Sparkles, LoaderCircle } from 'lucide-react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { useEffect, useState } from 'react'
import { normalizeCatalogProduct, useStore } from '../context/StoreContext'
import { api, COMMERCIAL_LIVE } from '../services/api'
import ProductCard from '../components/ProductCard'
import CatalogSearch from '../components/CatalogSearch'
import { suggestionDestination } from '../utils/catalogSuggestions'
import { productPrice, soldQuantity } from '../utils/storefrontProduct'
import { catalogPageNumber, maxVnd, normVi, parseSearchQuery, searchQuery } from '../utils/storefrontSearch'

const CATEGORIES = ['Tất cả', 'Sinh nhật', 'Tình yêu', 'Kỷ niệm', 'Tốt nghiệp', 'Giáng sinh', 'Khai trương']

export default function SearchPage() {
  const { products, catalogLoading: baseLoading, error: baseError, retryCatalog, user } = useStore()
  const [params, setParams] = useSearchParams()
  const navigate = useNavigate()
  const activeQuery = searchQuery(params.get('q'))
  const page = catalogPageNumber(params.get('page'))
  const category = params.get('category')
  const cat = CATEGORIES.find(value => normVi(value) === normVi(category)) || 'Tất cả'
  const sortParam = params.get('sort')
  const sort = ['priceAsc', 'priceDesc', 'rating', 'best_selling'].includes(sortParam) ? sortParam : 'relevance'
  const rawPriceLimit = params.get('max')
  const priceLimit = maxVnd(rawPriceLimit)
  const invalidUrlPrice = Boolean(rawPriceLimit && priceLimit == null)
  const minRating = ['4', '4.5'].includes(params.get('rating')) ? params.get('rating') : ''
  const [q, setQ] = useState(activeQuery)
  const [maxPrice, setMaxPrice] = useState(priceLimit == null ? '' : String(priceLimit))
  const [showFilters, setShowFilters] = useState(false)
  const [searching, setSearching] = useState(false)
  const [semanticState, setSemanticState] = useState({ query: '', ids: null, failed: false })
  const [pageResult, setPageResult] = useState(null)
  const [attempt, setAttempt] = useState(0)

  useEffect(() => { setQ(activeQuery) }, [activeQuery])
  useEffect(() => { setMaxPrice(priceLimit == null ? '' : String(priceLimit)) }, [priceLimit])

  const updateParams = patch => {
    const values = new URLSearchParams(params)
    if (!Object.hasOwn(patch, 'page')) values.delete('page')
    for (const [key, value] of Object.entries(patch)) {
      if (!value || value === 'Tất cả' || value === 'relevance') values.delete(key)
      else values.set(key, value)
    }
    if (values.toString() !== params.toString()) setParams(values)
  }
  const submitQuery = (value = q, item) => {
    if (item?.product_id || item?.shop_id) navigate(suggestionDestination(value, item))
    else updateParams({q: searchQuery(value)})
  }
  const invalidPrice = maxPrice.trim() !== '' && maxVnd(maxPrice) == null
  const semanticSearch = async () => {
    if (!activeQuery || searching) return
    setSearching(true)
    try {
      const result = await api.aiSearch({ message: activeQuery, max_products: 12 })
      if (page !== 1) updateParams({ page: null })
      setSemanticState({query: activeQuery, ids: result?.semantic_enabled && Array.isArray(result.products) && result.products.length
        ? result.products.map(p => p.id) : null, failed: false})
    } catch {
      setSemanticState({query: activeQuery, ids: null, failed: true})
    } finally { setSearching(false) }
  }

  const { queryMax, tokens, invalidBudget } = parseSearchQuery(activeQuery)
  const semanticIds = semanticState.query === activeQuery && semanticState.ids ? new Set(semanticState.ids) : null
  const semanticOrder = semanticIds ? new Map(semanticState.ids.map((id, idx) => [id, idx])) : null

  const requestParams = new URLSearchParams({ page: String(page), sort })
  if (activeQuery) requestParams.set('q', activeQuery)
  if (cat !== 'Tất cả') requestParams.set('category', cat)
  if (minRating) requestParams.set('min_rating', minRating)
  const cap = Math.min(priceLimit ?? Infinity, queryMax ?? Infinity)
  if (cap < 10 ** 15) requestParams.set('max_vnd', String(cap))
  for (const id of [...(semanticIds || [])].slice(0, 12)) requestParams.append('recommended', String(id))
  const query = requestParams.toString()
  const ready = pageResult?.query === query && pageResult?.attempt === attempt

  useEffect(() => {
    if (!COMMERCIAL_LIVE || invalidBudget) return
    const controller = new AbortController()
    api.catalogPage(query, controller.signal).then(result => {
      if (controller.signal.aborted) return
      if (!Array.isArray(result.items)) throw new Error('Danh mục không hợp lệ.')
      setPageResult({ query, attempt, ...result, items: result.items.map(normalizeCatalogProduct) })
    }).catch(error => {
      if (!controller.signal.aborted) setPageResult({ query, attempt, error })
    })
    return () => controller.abort()
  }, [query, attempt, invalidBudget])

  const catalogLoading = COMMERCIAL_LIVE ? !invalidBudget && !ready : baseLoading
  const error = COMMERCIAL_LIVE ? !invalidBudget && ready && pageResult.error : baseError
  const prices = new Map(products.map(product => [product.id, productPrice(product)?.min ?? null]))
  const priceOf = p => prices.get(p.id)
  const filtered = (COMMERCIAL_LIVE ? [] : products).filter(p => {
    if (invalidBudget) return false
    const catNorm = normVi(cat)
    const occasionHay = normVi(`${p.category || ''} ${p.occasion || ''}`)
    if (cat !== 'Tất cả' && !occasionHay.includes(catNorm)) return false
    const pPrice = priceOf(p)
    if (priceLimit != null && (pPrice == null || pPrice > priceLimit)) return false
    if (queryMax != null && (pPrice == null || pPrice > queryMax)) return false
    if (minRating && (p.rating == null || Number(p.rating) < Number(minRating))) return false
    if (semanticIds && semanticIds.has(p.id)) return true
    if (!tokens.length) return true
    const hay = normVi(`${p.name} ${p.shop} ${p.description} ${p.flower_type} ${p.color} ${p.occasion} ${p.category}`)
    return tokens.every(tok => hay.includes(tok))
  })

  const list = COMMERCIAL_LIVE ? (!invalidBudget && ready ? pageResult.items || [] : []) : [...filtered].sort((a, b) => {
    if (sort === 'priceAsc' || sort === 'priceDesc') {
      const first = priceOf(a), second = priceOf(b)
      if (first == null || second == null) return Number(first == null) - Number(second == null)
      return sort === 'priceAsc' ? first - second : second - first
    }
    if (sort === 'rating') return (b.rating ?? -1) - (a.rating ?? -1)
    if (sort === 'best_selling') return (soldQuantity(b.sold_quantity) ?? -1) - (soldQuantity(a.sold_quantity) ?? -1)
    return semanticOrder ? ((semanticOrder.get(a.id) ?? 999) - (semanticOrder.get(b.id) ?? 999)) : 0
  })

  const clearSearch = () => {
    setQ('')
    updateParams({ q: '' })
  }

  return (
    <main className="page searchPage">
      {/* Header */}
      <div className="pageHeader">
        <span className="eyebrow"><Sparkles size={13} /> KHÁM PHÁ SẢN PHẨM</span>
        <h1>Tìm bó hoa phù hợp</h1>
        <p>Gõ điều bạn mong muốn, AI FLOWER sẽ giúp bạn tìm nhanh hơn.</p>
      </div>

      <CatalogSearch className="searchPageCatalogSearch" value={q} onChange={setQ}
        label="Từ khóa tìm kiếm" placeholder="Tìm hoa, shop, màu sắc…"
        onSubmit={submitQuery} onClear={clearSearch}/>

      {/* Quick tips */}
      <p className="searchTips">Tìm theo tên hoa, cửa hàng, màu sắc, dịp tặng hoặc khoảng ngân sách.</p>

      {/* Category + filter toggle row */}
      <div className="filters">
        {CATEGORIES.map(c => (
          <button
            key={c}
            className={cat === c ? 'selected' : ''}
            aria-pressed={cat === c}
            onClick={() => updateParams({ category: c })}
          >
            {c}
          </button>
        ))}
        <button
          className={`filter ${showFilters ? 'selected' : ''}`}
          aria-expanded={showFilters}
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
            <select value={sort} onChange={e => updateParams({ sort: e.target.value })}>
              <option value="relevance">Phù hợp nhất</option>
              <option value="rating">Đánh giá cao</option>
              <option value="best_selling">Bán chạy đã xác minh</option>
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
              maxLength={15}
              aria-invalid={invalidPrice}
              onKeyDown={e => { if (e.key === 'Enter' && !invalidPrice) updateParams({max: maxPrice.trim()}) }}
              placeholder="Ví dụ: 500000"
            />
            {invalidPrice && <small role="alert">Nhập giá tối đa bằng số nguyên VND từ 0 trở lên.</small>}
            <button type="button" disabled={invalidPrice} onClick={() => updateParams({max: maxPrice.trim()})}>Áp dụng giá</button>
          </label>
          <label>
            Đánh giá từ
            <select value={minRating} onChange={e => updateParams({ rating: e.target.value })}>
              <option value="">Tất cả</option>
              <option value="4">4 sao trở lên</option>
              <option value="4.5">4.5 sao trở lên</option>
            </select>
          </label>
        </div>
      )}

      {invalidUrlPrice && <p role="status">Đường dẫn có giá tối đa không hợp lệ. Bộ lọc giá này đã được bỏ qua.</p>}
      {invalidBudget && <p role="alert">Ngân sách trong từ khóa chưa hợp lệ.</p>}
      {user?.role === 'CUSTOMER' && activeQuery && !invalidBudget && <button className="ghost" type="button" disabled={searching} onClick={semanticSearch}>Tìm theo ngữ nghĩa</button>}
      {semanticState.query === activeQuery && semanticState.failed && <p role="status">Tìm theo ngữ nghĩa tạm gián đoạn. Đang hiển thị kết quả theo từ khóa.</p>}

      {/* Result meta toolbar */}
      <div className="resultToolbar">
        <p className="resultCount">
          {catalogLoading ? 'Đang tải danh mục…' : searching ? 'Đang tìm theo ngữ nghĩa…' : `${list.length} sản phẩm${COMMERCIAL_LIVE ? ' trên trang này' : ''}`}
        </p>
        <span style={{ fontSize: 11, color: 'var(--c-muted)' }}>
          {semanticIds ? 'Tìm kiếm ngữ nghĩa AI' : sort === 'relevance' ? (activeQuery ? 'Kết quả theo từ khóa' : 'Danh mục sản phẩm') : 'Đã áp dụng sắp xếp'}
        </span>
      </div>

      {/* Results */}
      {error ? (
        <div className="notice" role="alert">Không thể tải danh mục sản phẩm. <button type="button" onClick={COMMERCIAL_LIVE ? () => setAttempt(n => n + 1) : retryCatalog}>Thử lại</button></div>
      ) : catalogLoading ? (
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
      {COMMERCIAL_LIVE && !error && !catalogLoading && (page > 1 || pageResult?.hasMore) && (
        <nav className="searchTips" aria-label="Phân trang sản phẩm">
          <button type="button" disabled={page === 1} onClick={() => updateParams({ page: page - 1 === 1 ? null : page - 1 })}>Trang trước</button>
          <span>Trang {page}</span>
          <button type="button" disabled={!pageResult?.hasMore || page >= 5000} onClick={() => updateParams({ page: page + 1 })}>Trang sau</button>
        </nav>
      )}
    </main>
  )
}
