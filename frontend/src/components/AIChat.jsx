import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { Image, Send, Sparkles, X, RotateCcw, ShoppingBag, GitCompare, Clock3, MessageSquare, Trash2 } from 'lucide-react'
import { sendAIMessage, sendAIImage, formatMoney } from '../services/aiService'
import { useStore } from '../context/StoreContext'
import AIProductCard from './AIProductCard'
import './ai-assistant-ui.css'

const HISTORY_KEY = 'flowerai_ai_history_v1'
const MAX_HISTORY = 8
const WELCOME = 'Xin chào 🌸 Mình là AI FLOWER Assistant. Hãy nói loại hoa, màu sắc, dịp tặng hoặc ngân sách. Mình sẽ tìm sản phẩm trực tiếp từ marketplace cho bạn.'
const loadHistory = () => { try { return JSON.parse(localStorage.getItem(HISTORY_KEY) || '[]') } catch { return [] } }
const cleanMessages = messages => messages.map(({ image, ...m }) => m)

export default function AIChat({ full = false }) {
  const compact = !full
  const navigate = useNavigate()
  const { user, addToCart } = useStore()
  const [open, setOpen] = useState(full)
  const [text, setText] = useState('')
  const [loading, setLoading] = useState(false)
  const [preview, setPreview] = useState(null)
  const [conversation, setConversation] = useState([])
  const [history, setHistory] = useState(loadHistory)
  const [sessionId, setSessionId] = useState(() => `chat_${Date.now()}`)
  const fileRef = useRef(null)
  const messagesEndRef = useRef(null)
  const [messages, setMessages] = useState([{ role: 'ai', text: WELCOME }])

  useEffect(() => { if (full) setOpen(true) }, [full])
  useEffect(() => {
    if (open) {
      messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' })
    }
  }, [messages, loading, open])

  const saveSession = (nextMessages, nextConversation) => {
    const firstUser = nextMessages.find(m => m.role === 'user' && m.text)
    if (!firstUser) return
    const item = { id: sessionId, title: firstUser.text.slice(0, 58) + (firstUser.text.length > 58 ? '…' : ''), updatedAt: new Date().toISOString(), messages: cleanMessages(nextMessages).slice(-40), conversation: nextConversation.slice(-40) }
    const next = [item, ...history.filter(h => h.id !== sessionId)].slice(0, MAX_HISTORY)
    setHistory(next)
    localStorage.setItem(HISTORY_KEY, JSON.stringify(next))
  }

  const reset = (save = true) => {
    if (save) saveSession(messages, conversation)
    setSessionId(`chat_${Date.now()}`)
    setMessages([{ role: 'ai', text: 'Cuộc trò chuyện mới đã sẵn sàng 🌸 Bạn muốn tìm hoa cho dịp nào?' }])
    setConversation([]); setPreview(null); setText('')
  }
  const loadChat = item => { setSessionId(item.id); setMessages(item.messages || [{ role: 'ai', text: WELCOME }]); setConversation(item.conversation || []); setPreview(null); setText('') }
  const removeHistory = id => { const next = history.filter(h => h.id !== id); setHistory(next); localStorage.setItem(HISTORY_KEY, JSON.stringify(next)) }

  const send = async (value = text) => {
    const message = String(value || '').trim()
    if (!message || loading) return
    const before = [...messages, { role: 'user', text: message }]
    setMessages(before); setText(''); setLoading(true)
    const nextConversation = [...conversation, { role: 'user', content: message }]
    try {
      const result = await sendAIMessage({ message, conversation: conversation.slice(-40), maxProducts: full ? 6 : 3 })
      const finalConversation = [...nextConversation, { role: 'assistant', content: result.text, product_ids: (result.products || []).map(p => p.id) }]
      const finalMessages = [...before, { role: 'ai', text: result.text, products: result.products, intent: result.intent, suggestions: result.suggestions, comparison: result.comparison, shops: result.shops, retrievalMode: result.retrievalMode, semanticEnabled: result.semanticEnabled }]
      setConversation(finalConversation); setMessages(finalMessages); saveSession(finalMessages, finalConversation)
    } catch {
      setMessages(m => [...m, { role: 'ai', text: 'Mình chưa tìm được hoa lúc này. Bạn có thể thử lại hoặc mở danh mục sản phẩm.' }])
    }
    finally { setLoading(false) }
  }

  const onFile = e => {
    const file = e.target.files?.[0]; if (!file) return
    if (!file.type.startsWith('image/')) { alert('Vui lòng chọn file ảnh.'); return }
    setPreview({ file, url: URL.createObjectURL(file) }); e.target.value = ''
  }
  const sendImage = async () => {
    if (!preview?.file || loading) return
    const before = [...messages, { role: 'user', image: preview.url, text: 'Tìm hoa tương tự ảnh này' }]
    setMessages(before); setLoading(true)
    try {
      const result = await sendAIImage(preview.file, conversation.slice(-40))
      const finalConversation = [...conversation, { role: 'user', content: 'Tìm hoa tương tự ảnh này' }, { role: 'assistant', content: result.text, product_ids: (result.products || []).map(p => p.id) }]
      const finalMessages = [...before, { role: 'ai', text: result.text, products: result.products, intent: result.intent, suggestions: result.suggestions, comparison: result.comparison, shops: result.shops, retrievalMode: result.retrievalMode }]
      setConversation(finalConversation); setMessages(finalMessages); saveSession(finalMessages, finalConversation); setPreview(null)
    } catch {
      setMessages(m => [...m, { role: 'ai', text: 'Mình chưa phân tích được ảnh. Bạn có thể chọn ảnh khác hoặc mô tả bó hoa muốn tìm.' }])
    }
    finally { setLoading(false) }
  }

  const renderChatBody = () => (
    <div className="chatBody">
      {messages.map((m, i) => (
        <div key={i} className={`msg ${m.role} ${m.products?.length > 0 ? 'hasProducts' : ''}`}>
          <div>
            {m.image && <img className="chatImage" src={m.image} alt="Ảnh hoa mẫu"/>}
            {m.text && <div className="msgText">{m.text}</div>}
            {m.retrievalMode && <small className="retrievalMode">
              {m.retrievalMode === 'gemini_vision_attributes' ? 'Gemini nhận diện thuộc tính ảnh mẫu' :
                m.retrievalMode === 'gemini_catalog_advice' ? 'Gemini tư vấn từ catalog đã kiểm tra' :
                m.retrievalMode === 'gemini_card' ? 'Lời chúc do Gemini soạn' :
                ['image_palette', 'color_fallback'].includes(m.retrievalMode) ? 'Gợi ý theo tông màu ảnh' :
                m.semanticEnabled ? 'Tìm kiếm ngữ nghĩa' : 'Tìm kiếm theo từ khóa và bộ lọc'}
            </small>}
            {m.comparison?.product_ids?.length > 0 && <div className="compareTitle"><GitCompare size={14}/> So sánh theo: {m.comparison.criteria?.join(' · ')}</div>}
            {full && m.comparison?.product_ids?.length > 0 && m.products?.length > 0 && <div className="compareTableWrap" role="region" tabIndex={0} aria-label="So sánh sản phẩm"><table className="compareTable"><thead><tr><th>Sản phẩm</th><th>Giá</th><th>Đánh giá</th><th>Lượt đánh giá</th><th>Giao hàng</th></tr></thead><tbody>{m.products.slice(0, 4).map(p => <tr key={`compare-${p.id}`}><td>{p.name}</td><td>{p.displayPrice ? formatMoney(p.displayPrice) : (p.minPrice === p.maxPrice ? formatMoney(p.minPrice) : `Từ ${formatMoney(p.minPrice)}`)}</td><td>{p.reviews > 0 && p.rating != null ? `⭐ ${p.rating}` : 'Chưa có đánh giá'}</td><td>{p.reviews}</td><td>{p.deliveryLabel}</td></tr>)}</tbody></table></div>}
            {m.shops?.length > 0 && <div className="chatShops">{m.shops.map(s => <div className="chatShop" key={s.id}><div className="chatShopIcon">🌸</div><div><b>{s.name}</b><small>Thông tin liên hệ được bảo mật</small>{s.review_count > 0 && s.rating != null && <small>⭐ {s.rating}</small>}</div><Link to={`/search?q=${encodeURIComponent(s.name)}`}>Xem shop</Link></div>)}</div>}
            {m.products?.length > 0 && <div className="chatProducts">{m.products.map(p => <AIProductCard key={p.id} p={p} compact={compact} onAdd={(product, variant, options, quantity) => addToCart(product, variant, options, quantity)}/>)}</div>}
          </div>
        </div>
      ))}
      {loading && <div className="msg ai"><div className="typing">Mình đang phân tích yêu cầu, kiểm tra giá và lịch giao <i></i><i></i><i></i></div></div>}
      <div ref={messagesEndRef} style={{ height: 1 }} />
    </div>
  )

  return <>
    {compact && !open && <button className="aiFab" onClick={() => user ? setOpen(true) : navigate('/login', { state: { from: window.location.pathname } })}><Sparkles size={19}/> AI</button>}
    {open && <div className={`chatOverlay assistant-ui ${full ? 'fullChat' : ''}`}>
      <div className="chatPanel">
        <div className="chatHead">
          <div className="aiAvatar"><Sparkles size={19}/></div>
          <button className="chatHeadTitle" onClick={() => compact && navigate('/ai')}><b>AI FLOWER Assistant</b><span>{compact ? 'Nhấn để mở trợ lý đầy đủ' : 'Tìm kiếm · So sánh · Tư vấn · Đặt hoa'}</span></button>
          <button className="iconButton" title="Cuộc trò chuyện mới" onClick={() => reset(true)}><RotateCcw size={16}/></button>
          {compact && <button className="continueChat" title="Mở trang AI đầy đủ" onClick={() => navigate('/ai')}><MessageSquare size={14}/> Trò chuyện thêm</button>}
          {compact && <button className="close" aria-label="Đóng trợ lý AI" onClick={() => setOpen(false)}><X size={18}/></button>}
        </div>
        {full ? <div className="fullChatLayout">
          <aside className="recentChats">
            <div className="recentHeader"><div><b>Cuộc trò chuyện</b><small>Gần đây</small></div><button onClick={() => reset(true)}><MessageSquare size={15}/> Mới</button></div>
            {history.length === 0 ? <div className="recentEmpty"><Clock3 size={18}/><span>Các cuộc trò chuyện gần đây sẽ được lưu ở đây.</span></div> : history.map(item => <div key={item.id} className={`recentItem ${item.id === sessionId ? 'active' : ''}`}><button className="recentOpen" onClick={() => loadChat(item)}><MessageSquare size={14}/><span><b>{item.title}</b><small>{new Date(item.updatedAt).toLocaleString('vi-VN',{day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'})}</small></span></button><button className="recentDelete" title="Xóa" onClick={() => removeHistory(item.id)}><Trash2 size={13}/></button></div>)}
          </aside>
          <main className="chatMain">{renderChatBody()}</main>
        </div> : renderChatBody()}
        {preview && <div className="imagePreview"><img src={preview.url} alt="Ảnh chuẩn bị gửi"/><div className="attachmentInfo"><b>Ảnh hoa mẫu</b><span>Ảnh đã sẵn sàng để tìm hoa tương tự.</span></div><button type="button" className="attachmentRemove" aria-label="Bỏ ảnh mẫu" onClick={() => setPreview(null)} disabled={loading}><X size={18}/></button><button type="button" className="imageSend" onClick={sendImage} disabled={loading}><Sparkles size={16}/>{loading ? 'Đang phân tích…' : 'Phân tích ảnh'}</button></div>}
        <div className="chatInput">
          <label title="Tìm hoa bằng hình ảnh"><Image size={19}/><input ref={fileRef} type="file" accept="image/*" aria-label="Chọn ảnh hoa mẫu" onChange={onFile}/></label>
          <input value={text} onChange={e => setText(e.target.value)}
            onKeyDown={e => {
              if (e.key === 'Enter' && !e.nativeEvent.isComposing) preview ? sendImage() : send()
            }} placeholder="Mô tả bó hoa bạn đang tìm..." aria-label="Mô tả hoa muốn tìm" disabled={loading}/>
          <button className="send" aria-label={preview ? 'Gửi ảnh hoa' : 'Gửi câu hỏi'}
            onClick={() => preview ? sendImage() : send()} disabled={loading || (!text.trim() && !preview)}><Send size={18}/></button>
        </div>
        <div className="hint"><ShoppingBag size={12}/> {compact ? 'Giá · đánh giá · ngày giao. Nhấn tiêu đề để mở AI Assistant đầy đủ.' : 'AI lấy dữ liệu trực tiếp từ marketplace. Bạn có thể hỏi tiếp, so sánh, xem chi tiết và thêm vào giỏ.'}</div>
      </div>
    </div>}
  </>
}
