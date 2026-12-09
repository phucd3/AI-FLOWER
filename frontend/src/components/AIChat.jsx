import { useEffect, useLayoutEffect, useRef, useState, useId } from 'react'
import { Link, useNavigate, useLocation } from 'react-router-dom'
import { Image, Send, Sparkles, X, RotateCcw, ShoppingBag, GitCompare, Clock3, MessageSquare, Trash2, PanelLeftClose, PanelLeftOpen, Maximize2, Square } from 'lucide-react'
import { sendAIMessage, sendAIImage, formatMoney, localImageCapability, imageSearchError } from '../services/aiService'
import { api, COMMERCIAL_LIVE } from '../services/api'
import { useStore } from '../context/StoreContext'
import AIProductCard from './AIProductCard'
import { activeAssistantThread, readAssistantHistory, persistAssistantThread, deleteAssistantThread, clearActiveAssistantThread } from '../utils/assistantHistory'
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
  const messagesEndRef = useRef(null)
  const chatBodyRef = useRef(null)
  const headingRef = useRef(null)
  const panelRef=useRef(null)
  const [panelHeight,setPanelHeight]=useState(null)
  useLayoutEffect(()=>{
    if(!full)return
    const resize=()=>{const top=panelRef.current?.getBoundingClientRect().top??180;setPanelHeight(Math.max(360,window.innerHeight-Math.max(0,top)-16))}
    const frame=requestAnimationFrame(resize);window.addEventListener('resize',resize)
    return()=>{cancelAnimationFrame(frame);window.removeEventListener('resize',resize)}
  },[full])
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
      if (body) body.scrollTop = body.scrollHeight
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
    setConversation([]); removePreview(); setText(''); setRequestError(null)
  }
  const loadChat = item => { if (item.accountId !== user?.id) return; cancelRequest(); persistAssistantThread(user.id,item); setSessionId(item.id); setMessages(item.messages || [{ role: 'ai', text: WELCOME }]); setConversation(item.conversation || []); removePreview(); setText(''); setRequestError(null) }
  const removeHistory = id => { if (id === sessionId) reset(false); setHistory(deleteAssistantThread(user?.id,id)) }

  useLayoutEffect(() => {
    if (owner.current === user?.id) return
    owner.current = user?.id; cancelRequest()
    for (const url of objectURLs.current) URL.revokeObjectURL(url)
    objectURLs.current.clear();setPreview(null);setText('');setRequestError(null);setAttachmentError('');setLoginPrompt(false)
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
    const before = [...messages, { role: 'user', image: preview.url, text: 'Tìm hoa tương tự ảnh này' }]
    setRequestError(null)
    const controller = startRequest()
    try {
      const result = await sendAIImage(preview.file, conversation.slice(-40), controller.signal,
        { localModel, onStatus: setImageProgress })
      if (pending.current !== controller) return
      const finalConversation = [...conversation, { role: 'user', content: 'Tìm hoa tương tự ảnh này' }, { role: 'assistant', content: result.text, product_ids: (result.products || []).map(p => p.id) }]
      const finalMessages = [...before, { role: 'ai', text: result.text, products: result.products, intent: result.intent, suggestions: result.suggestions, comparison: result.comparison, shops: result.shops, retrievalMode: result.retrievalMode }]
      setConversation(finalConversation); setMessages(finalMessages); saveSession(finalMessages, finalConversation); setPreview(null)
    } catch (error) {
      if (pending.current !== controller) return
      setAttachmentError(imageSearchError(error))
      setRequestError({ image: true })
    }
    finally { setImageProgress(''); finishRequest(controller) }
  }

  const renderChatBody = () => (
    <div className="chatBody" ref={chatBodyRef}>
      {messages.map((m, i) => (
        <div key={i} className={`msg ${m.role} ${m.products?.length > 0 ? 'hasProducts' : ''}`}>
          <div>
            {m.image && <img className="chatImage" src={m.image} alt="Ảnh hoa mẫu"/>}
            {m.text && <div className="msgText">{m.text}</div>}
            {m.retrievalMode && <small className="retrievalMode">
              {m.retrievalMode === 'local_image_similarity' ? 'Ảnh tương đồng trên thiết bị · chưa xác nhận loại hoa' :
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
            {m.products?.length > 0 && <div className="chatProducts">{m.products.map(p => <AIProductCard key={p.id} p={p} compact={compact} onAdd={(product, variant, options, quantity) => addToCart(product, variant, options, quantity)}/>)}</div>}
            {i === messages.length - 1 && m.intent === 'NO_MATCH' && m.suggestions?.includes('Bỏ giới hạn giá') &&
              <button type="button" className="secondary smallBtn" disabled={loading} onClick={() => send('Bỏ giới hạn giá')}>
                Bỏ giới hạn giá
              </button>}
          </div>
        </div>
      ))}
      {loading && <div className="msg ai"><div className="typing">Mình đang phân tích yêu cầu, kiểm tra giá và lịch giao <i></i><i></i><i></i></div></div>}
      <div ref={messagesEndRef} style={{ height: 1 }} />
    </div>
  )

  if (hidden) return null
  const assistant = <>
    {compact && !open && <button type="button" className="aiFab" aria-label="Mở trợ lý AI" onClick={() => setOpen(true)}><Sparkles size={19}/> AI</button>}
    {(full || open) && <div className={`chatOverlay assistant-ui ${full ? 'fullChat' : ''} ${historyOpen ? 'hasHistory' : 'historyCollapsed'}`} role={compact?'dialog':undefined} aria-label={compact?'Trợ lý AI nhanh':undefined}>
      <div className="chatPanel" ref={panelRef} style={full&&panelHeight?{height:panelHeight,minHeight:360}:undefined}>
        <div className="chatHead">
          <div className="aiAvatar"><Sparkles size={19}/></div>
          {standalone && full
            ? <div className="chatHeadTitle"><b>AI FLOWER Assistant</b><span>Tìm kiếm · So sánh · Tư vấn · Đặt hoa</span></div>
            : <button className="chatHeadTitle" onClick={() => compact && expand()}><b>AI FLOWER Assistant</b><span>{compact ? 'Nhấn để mở trợ lý đầy đủ' : 'Tìm kiếm · So sánh · Tư vấn · Đặt hoa'}</span></button>}
          {full&&<button type="button" className="iconButton" aria-label="Ẩn hoặc hiện lịch sử hội thoại" aria-expanded={historyOpen} aria-controls={historyId} onClick={()=>setHistoryOpen(value=>!value)}>{historyOpen?<PanelLeftClose size={18}/>:<PanelLeftOpen size={18}/>}</button>}
          <button className="iconButton" title="Cuộc trò chuyện mới" onClick={() => reset(true)}><RotateCcw size={16}/></button>
          {compact && <button className="continueChat" aria-label="Mở trang AI đầy đủ" disabled={loading} onClick={expand}><Maximize2 size={14}/> Trò chuyện thêm</button>}
          {compact && <button className="close" aria-label="Đóng trợ lý AI" onClick={() => setOpen(false)}><X size={18}/></button>}
        </div>
        {full ? <div className="fullChatLayout">
          <aside id={historyId} className="recentChats" hidden={!historyOpen}>
            <div className="recentHeader"><div><b>Cuộc trò chuyện</b><small>Gần đây</small></div><button onClick={() => reset(true)}><MessageSquare size={15}/> Mới</button></div>
            {history.length === 0 ? <div className="recentEmpty"><Clock3 size={18}/><span>Các cuộc trò chuyện gần đây sẽ được lưu ở đây.</span></div> : history.map(item => <div key={item.id} className={`recentItem ${item.id === sessionId ? 'active' : ''}`}><button className="recentOpen" onClick={() => loadChat(item)}><MessageSquare size={14}/><span><b>{item.title}</b><small>{new Date(item.updatedAt).toLocaleString('vi-VN',{day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'})}</small></span></button><button className="recentDelete" title="Xóa" onClick={() => removeHistory(item.id)}><Trash2 size={13}/></button></div>)}
          </aside>
          <section className="chatMain" aria-label="Nội dung trò chuyện">{renderChatBody()}</section>
        </div> : renderChatBody()}
        {loginPrompt&&<div className="assistantFeedback assistantLogin" role="status"><span>Đăng nhập để trò chuyện và tìm ảnh. Hội thoại chỉ lưu cho tài khoản của bạn.</span><button type="button" onClick={login}>Đăng nhập và quay lại</button></div>}
        {attachmentError && <p className="assistantFeedback" role="alert">{attachmentError}</p>}
        {requestError && <div className="assistantFeedback" role="status">
          {requestError.image ? 'Chưa phân tích được ảnh.' : 'Chưa nhận được phản hồi.'}
          <button type="button" className="secondary smallBtn" disabled={loading} onClick={() => requestError.image ? sendImage() : send(requestError.text)}>Thử lại</button>
        </div>}
        {preview && <div className="imagePreview">
          <img src={preview.url} alt="Ảnh chuẩn bị gửi"/>
          <div className="attachmentInfo"><b>Ảnh hoa mẫu</b><button type="button" className="assistantChangeImage" onClick={() => fileRef.current?.click()} disabled={loading}>Đổi ảnh</button></div>
          <button type="button" className="attachmentRemove" aria-label="Bỏ ảnh mẫu" onClick={() => { removePreview(); setRequestError(null) }} disabled={loading}><X size={18}/></button>
          {COMMERCIAL_LIVE && <div className="localImageConsent">
            {imageCapabilityLoading ? <p role="status">Đang kiểm tra tính năng tìm ảnh…</p> : localModel
              ? <label><input type="checkbox" checked={modelConsent} onChange={event => setModelConsent(event.target.checked)} disabled={loading}/>
                Đồng ý tải model 63 MB và bộ xử lý 15 MB; dùng lại cache hợp lệ. Ảnh ở trên thiết bị, chỉ gửi vector đến AI FLOWER. Miễn phí API.</label>
              : <p role="status">Tìm ảnh hiện chưa sẵn sàng. Bạn có thể mô tả loại hoa, màu và ngân sách.</p>}
            {localModel && <small>Mô hình tải từ Hugging Face. <a href="/licenses/local-image-NOTICE.txt" target="_blank" rel="noopener noreferrer">Nguồn mô hình và giấy phép</a></small>}
          </div>}
          <div className="imageActions"><button type="button" className="imageSend" onClick={sendImage} disabled={loading || (COMMERCIAL_LIVE && (!modelConsent || !localModel))}><Sparkles size={16}/>{loading ? 'Đang phân tích…' : COMMERCIAL_LIVE ? 'Tìm ảnh tương đồng' : 'Phân tích ảnh'}</button>
          {loading && <button type="button" className="secondary smallBtn imageStop" onClick={cancelRequest}><Square size={14}/> Dừng xử lý ảnh</button>}</div>
          {imageProgress && <div className="assistantModelProgress" role="status" aria-live="polite"><span>{typeof imageProgress==='string'?imageProgress:imageProgress.text}</span>{typeof imageProgress==='object'&&imageProgress.total>0&&<><progress max={imageProgress.total} value={imageProgress.loaded}/><small>{(imageProgress.loaded/1000000).toFixed(1)} / {(imageProgress.total/1000000).toFixed(1)} MB · {Math.floor(imageProgress.loaded/imageProgress.total*100)}%</small></>}</div>}
        </div>}
        {!preview && messages.length === 1 && <div className="assistantQuickQuestions" aria-label="Câu hỏi gợi ý">
          {QUICK_QUESTIONS.map(question => <button type="button" key={question} disabled={loading} onClick={() => send(question)}>{question}</button>)}
        </div>}
        <div className="chatInput">
          <button type="button" className="assistantPickImage" aria-label="Chọn ảnh hoa mẫu" title="Tìm hoa bằng hình ảnh"
            onClick={() => fileRef.current?.click()} disabled={loading}><Image size={19} aria-hidden="true"/></button>
          <input ref={fileRef} type="file" accept="image/jpeg,image/png,image/webp" hidden disabled={loading} onChange={onFile}/>
          <textarea rows="2" maxLength={4000} value={text} onChange={e => setText(e.target.value)}
            onKeyDown={e => {
              if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {e.preventDefault();preview ? sendImage() : send()}
            }} placeholder="Mô tả bó hoa bạn đang tìm..." aria-label="Mô tả hoa muốn tìm" disabled={loading}/>
          {loading&&<button type="button" className="assistantCancel" aria-label="Dừng phản hồi" onClick={cancelRequest}><Square size={16}/></button>}
          <button className="send" aria-label={preview ? 'Gửi ảnh hoa' : 'Gửi câu hỏi'}
            onClick={() => preview ? sendImage() : send()} disabled={loading || (!text.trim() && !preview)}><Send size={18}/></button>
        </div>
        <div className="hint"><ShoppingBag size={12}/> {compact ? 'Giá · đánh giá · ngày giao. Nhấn tiêu đề để mở AI Assistant đầy đủ.' : 'AI lấy dữ liệu trực tiếp từ marketplace. Bạn có thể hỏi tiếp, so sánh, xem chi tiết và thêm vào giỏ.'}</div>
      </div>
    </div>}
  </>
  return standalone && full ? <main className="aiPage">
    <div><h1 ref={headingRef} tabIndex={-1}>Trợ lý chọn hoa</h1><p>Mô tả dịp tặng, ngân sách hoặc chọn ảnh mẫu để tìm hoa trong catalog.</p></div>
    {assistant}
  </main> : assistant
}
