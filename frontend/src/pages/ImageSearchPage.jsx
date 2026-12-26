import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { ArrowLeft, Camera, Crop, ImagePlus, Search, Sparkles, X } from 'lucide-react'
import ProductCard from '../components/ProductCard'
import VisualSearchCamera from '../components/VisualSearchCamera'
import VisualSearchCrop from '../components/VisualSearchCrop'
import { useStore } from '../context/StoreContext'
import { api } from '../services/api'
import { localImageCapability, imageSearchError, searchCatalogImage } from '../services/aiService'
import { embedLocalImage } from '../services/localImage'
import { normalizeImageSearchResult } from '../utils/imageSearchResult'
import { stageVisualSearchHandoff } from '../utils/visualSearchHandoff'
import { IMAGE_TYPES, ORIGINAL_FRAME, confirmedSearchPhoto, decodeSearchPhoto, renderSearchFrame } from '../utils/visualSearchImage'
import './visual-search.css'

const accepted = new Set(['EXACT_MATCH', 'HIGH_CONFIDENCE_SIMILAR'])

export default function ImageSearchPage() {
  const navigate = useNavigate()
  const { user, loading } = useStore()
  const [model, setModel] = useState(undefined)
  const [requiresCustomer, setRequiresCustomer] = useState(false)
  const canSearch = model && (!requiresCustomer || user?.role === 'CUSTOMER')
  const [photo, setPhoto] = useState(null)
  const [frame, setFrame] = useState(ORIGINAL_FRAME)
  const [camera, setCamera] = useState(false)
  const [draft, setDraft] = useState(null)
  const editing = draft !== null
  const [decoding, setDecoding] = useState(false)
  const [sort, setSort] = useState('match')
  const [progress, setProgress] = useState(null)
  const [error, setError] = useState('')
  const [result, setResult] = useState(null)
  const [showResults, setShowResults] = useState(false)
  const resultsTitle = useRef(null)
  const fileInput = useRef(null)
  const nativeInput = useRef(null)
  const preview = useRef(null)
  const previewButton = useRef(null)
  const focusPreview = useRef(false)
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
        setRequiresCustomer(data.standalone_visual_search?.requires_active_customer === true)
      }
    }).catch(() => { if (!controller.signal.aborted) setModel(null) })
    return () => {
      controller.abort()
      pending.current?.abort()
      photoGeneration.current += 1
      photoRef.current?.bitmap.close()
    }
  }, [])

  useLayoutEffect(() => {
    if (photo && preview.current) renderSearchFrame(preview.current, photo.bitmap, frame, 800)
    if (focusPreview.current && previewButton.current) {
      focusPreview.current = false
      previewButton.current.focus({ preventScroll: true })
    }
  }, [photo, frame, camera, editing, showResults])

  useLayoutEffect(() => {
    if (showResults) resultsTitle.current?.focus()
  }, [showResults])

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
      setDraft(null)
      setResult(null)
    } catch (error) {
      if (generation === photoGeneration.current) setError(error.message)
    } finally {
      if (generation === photoGeneration.current) setDecoding(false)
    }
  }

  function beginCrop() {
    cancelSearch()
    setDraft(frame)
  }

  function finishCrop(apply) {
    focusPreview.current = true
    if (apply && Object.keys(frame).some(key => frame[key] !== draft[key])) {
      cachedEmbedding.current = null
      setResult(null)
      setError('')
      setFrame(draft)
    }
    setDraft(null)
  }

  function returnToPhoto() {
    cancelSearch()
    setError('')
    focusPreview.current = true
    setShowResults(false)
  }

  async function search(selectedFrame = frame) {
    if (!photo || !canSearch || pending.current || decoding || camera) return
    if (draft) finishCrop(true)
    const controller = new AbortController()
    pending.current = controller
    setResult(null)
    setError('')
    setProgress('Đang chuẩn bị ảnh…')
    setShowResults(true)
    try {
      let embedding = cachedEmbedding.current
      if (!embedding) {
        const selected = await confirmedSearchPhoto(photo, selectedFrame)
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
      const found = await searchCatalogImage(embedding, {}, controller.signal, requiresCustomer)
      if (pending.current === controller) setResult(found)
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
  const askAssistant = () => {
    stageVisualSearchHandoff(user.id, products, '')
    navigate('/ai', { state: { visualSearch: true } })
  }

  return <main className="visualSearch">
    {!showResults && <Link className="vsBack" to="/search"><ArrowLeft size={16}/> Khám phá hoa</Link>}
    <div className="vsHeader" hidden={showResults}>
      <h1 ref={title} tabIndex={-1}>Tìm hoa bằng ảnh</h1>
      <p>Chọn ảnh mẫu hoặc chụp bó hoa bạn thích để tìm các sản phẩm tương đồng.</p>
    </div>

    <div className="vsWork" hidden={showResults}>
      <section className="vsSource" aria-label="Ảnh tìm kiếm">
        <input ref={fileInput} type="file" accept={IMAGE_TYPES} onChange={choose} hidden/>
        <input ref={nativeInput} type="file" accept={IMAGE_TYPES} capture="environment" onChange={choose} hidden/>
        {camera ? <VisualSearchCamera onClose={() => setCamera(false)} onPhoto={replacePhoto}
          onFile={() => fileInput.current.click()} onNativeCapture={() => nativeInput.current.click()}/> :
          editing ? <VisualSearchCrop bitmap={photo.bitmap} frame={draft} onChange={setDraft}
            onApply={() => finishCrop(true)} onCancel={() => finishCrop(false)}
            onSearch={() => search(draft)} searchDisabled={!canSearch}/> :
          <div className="vsDrop" onDragOver={event => event.preventDefault()}
            onDrop={event => { event.preventDefault(); replacePhoto(event.dataTransfer.files[0]) }}>
            {photo ? <div className="vsPhoto">
              <button ref={previewButton} className="vsPreviewButton" type="button" onClick={beginCrop} disabled={decoding} aria-label="Chỉnh vùng ảnh">
                <canvas className="vsPreview" ref={preview} role="img" aria-label="Vùng ảnh sẽ dùng để tìm"/>
                <span className="vsCropBadge"><Crop size={16}/> Chỉnh vùng ảnh</span>
              </button>
              <button className="vsPrimary vsImageSearch" type="button" disabled={!canSearch || decoding} onClick={() => search()}>
                <Search size={17} aria-hidden="true"/> Tìm sản phẩm
              </button>
            </div> :
              <div className="vsPlaceholder"><ImagePlus size={38}/><strong>Kéo thả ảnh vào đây</strong><span>JPG, PNG hoặc WebP · tối đa 8 MB</span></div>}
            <div className="vsRow">
              <button type="button" onClick={() => fileInput.current.click()}><ImagePlus size={17}/> {photo ? 'Thay ảnh' : 'Chọn ảnh'}</button>
              <button type="button" onClick={() => { cancelSearch(); setCamera(true) }}><Camera size={17}/> {photo ? 'Chụp lại' : 'Mở camera'}</button>
            </div>
          </div>}

        {!editing && <div className="vsSearchActions">
          {model === null && <p role="status">Tìm ảnh chưa khả dụng trên môi trường này. <Link to="/search">Tìm bằng mô tả</Link></p>}
          {model && requiresCustomer && !loading && !user && <p role="status">
            <Link to="/login" state={{ from: '/image-search' }}>Đăng nhập tài khoản Khách hàng</Link> để tìm ảnh.
          </p>}
          {model && requiresCustomer && user && !canSearch && <p role="status">Tính năng tìm ảnh dành cho Khách hàng.</p>}
          {canSearch && <small className="vsNote">Ảnh xử lý trên thiết bị. Lần đầu có thể tải mô hình khoảng 63 MB.</small>}
          {decoding && <p role="status">Đang đọc ảnh…</p>}
          {error && <p role="alert" className="vsError">{error}</p>}
        </div>}
      </section>
    </div>

    {showResults && <section className="vsResults" aria-labelledby="visual-results">
      <div className="vsResultHeader">
        <button type="button" onClick={returnToPhoto}><ArrowLeft size={17} aria-hidden="true"/> Quay lại ảnh</button>
        <h1 id="visual-results" ref={resultsTitle} tabIndex={-1}>Kết quả tìm sản phẩm</h1>
      </div>
      <div className="vsRow vsBetween">
        {!!products.length && <label>Sắp xếp <select value={sort} onChange={e => setSort(e.target.value)}>
          <option value="match">Độ phù hợp</option><option value="priceAsc">Giá thấp đến cao</option>
          <option value="priceDesc">Giá cao đến thấp</option><option value="rating">Đánh giá</option>
        </select></label>}
      </div>
      {progress && <div className="vsSearchStatus">
        <p role="status">{typeof progress === 'string' ? progress : progress.text}</p>
        {typeof progress === 'object' && progress.total > 0 && <progress aria-label="Tải mô hình" value={progress.loaded} max={progress.total}/>}
        <button type="button" onClick={returnToPhoto}><X size={16} aria-hidden="true"/> Dừng tìm</button>
      </div>}
      {error && <p role="alert" className="vsError">{error}</p>}
      {result && <div role="status" className="vsSummary">
        {products.length ? `${products.length} sản phẩm · ${result.status === 'EXACT_MATCH' ? 'Khớp ảnh mẫu' : 'Ảnh tương đồng'}` : result.message}
      </div>}
      <div className="vsGrid">{products.map(p => {
        const detail = `/product/${p.id}` + (p.variants.length === 1 ? `?variant=${p.variants[0].id}` : '')
        return <ProductCard key={p.id} p={p} detailPath={detail} detailLabel="Chọn mẫu"/>
      })}</div>
      {result && accepted.has(result.status) && products.length > 0 &&
        (user?.role === 'CUSTOMER' ? <button type="button" className="vsAsk" onClick={askAssistant}><Sparkles size={17}/> Nhờ AI tư vấn thêm</button> :
          <Link className="vsAsk" to="/login" state={{ from: '/ai' }}><Sparkles size={17}/> Đăng nhập để nhờ AI tư vấn</Link>)}
    </section>}
  </main>
}
