import { clearPreviousImageCards } from '../utils/imageSearchResult'
import { useEffect, useLayoutEffect, useRef, useState, useId } from 'react'
import { Link, useNavigate, useLocation } from 'react-router-dom'
import { Image, Send, Sparkles, X, RotateCcw, ShoppingBag, GitCompare, Clock3, MessageSquare, Trash2, PanelLeftClose, PanelLeftOpen, Maximize2, Square, Flower2, ArrowUpRight, Heart, Gift, ShieldCheck, ArrowUp } from 'lucide-react'
import { sendAIMessage, sendAIImage, formatMoney, localImageCapability, imageSearchError } from '../services/aiService'
import { api, COMMERCIAL_LIVE } from '../services/api'
import { useStore } from '../context/StoreContext'
import AIProductCard from './AIProductCard'
import { activeAssistantThread, readAssistantHistory, persistAssistantThread, deleteAssistantThread, clearActiveAssistantThread } from '../utils/assistantHistory'
import { takeVisualSearchHandoff } from '../utils/visualSearchHandoff'
import './ai-assistant-ui.css'

let nextSession = 0
const newSessionId = () => globalThis.crypto?.randomUUID?.() || `chat_${Date.now()}_${++nextSession}`
const WELCOME = 'Xin chào 🌸 Mình là AI FLOWER Assistant. Hãy nói loại hoa, màu sắc, dịp tặng hoặc ngân sách. Mình sẽ tìm sản phẩm trực tiếp từ marketplace cho bạn.'
const cleanMessages = messages => messages.map(({image,...message})=>message)
const QUICK_QUESTIONS = ['Hoa tặng mẹ dưới 500.000 ₫', 'Gợi ý hoa sinh nhật màu hồng', 'Viết lời chúc sinh nhật']
export default function AIChat({ full = false, hidden = false, standalone = false }) {
  const compact = !full
  const navigate = useNavigate()
  const location = useLocation()
  const historyId = useId()
  const { user, addToCart } = useStore()
  const initialThread = useRef(activeAssistantThread(user?.id))
  const owner = useRef(user?.id)
  const [open, setOpen] = useState(full)
  const [historyOpen, setHistoryOpen] = useState(() => globalThis.matchMedia?.('(min-width: 900px)').matches ?? true)
  const [loginPrompt, setLoginPrompt] = useState(false)
  const [text, setText] = useState('')
  const [loading, setLoading] = useState(false)
  const [requestError, setRequestError] = useState(null)
  const [attachmentError, setAttachmentError] = useState('')
  const [preview, setPreview] = useState(null)
  const [localModel, setLocalModel] = useState(null)
  const [imageCapabilityLoading, setImageCapabilityLoading] = useState(COMMERCIAL_LIVE)
  const [modelConsent, setModelConsent] = useState(false)
  const [imageProgress, setImageProgress] = useState('')
  useEffect(() => {
    if (!COMMERCIAL_LIVE || !open) return
    const controller = new AbortController()
    api.aiCapabilities(controller.signal).then(result => {
      if (!controller.signal.aborted) setLocalModel(localImageCapability(result))
    }).catch(() => {}).finally(() => { if (!controller.signal.aborted) setImageCapabilityLoading(false) })
    return () => controller.abort()
  }, [open])
  const [conversation, setConversation] = useState(() => initialThread.current?.conversation || [])
  const [history, setHistory] = useState(() => readAssistantHistory(user?.id))
  const [sessionId, setSessionId] = useState(() => initialThread.current?.id || newSessionId())
  const pending = useRef(null)
  useLayoutEffect(() => () => {
    pending.current?.abort()
    pending.current = null
  }, [])
  const cancelRequest = () => {
    pending.current?.abort()
    pending.current = null
    setLoading(false);setImageProgress('')
  }
  const startRequest = () => {
    const controller = new AbortController()
    pending.current = controller
    setLoading(true)
    return controller
  }
  const finishRequest = controller => {
    if (pending.current === controller) {
      pending.current = null
      setLoading(false)
    }
  }
  const fileRef = useRef(null)
  const objectURLs = useRef(new Set())
  const chatBodyRef = useRef(null)
  const headingRef = useRef(null)
  const composerRef = useRef(null)
  const launcherRef = useRef(null)
  const popupWasOpen = useRef(false)
  const followLatest = useRef(true)
  const [newMessages, setNewMessages] = useState(false)
  const [viewport, setViewport] = useState(() => ({height: window.visualViewport?.height || window.innerHeight, gap: 0}))
  useEffect(() => {
    const visible = window.visualViewport
    const update = () => setViewport({height: visible?.height || window.innerHeight,
      gap: Math.max(0, window.innerHeight - (visible?.height || window.innerHeight) - (visible?.offsetTop || 0))})
    update()
    visible?.addEventListener('resize', update)
    visible?.addEventListener('scroll', update)
    window.addEventListener('resize', update)
    return () => { visible?.removeEventListener('resize', update); visible?.removeEventListener('scroll', update); window.removeEventListener('resize', update) }
  }, [])
  useLayoutEffect(() => {
    if (!compact || hidden) return
    if (open) {
      popupWasOpen.current = true
      composerRef.current?.focus({ preventScroll: true })
    } else if (popupWasOpen.current) {
      launcherRef.current?.focus({ preventScroll: true })
      popupWasOpen.current = false
    }
  }, [compact, open, hidden])
  useEffect(() => {
    if (!compact || !open || hidden) return
    const escape = event => {
      if (event.key !== 'Escape') return
      event.preventDefault(); setOpen(false)
    }
    document.addEventListener('keydown', escape)
    return () => document.removeEventListener('keydown', escape)
  }, [compact, open, hidden])
  useLayoutEffect(() => {
    const input = composerRef.current
    if (!input) return
    input.style.height = 'auto'
    input.style.height = Math.min(input.scrollHeight, 144) + 'px'
  }, [text, open])
  const [messages, setMessages] = useState(() => initialThread.current?.messages || [{ role: 'ai', text: WELCOME }])

  useEffect(() => () => { for (const url of objectURLs.current) URL.revokeObjectURL(url) }, [])
  const removePreview = () => {
    if (preview) {
      URL.revokeObjectURL(preview.url)
      objectURLs.current.delete(preview.url)
    }
    setPreview(null)
    setAttachmentError('')
  }
  useEffect(() => {
    if (open) {
      const body = chatBodyRef.current
      if (body && messages.length === 1 && messages[0].role === 'ai') body.scrollTop = 0
      else if (body && followLatest.current) body.scrollTop = body.scrollHeight
      else if (body) setNewMessages(true)
    }
  }, [messages, loading, open, standalone])
  useEffect(() => {
    if (standalone && full) headingRef.current?.focus({preventScroll:true})
  }, [standalone, full])

  const saveSession = (nextMessages, nextConversation) => {
    const firstUser = nextMessages.find(m => m.role === 'user' && m.text)
    if (!firstUser) return
    if (!user?.id) return
    const item = { id: sessionId, accountId: user.id,
      title: firstUser.text.slice(0, 58) + (firstUser.text.length > 58 ? '…' : ''), updatedAt: new Date().toISOString(),
      messages: cleanMessages(nextMessages).slice(-40), conversation: nextConversation.slice(-40) }
    setHistory(persistAssistantThread(user.id, item))
  }

  const reset = (save = true) => {
    cancelRequest()
    if (save && !loading) saveSession(messages, conversation)
    clearActiveAssistantThread(user?.id)
    setSessionId(newSessionId())
    setMessages([{ role: 'ai', text: 'Cuộc trò chuyện mới đã sẵn sàng 🌸 Bạn muốn tìm hoa cho dịp nào?' }])
    for (const url of objectURLs.current) URL.revokeObjectURL(url)
    objectURLs.current.clear(); followLatest.current = true; setNewMessages(false)
    setConversation([]); removePreview(); setText(''); setRequestError(null)
  }
  const loadChat = item => { if (item.accountId !== user?.id) return; cancelRequest(); for (const url of objectURLs.current) URL.revokeObjectURL(url); objectURLs.current.clear(); followLatest.current = true; setNewMessages(false); persistAssistantThread(user.id,item); setSessionId(item.id); setMessages(item.messages || [{ role: 'ai', text: WELCOME }]); setConversation(item.conversation || []); removePreview(); setText(''); setRequestError(null) }
  const removeHistory = (id, title) => { if (!window.confirm(`Xóa hội thoại “${title}” khỏi lịch sử trên thiết bị?`)) return; if (id === sessionId) reset(false); setHistory(deleteAssistantThread(user?.id,id)) }

  useLayoutEffect(() => {
    if (owner.current === user?.id) return
    owner.current = user?.id; cancelRequest()
    for (const url of objectURLs.current) URL.revokeObjectURL(url)
    objectURLs.current.clear();setPreview(null);setText('');setRequestError(null);setAttachmentError('');setLoginPrompt(false);setModelConsent(false)
    followLatest.current = true;setNewMessages(false)
    const current=activeAssistantThread(user?.id)
    setHistory(readAssistantHistory(user?.id));setSessionId(current?.id||newSessionId())
    setMessages(current?.messages||[{role:'ai',text:WELCOME}]);setConversation(current?.conversation||[])
  }, [user?.id])
  useEffect(() => {
    if (!user?.id) return
    try {
      const raw=sessionStorage.getItem('flowerai_assistant_resume');if(!raw)return
      const resume=JSON.parse(raw)
      if(resume.path!==location.pathname+location.search||Date.now()-resume.at>600000)return
      sessionStorage.removeItem('flowerai_assistant_resume');setOpen(true);setText(String(resume.text||'').slice(0,4000))
    }catch{/* A private browser may disable temporary storage. */}
  }, [user?.id,location.pathname,location.search])
  useEffect(() => {
    if (!full || !location.state?.visualSearch || user?.role !== 'CUSTOMER') return
    const reference = takeVisualSearchHandoff(user.id)
    if (!reference) return
    const { products, keyword } = reference
    const summary = 'Các mẫu đã chọn từ tìm kiếm ảnh' + (keyword ? ' · ' + keyword : '')
    setSessionId(newSessionId())
    setMessages([{ role: 'ai', text: summary, products }])
    setConversation([{ role: 'assistant', content: summary, product_ids: products.map(product => product.id) }])
    setText(products.length > 1 ? 'So sánh các mẫu này' : 'Tư vấn thêm về mẫu này')
  }, [full, location.key, location.state, user?.id, user?.role])
  const requireLogin = value => {
    if(user?.role==='CUSTOMER'||!COMMERCIAL_LIVE)return true
    setLoginPrompt(true);if(typeof value==='string')setText(value);return false
  }
  const login = () => {
    const path=location.pathname+location.search
    try{sessionStorage.setItem('flowerai_assistant_resume',JSON.stringify({path,text,at:Date.now()}))}catch{/* Optional storage. */}
    navigate('/login',{state:{from:path}})
  }
  const expand = () => { if(loading)return;saveSession(messages,conversation);navigate('/ai') }

  const send = async (value = text) => {
    const message = String(value || '').trim()
    if (!message || pending.current || !requireLogin(message)) return
    followLatest.current = true; setNewMessages(false)
    const previous = messages
    const before = [...previous, { role: 'user', text: message }]
    setRequestError(null)
    setMessages(before); setText('')
    const controller = startRequest()
    const nextConversation = [...conversation, { role: 'user', content: message }]
    try {
      const result = await sendAIMessage({ message, conversation: conversation.slice(-40), maxProducts: full ? 6 : 3, signal: controller.signal })
      if (pending.current !== controller) return
      const finalConversation = [...nextConversation, { role: 'assistant', content: result.text, product_ids: (result.products || []).map(p => p.id) }]
      const finalMessages = [...before, { role: 'ai', text: result.text, products: result.products, intent: result.intent, suggestions: result.suggestions, comparison: result.comparison, shops: result.shops, retrievalMode: result.retrievalMode, semanticEnabled: result.semanticEnabled }]
      setConversation(finalConversation); setMessages(finalMessages); saveSession(finalMessages, finalConversation)
    } catch {
      if (pending.current !== controller) return
      setMessages(previous)
      setRequestError({ text: message })
    }
    finally { finishRequest(controller) }
  }

  const onFile = e => {
    const file = e.target.files?.[0]; if (!file) return
    e.target.value = ''
    if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type) || file.size > 8 * 1024 * 1024 || !file.size) {
      setAttachmentError('Chọn ảnh JPG, PNG hoặc WebP tối đa 8 MB.')
      return
    }
    cancelRequest()
    removePreview()
    const url = URL.createObjectURL(file)
    objectURLs.current.add(url)
    setPreview({ file, url })
    setRequestError(null)
  }
  const sendImage = async () => {
    if (!preview?.file || pending.current || !requireLogin(text)) return
    if (COMMERCIAL_LIVE && (!localModel || !modelConsent)) {
      setAttachmentError(localModel ? 'Đồng ý tải mô hình về thiết bị để tiếp tục. Ảnh không được gửi đến provider AI.' : 'Tìm ảnh chưa sẵn sàng. Bạn có thể tìm bằng mô tả.')
      return
    }
    followLatest.current = true; setNewMessages(false)
    const caption = text.trim() || 'Tìm hoa tương tự ảnh này'
    const priorMessages = clearPreviousImageCards(messages)
      .filter(message => message.role !== 'user' || message.image !== preview.url)
    const before = [...priorMessages, { role: 'user', image: preview.url, text: caption }]
    setMessages(before)
    setAttachmentError('')
    setRequestError(null)
    const controller = startRequest()
    try {
      const result = await sendAIImage(preview.file, [...conversation, { role: 'user', content: caption }].slice(-40), controller.signal,
        { localModel, onStatus: setImageProgress })
      if (pending.current !== controller) return
      const finalConversation = [...conversation, { role: 'user', content: caption }, { role: 'assistant', content: result.text, product_ids: (result.products || []).map(p => p.id) }]
      const finalMessages = [...before, { role: 'ai', text: result.text, products: result.products, intent: result.intent, suggestions: result.suggestions, comparison: result.comparison, shops: result.shops, retrievalMode: result.retrievalMode, imageStatus: result.imageStatus }]
      setConversation(finalConversation); setMessages(finalMessages); saveSession(finalMessages, finalConversation); setPreview(null); setText('')
    } catch (error) {
      if (pending.current !== controller) return
      setAttachmentError(imageSearchError(error))
      setRequestError({ image: true })
    }
    finally { if (pending.current === controller) setImageProgress(''); finishRequest(controller) }
  }

  const showIntro = messages.length === 1 && messages[0].role === 'ai' && (messages[0].text === WELCOME || messages[0].text?.startsWith('Cuộc trò chuyện mới'))
  const renderChatBody = () => (
    <div className="chatBody" ref={chatBodyRef} role="region" tabIndex={0} aria-label="Tin nhắn hội thoại" onScroll={event => {
      const body = event.currentTarget
      followLatest.current = body.scrollHeight - body.scrollTop - body.clientHeight < 64
      if (followLatest.current) setNewMessages(false)
    }}>
      {showIntro && <section className="assistantWelcome" aria-label="Bắt đầu cùng AI FLOWER">
        <div className="assistantWelcomeMark"><Flower2 size={38} strokeWidth={1.25}/><span><Sparkles size={13}/></span></div>
        <span className="assistantEyebrow">MỘT CHÚT CẢM HỨNG, MỘT BÓ HOA ĐÚNG Ý</span>
        <h2>Hoa đẹp cho<br/><span className="assistantWelcomeAccent">điều bạn muốn nói.</span></h2>
        <p>Kể mình nghe về người nhận, dịp tặng hay ngân sách.<br className="assistantDesktopBreak"/> Cùng tìm một mẫu hoa phù hợp nhé.</p>
        <div className="assistantPromptGrid" aria-label="Câu hỏi gợi ý">
          {QUICK_QUESTIONS.map((question, index) => <button type="button" key={question} aria-label={question} disabled={loading} onClick={() => send(question)}>
            <span className={`assistantPromptIcon tone${index}`}>{index === 0 ? <Heart size={18}/> : index === 1 ? <Gift size={18}/> : <Sparkles size={18}/>}</span>
            <span className="assistantPromptCopy"><b>{['Hoa tặng mẹ','Mừng sinh nhật','Lời chúc gửi trao'][index]}</b><small>{['Dưới 500.000 ₫','Nhẹ nhàng, tông hồng','Viết điều bạn muốn nói'][index]}</small></span><ArrowUpRight size={15}/>
          </button>)}
          <button type="button" className="assistantImagePrompt" disabled={loading} onClick={() => fileRef.current?.click()}><span className="assistantPromptIcon tone3"><Image size={18}/></span><span className="assistantPromptCopy"><b>Tìm bằng hình ảnh</b><small>Chọn ảnh mẫu bạn thích</small></span><ArrowUpRight size={15}/></button>
        </div>
        <div className="assistantWelcomeNote"><ShieldCheck size={13}/><span>Gợi ý từ các sản phẩm đang có trên AI FLOWER</span></div>
      </section>}
      {messages.map((m, i) => showIntro ? null : (
        <div key={i} className={`msg ${m.role} ${m.products?.length > 0 ? 'hasProducts' : ''}`}>
          <div>
            {m.image && <img className="chatImage" src={m.image} alt="Ảnh hoa mẫu"/>}
            {m.text && <div className="msgText" role={m.imageStatus ? 'status' : undefined}>{m.text}</div>}
            {m.retrievalMode && <small className="retrievalMode">
              {m.retrievalMode === 'image_domain_rejection' ? 'Kết quả kiểm tra ảnh' :
              m.retrievalMode === 'local_image_similarity' ? 'Ảnh tương đồng trên thiết bị · chưa xác nhận loại hoa' :
                m.retrievalMode === 'openrouter_vision_attributes' ? 'Nhận diện thuộc tính ảnh từ provider đã kiểm tra' :
                m.retrievalMode === 'vision_unavailable' ? 'Nhận diện ảnh chưa sẵn sàng' :
                m.retrievalMode === 'gemini_vision_attributes' ? 'Gemini nhận diện thuộc tính ảnh mẫu' :
                m.retrievalMode === 'openrouter_catalog_advice' ? 'AI miễn phí tư vấn từ catalog đã kiểm tra' :
                m.retrievalMode === 'openrouter_card' ? 'Lời chúc từ model AI miễn phí' :
                m.retrievalMode === 'gemini_catalog_advice' ? 'Gemini tư vấn từ catalog đã kiểm tra' :
                m.retrievalMode === 'gemini_card' ? 'Lời chúc do Gemini soạn' :
                ['image_palette', 'color_fallback'].includes(m.retrievalMode) ? 'Gợi ý theo tông màu ảnh' :
                m.semanticEnabled ? 'Tìm kiếm ngữ nghĩa' : 'Tìm kiếm theo từ khóa và bộ lọc'}
            </small>}
            {m.comparison?.product_ids?.length > 0 && <div className="compareTitle"><GitCompare size={14}/> So sánh theo: {m.comparison.criteria?.join(' · ')}</div>}
            {full && m.comparison?.product_ids?.length > 0 && m.products?.length > 0 && <div className="compareTableWrap" role="region" tabIndex={0} aria-label="So sánh sản phẩm"><table className="compareTable"><thead><tr><th>Sản phẩm</th><th>Giá</th><th>Đánh giá</th><th>Lượt đánh giá</th><th>Giao hàng</th></tr></thead><tbody>{m.products.slice(0, 4).map(p => <tr key={`compare-${p.id}`}><td>{p.name}</td><td>{p.displayPrice ? formatMoney(p.displayPrice) : (p.minPrice === p.maxPrice ? formatMoney(p.minPrice) : `Từ ${formatMoney(p.minPrice)}`)}</td><td>{p.reviews > 0 && p.rating != null ? `⭐ ${p.rating}` : 'Chưa có đánh giá'}</td><td>{p.reviews}</td><td>{p.deliveryLabel}</td></tr>)}</tbody></table></div>}
            {m.shops?.length > 0 && <div className="chatShops">{m.shops.map(s => <div className="chatShop" key={s.id}><div className="chatShopIcon">🌸</div><div><b>{s.name}</b><small>Thông tin liên hệ được bảo mật</small>{s.review_count > 0 && s.rating != null && <small>⭐ {s.rating}</small>}</div><Link to={`/search?q=${encodeURIComponent(s.name)}`}>Xem shop</Link></div>)}</div>}
            {m.products?.length > 0 && <div className="chatProducts">{m.products.map(p => <AIProductCard key={p.id} p={p} compact={compact} onCompare={product => { setText(`So sánh ${product.name} với các gợi ý còn lại`); composerRef.current?.focus() }} onAdd={(product, variant, options, quantity) => addToCart(product, variant, options, quantity)}/>)}</div>}
            {i === messages.length - 1 && m.intent === 'NO_MATCH' && m.suggestions?.includes('Bỏ giới hạn giá') &&
              <button type="button" className="secondary smallBtn" disabled={loading} onClick={() => send('Bỏ giới hạn giá')}>
                Bỏ giới hạn giá
              </button>}
          </div>
        </div>
      ))}
      {loading && <div className="msg ai"><div className="typing">Mình đang phân tích yêu cầu, kiểm tra giá và lịch giao <i></i><i></i><i></i></div></div>}
    </div>
  )

  const renderComposer = () => <>
      <div className="assistantFeedbackRegion">
        {loginPrompt&&<div className="assistantFeedback assistantLogin" role="status"><span>Đăng nhập để trò chuyện và tìm ảnh. Hội thoại chỉ lưu cho tài khoản của bạn.</span><button type="button" onClick={login}>Đăng nhập và quay lại</button></div>}
        {attachmentError && <p className="assistantFeedback" role="alert">{attachmentError}</p>}
        {requestError && <div className="assistantFeedback" role="status">
          {requestError.image ? 'Chưa phân tích được ảnh.' : 'Chưa nhận được phản hồi.'}
          <button type="button" className="secondary smallBtn" disabled={loading} onClick={() => requestError.image ? sendImage() : send(requestError.text)}>Thử lại</button>
        </div>}
      </div>
        {preview && <div className="imagePreview assistantAttachment">
          <img src={preview.url} alt="Ảnh chuẩn bị gửi"/>
          <div className="attachmentInfo"><b>Ảnh hoa mẫu</b><button type="button" className="assistantChangeImage" onClick={() => fileRef.current?.click()} disabled={loading}>Đổi ảnh</button></div>
          <button type="button" className="attachmentRemove" aria-label="Bỏ ảnh mẫu" onClick={() => { removePreview(); setRequestError(null) }} disabled={loading}><X size={18}/></button>
          {COMMERCIAL_LIVE && <div className="localImageConsent">
            {imageCapabilityLoading ? <p role="status">Đang kiểm tra tính năng tìm ảnh…</p> : localModel
              ? <label><input type="checkbox" checked={modelConsent} onChange={event => setModelConsent(event.target.checked)} disabled={loading}/>
                <span>Đồng ý tải mô hình 63 MB và bộ xử lý 15 MB.<small>Ảnh ở trên thiết bị; chỉ gửi đặc trưng và mã băm ảnh đến AI FLOWER.</small></span></label>
              : <p role="status">Tìm ảnh hiện chưa sẵn sàng. Bạn có thể mô tả loại hoa, màu và ngân sách.</p>}
            {localModel && <details><summary>Nguồn mô hình và quyền riêng tư</summary><small>Dùng lại cache hợp lệ; miễn phí API. Mô hình tải từ Hugging Face. <a href="/licenses/local-image-NOTICE.txt" target="_blank" rel="noopener noreferrer">Nguồn mô hình và giấy phép</a></small></details>}
          </div>}

          {imageProgress && <div className="assistantModelProgress" role="status" aria-live="polite"><span>{typeof imageProgress==='string'?imageProgress:imageProgress.text}</span>{typeof imageProgress==='object'&&imageProgress.total>0&&<><progress max={imageProgress.total} value={imageProgress.loaded}/><small>{(imageProgress.loaded/1000000).toFixed(1)} / {(imageProgress.total/1000000).toFixed(1)} MB · {Math.floor(imageProgress.loaded/imageProgress.total*100)}%</small></>}</div>}
        </div>}
        {newMessages && <button type="button" className="assistantNewMessages" onClick={() => { followLatest.current = true; setNewMessages(false); const body = chatBodyRef.current; if (body) body.scrollTop = body.scrollHeight }}>Xem tin nhắn mới</button>}
        <div className="assistantComposer" role="group" aria-label="Gửi yêu cầu trợ lý"><div className="chatInput">
          <button type="button" className="assistantPickImage" aria-label="Chọn ảnh hoa mẫu" title="Tìm hoa bằng hình ảnh"
            onClick={() => fileRef.current?.click()} disabled={loading}><Image size={19} aria-hidden="true"/></button>
          <input ref={fileRef} type="file" accept="image/jpeg,image/png,image/webp" hidden disabled={loading} onChange={onFile}/>
          <textarea ref={composerRef} rows="1" maxLength={4000} value={text} onChange={e => setText(e.target.value)}
            onKeyDown={e => {
              if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {e.preventDefault();preview ? sendImage() : send()}
            }} placeholder="Mô tả bó hoa bạn đang tìm..." aria-label="Mô tả hoa muốn tìm" disabled={loading}/>
          {loading&&<button type="button" className="assistantCancel" aria-label={preview ? "Dừng xử lý ảnh" : "Dừng phản hồi"} onClick={cancelRequest}><Square size={16}/></button>}
          <button type="button" className={`send ${preview ? 'imageSend' : ''}`} aria-label={preview ? (COMMERCIAL_LIVE ? 'Tìm ảnh tương đồng' : 'Phân tích ảnh') : 'Gửi câu hỏi'}
            onClick={() => preview ? sendImage() : send()} disabled={loading || (!text.trim() && !preview) || (Boolean(preview) && COMMERCIAL_LIVE && (!modelConsent || !localModel))}>{preview ? <><Sparkles size={17}/><span>Tìm ảnh</span></> : <ArrowUp size={19}/>}</button>
        </div>
        </div>
        <div className="hint assistantFooter"><ShoppingBag size={12}/> Kiểm tra thông tin sản phẩm và ngày giao trước khi đặt.</div>
  </>

  if (hidden) return null
  const assistant = <>
    {compact && !open && <button ref={launcherRef} type="button" className="aiFab" aria-label="Mở trợ lý AI" onClick={() => setOpen(true)}><Sparkles size={19}/> AI</button>}
    {(full || open) && <div className={`chatOverlay assistant-ui ${full ? 'fullChat' : ''} ${historyOpen ? 'hasHistory' : 'historyCollapsed'}`}
      style={{'--assistant-visible-height': `${viewport.height}px`, '--assistant-keyboard-gap': `${viewport.gap}px`}}
      role={compact?'dialog':undefined} aria-label={compact?'Trợ lý AI nhanh':undefined}>
      <div className="chatPanel">
        <div className="chatHead">
          <div className="aiAvatar"><Flower2 size={23} strokeWidth={1.5}/></div>
          {standalone && full
            ? <div className="chatHeadTitle"><b>AI FLOWER <span className="assistantBrandSuffix">Assistant</span></b><span className="assistantAvailability"><i/> Cùng bạn chọn hoa</span></div>
            : <button className="chatHeadTitle" onClick={() => compact && expand()}><b>AI FLOWER <span className="assistantBrandSuffix">Assistant</span></b><span className="assistantAvailability"><i/> Cùng bạn chọn hoa</span></button>}
          {full&&<button type="button" className="iconButton" aria-label="Ẩn hoặc hiện lịch sử hội thoại" aria-expanded={historyOpen} aria-controls={historyId} onClick={()=>setHistoryOpen(value=>!value)}>{historyOpen?<PanelLeftClose size={18}/>:<PanelLeftOpen size={18}/>}</button>}
          <button className="iconButton" title="Cuộc trò chuyện mới" onClick={() => reset(true)}><RotateCcw size={16}/></button>
          {compact && <button className="continueChat" aria-label="Mở trang AI đầy đủ" disabled={loading} onClick={expand}><Maximize2 size={16}/><span>Mở rộng</span></button>}
          {compact && <button className="close" aria-label="Đóng trợ lý AI" onClick={() => setOpen(false)}><X size={18}/></button>}
        </div>
        {full ? <div className="fullChatLayout">
          <aside id={historyId} className="recentChats" hidden={!historyOpen}>
            <div className="recentHeader"><div><b>Cuộc trò chuyện</b><small>Gần đây</small></div><button onClick={() => reset(true)}><MessageSquare size={15}/> Mới</button></div>
            {history.length === 0 ? <div className="recentEmpty"><Clock3 size={18}/><span>Các cuộc trò chuyện gần đây sẽ được lưu ở đây.</span></div> : history.map(item => <div key={item.id} className={`recentItem ${item.id === sessionId ? 'active' : ''}`}><button className="recentOpen" onClick={() => loadChat(item)}><MessageSquare size={14}/><span><b>{item.title}</b><small>{new Date(item.updatedAt).toLocaleString('vi-VN',{day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'})}</small></span></button><button className="recentDelete" aria-label={`Xóa hội thoại ${item.title}`} title="Xóa" onClick={() => removeHistory(item.id, item.title)}><Trash2 size={13}/></button></div>)}
          </aside>
          <section className="chatMain" aria-label="Nội dung trò chuyện">{renderChatBody()}{renderComposer()}</section>
        </div> : <section className="chatMain" aria-label="Nội dung trò chuyện">{renderChatBody()}{renderComposer()}</section>}

      </div>
    </div>}
  </>
  return standalone && full ? <main className="aiPage">
    <div className="assistantPageIntro"><div><span className="assistantPageEyebrow">AI FLOWER / KHÔNG GIAN CẢM HỨNG</span><h1 ref={headingRef} tabIndex={-1}>Trợ lý chọn hoa</h1></div><p><Flower2 size={16}/> Một lời nhắn, ngàn cách trao yêu thương.</p></div>
    {assistant}
  </main> : assistant
}
