import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { ArrowLeft, Camera, Crop, ImagePlus, RotateCcw, RotateCw, Search, Sparkles, X } from 'lucide-react'
import ProductCard from '../components/ProductCard'
import VisualSearchCamera from '../components/VisualSearchCamera'
import { useStore } from '../context/StoreContext'
import { api } from '../services/api'
import { localImageCapability, imageSearchError, searchCatalogImage } from '../services/aiService'
import { embedLocalImage } from '../services/localImage'
import { normalizeImageSearchResult } from '../utils/imageSearchResult'
import { maxVnd } from '../utils/storefrontSearch'
import { stageVisualSearchHandoff } from '../utils/visualSearchHandoff'
import { IMAGE_TYPES, ORIGINAL_FRAME, confirmedSearchPhoto, decodeSearchPhoto, renderSearchFrame } from '../utils/visualSearchImage'
import './visual-search.css'

const initialFilters = { keyword: '', flower: '', color: '', maxPrice: '', shop: '', deliveryDate: '', shippingMethod: '' }
const accepted = new Set(['EXACT_MATCH', 'HIGH_CONFIDENCE_SIMILAR'])

export default function ImageSearchPage() {
  const navigate = useNavigate()
  const { user } = useStore()
  const [model, setModel] = useState(undefined)
  const [photo, setPhoto] = useState(null)
  const [frame, setFrame] = useState(ORIGINAL_FRAME)
  const [camera, setCamera] = useState(false)
  const [editing, setEditing] = useState(false)
  const [decoding, setDecoding] = useState(false)
  const [filters, setFilters] = useState(initialFilters)
  const [sort, setSort] = useState('match')
  const [progress, setProgress] = useState(null)
  const [error, setError] = useState('')
  const [result, setResult] = useState(null)
  const [shops, setShops] = useState([])
  const fileInput = useRef(null)
  const nativeInput = useRef(null)
  const preview = useRef(null)
  const title = useRef(null)
  const photoRef = useRef(null)
  const photoGeneration = useRef(0)
  const pending = useRef(null)
  const cachedEmbedding = useRef(null)

  useEffect(() => {
    title.current?.focus()
    const controller = new AbortController()
    api.aiCapabilities(controller.signal).then(data => {
      if (!controller.signal.aborted) {
        setModel(data.standalone_visual_search?.enabled === true ? localImageCapability(data) : null)
      }
    }).catch(() => { if (!controller.signal.aborted) setModel(null) })
    return () => {
      controller.abort()
      pending.current?.abort()
      photoGeneration.current += 1
      photoRef.current?.bitmap.close()
    }
  }, [])

  useEffect(() => {
    if (photo && preview.current) renderSearchFrame(preview.current, photo.bitmap, frame, 800)
  }, [photo, frame, camera])

  function cancelSearch() {
    pending.current?.abort()
    pending.current = null
    setProgress(null)
  }

  async function replacePhoto(file) {
    if (!file) return
    cancelSearch()
    setCamera(false)
    const generation = ++photoGeneration.current
    setDecoding(true)
    setError('')
    try {
      const bitmap = await decodeSearchPhoto(file)
      if (generation !== photoGeneration.current) { bitmap.close(); return }
      photoRef.current?.bitmap.close()
      photoRef.current = { file, bitmap }
      cachedEmbedding.current = null
      setPhoto(photoRef.current)
      setFrame(ORIGINAL_FRAME)
      setEditing(false)
      setResult(null)
    } catch (error) {
      if (generation === photoGeneration.current) setError(error.message)
    } finally {
      if (generation === photoGeneration.current) setDecoding(false)
    }
  }

  function updateFrame(patch) {
    cancelSearch()
    cachedEmbedding.current = null
    setResult(null)
    setError('')
    setFrame(current => ({ ...current, ...patch }))
  }

  function changeFilter(key, value) {
    cancelSearch()
    setResult(null)
    setError('')
    setFilters(current => ({ ...current, [key]: value,
      ...(key === 'shippingMethod' && value === 'EXTERNAL' ? { deliveryDate: '' } : {}) }))
  }

  async function search(event) {
    event.preventDefault()
    if (!photo || !model || pending.current || decoding || camera || editing) return
    const price = filters.maxPrice ? maxVnd(filters.maxPrice) : null
    if (filters.maxPrice && (price == null || price < 1)) {
      setError('Nhập giá tối đa bằng số VND nguyên lớn hơn 0.')
      return
    }
    const controller = new AbortController()
    pending.current = controller
    setResult(null)
    setError('')
    setProgress('Đang chuẩn bị ảnh…')
    try {
      let embedding = cachedEmbedding.current
      if (!embedding) {
        const selected = await confirmedSearchPhoto(photo, frame)
        controller.signal.throwIfAborted()
        embedding = await embedLocalImage(selected, { model, signal: controller.signal,
          onStatus: value => { if (pending.current === controller) setProgress(value) } })
        controller.signal.throwIfAborted()
        cachedEmbedding.current = embedding
      }
      if (embedding.image_status === 'LOW_QUALITY_IMAGE') {
        const rejected = normalizeImageSearchResult({ reply: '', image_status: embedding.image_status })
        setResult({ status: rejected.image_status, message: rejected.reply, products: [] })
        return
      }
      setProgress('Đang đối chiếu các mẫu hoa…')
      const found = await searchCatalogImage(embedding, {
        keyword: filters.keyword.trim(), color: filters.color.trim(), flower: filters.flower.trim(),
        shop_id: filters.shop ? Number(filters.shop) : null, max_price: price,
        delivery_date: filters.deliveryDate || null, shipping_method: filters.shippingMethod || null,
      }, controller.signal)
      if (pending.current !== controller) return
      setResult(found)
      setShops(old => [...new Map([...old, ...found.products.map(p => [p.shop_id, p.shop])])])
    } catch (error) {
      if (pending.current === controller) setError(imageSearchError(error))
    } finally {
      if (pending.current === controller) {
        pending.current = null
        setProgress(null)
      }
    }
  }

  const products = [...(result?.products || [])]
  if (sort === 'priceAsc') products.sort((a, b) => a.minPrice - b.minPrice)
  if (sort === 'priceDesc') products.sort((a, b) => b.minPrice - a.minPrice)
  if (sort === 'rating') products.sort((a, b) => (b.rating ?? -1) - (a.rating ?? -1) || b.reviews - a.reviews)
  const choose = event => { const file = event.target.files?.[0]; event.target.value = ''; replacePhoto(file) }
  const priceInvalid = filters.maxPrice !== '' && (maxVnd(filters.maxPrice) ?? 0) < 1
  const askAssistant = () => {
    stageVisualSearchHandoff(user.id, products, filters.keyword)
    navigate('/ai', { state: { visualSearch: true } })
  }

  return <main className="visualSearch">
    <Link className="vsBack" to="/search"><ArrowLeft size={16}/> Khám phá hoa</Link>
    <div className="vsHeader">
      <h1 ref={title} tabIndex={-1}>Tìm hoa bằng ảnh</h1>
      <p>Chọn ảnh mẫu hoặc chụp bó hoa bạn thích để tìm các sản phẩm tương đồng.</p>
    </div>

    <form className="vsWork" onSubmit={search}>
      <section className="vsSource" aria-label="Ảnh tìm kiếm">
        <input ref={fileInput} type="file" accept={IMAGE_TYPES} onChange={choose} hidden/>
        <input ref={nativeInput} type="file" accept={IMAGE_TYPES} capture="environment" onChange={choose} hidden/>
        {camera ? <VisualSearchCamera onClose={() => setCamera(false)} onPhoto={replacePhoto}
          onFile={() => fileInput.current.click()} onNativeCapture={() => nativeInput.current.click()}/> :
          <div className="vsDrop" onDragOver={event => event.preventDefault()}
            onDrop={event => { event.preventDefault(); replacePhoto(event.dataTransfer.files[0]) }}>
            {photo ? <canvas className="vsPreview" ref={preview} role="img" aria-label="Vùng ảnh sẽ dùng để tìm"/> :
              <div className="vsPlaceholder"><ImagePlus size={38}/><strong>Kéo thả ảnh vào đây</strong><span>JPG, PNG hoặc WebP · tối đa 8 MB</span></div>}
            <div className="vsRow">
              <button type="button" onClick={() => fileInput.current.click()}><ImagePlus size={17}/> {photo ? 'Thay ảnh' : 'Chọn ảnh'}</button>
              <button type="button" onClick={() => { cancelSearch(); setCamera(true) }}><Camera size={17}/> {photo ? 'Chụp lại' : 'Mở camera'}</button>
              {photo && <button type="button" disabled={editing} aria-expanded={editing} onClick={() => setEditing(true)}><Crop size={17}/> Chỉnh vùng ảnh</button>}
            </div>
          </div>}
        {photo && editing && !camera && <fieldset id="visual-crop" className="vsCrop">
          <legend>Vùng ảnh dùng để tìm</legend>
          <div className="vsRow">
            <button type="button" onClick={() => updateFrame({ rotation: (frame.rotation + 90) % 360 })}><RotateCw size={17}/> Xoay 90°</button>
            <button type="button" onClick={() => updateFrame(ORIGINAL_FRAME)}><RotateCcw size={17}/> Khôi phục ảnh gốc</button>
          </div>
          <label>Phóng to <input type="range" min="1" max="4" step=".05" value={frame.zoom} onChange={e => updateFrame({ zoom: Number(e.target.value) })}/></label>
          <label>Vị trí ngang <input type="range" min="0" max="100" value={frame.x} disabled={frame.zoom === 1} onChange={e => updateFrame({ x: Number(e.target.value) })}/></label>
          <label>Vị trí dọc <input type="range" min="0" max="100" value={frame.y} disabled={frame.zoom === 1} onChange={e => updateFrame({ y: Number(e.target.value) })}/></label>
          <button type="button" onClick={() => setEditing(false)}>Dùng vùng ảnh này</button>
        </fieldset>}
      </section>

      <section className="vsFilter" aria-label="Điều kiện tìm sản phẩm">
        <h2>Chi tiết bạn muốn tìm</h2>
        <label>Từ khóa tùy chọn<input placeholder="Ví dụ: Sofia, hoa ly hồng" maxLength={160} value={filters.keyword} onChange={e => changeFilter('keyword', e.target.value)}/></label>
        <div className="vsFields">
          <label>Loại hoa<input maxLength={60} value={filters.flower} placeholder="Hoa hồng" onChange={e => changeFilter('flower', e.target.value)}/></label>
          <label>Màu sắc<input maxLength={40} value={filters.color} placeholder="Đỏ" onChange={e => changeFilter('color', e.target.value)}/></label>
          <label>Giá tối đa (₫)<input inputMode="numeric" maxLength={18} value={filters.maxPrice} aria-invalid={priceInvalid} onChange={e => changeFilter('maxPrice', e.target.value)}/></label>
          <label>Shop<select value={filters.shop} onChange={e => changeFilter('shop', e.target.value)}><option value="">Tất cả Shop</option>{shops.map(([id, name]) => <option key={id} value={id}>{name}</option>)}</select></label>
          <label>Giao hàng<select value={filters.shippingMethod} onChange={e => changeFilter('shippingMethod', e.target.value)}>
            <option value="">Mọi hình thức</option><option value="INTERNAL">Nội thành</option><option value="EXTERNAL">Qua hãng vận chuyển</option>
          </select></label>
          <label>Ngày giao nội thành<input type="date" disabled={filters.shippingMethod === 'EXTERNAL'} value={filters.deliveryDate} onChange={e => changeFilter('deliveryDate', e.target.value)}/></label>
        </div>
        <p className="vsNote">Ngày giao dựa trên lịch của Shop. Địa chỉ và cước được xác nhận khi đặt.</p>
        {model === null && <p role="status">Tìm ảnh chưa khả dụng trên môi trường này. <Link to="/search">Tìm bằng mô tả</Link></p>}
        <div className="vsRow">
          <button className="vsPrimary" type="submit" disabled={!model || !photo || Boolean(progress) || decoding || camera || editing || priceInvalid}><Search size={18}/> Tìm sản phẩm</button>
          {progress && <button type="button" onClick={cancelSearch}><X size={16}/> Dừng tìm</button>}
        </div>
        <small className="vsNote">Ảnh xử lý trên thiết bị. Lần đầu có thể tải mô hình khoảng 63 MB.</small>
        {progress && <div role="status">{typeof progress === 'string' ? progress : progress.text}
          {typeof progress === 'object' && progress.total > 0 && <progress aria-label="Tải mô hình" value={progress.loaded} max={progress.total}/>}</div>}
        {decoding && <p role="status">Đang đọc ảnh…</p>}
        {error && <p role="alert" className="vsError">{error}</p>}
      </section>
    </form>

    <section className="vsResults" aria-labelledby="visual-results">
      <div className="vsRow vsBetween"><h2 id="visual-results">Mẫu hoa phù hợp</h2>
        {!!products.length && <label>Sắp xếp <select value={sort} onChange={e => setSort(e.target.value)}>
          <option value="match">Độ phù hợp</option><option value="priceAsc">Giá thấp đến cao</option>
          <option value="priceDesc">Giá cao đến thấp</option><option value="rating">Đánh giá</option>
        </select></label>}
      </div>
      {result ? <div role="status" className="vsSummary">
        {products.length ? `${products.length} sản phẩm · ${result.status === 'EXACT_MATCH' ? 'Khớp ảnh mẫu' : 'Ảnh tương đồng'}` : result.message}
      </div> : <p className="vsSummary">{progress ? 'Đang tìm các mẫu đạt điều kiện…' : 'Kết quả sẽ xuất hiện sau khi bạn tìm ảnh.'}</p>}
      <div className="vsGrid">{products.map(p => {
        const detail = `/product/${p.id}` + (p.variants.length === 1 ? `?variant=${p.variants[0].id}` : '')
        return <ProductCard key={p.id} p={p} detailPath={detail} detailLabel="Chọn mẫu"/>
      })}</div>
      {result && accepted.has(result.status) && products.length > 0 &&
        (user?.role === 'CUSTOMER' ? <button type="button" className="vsAsk" onClick={askAssistant}><Sparkles size={17}/> Nhờ AI tư vấn thêm</button> :
          <Link className="vsAsk" to="/login" state={{ from: '/ai' }}><Sparkles size={17}/> Đăng nhập để nhờ AI tư vấn</Link>)}
    </section>
  </main>
}
