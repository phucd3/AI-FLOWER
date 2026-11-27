import { useEffect, useMemo, useRef, useState } from 'react'
import { Link, useSearchParams, useNavigate } from 'react-router-dom'
import { MessageCircle, RefreshCw, Send, Store, UserRound, Package, BadgeDollarSign, CheckCircle2, Pin, X } from 'lucide-react'
import { api } from '../services/api'
import { useStore } from '../context/StoreContext'

const fmtTime = value => value ? new Date(value).toLocaleString('vi-VN', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }) : ''
const money = n => Number(n || 0).toLocaleString('vi-VN') + 'đ'
const CHAT_POLICY = 'Chỉ trao đổi về sản phẩm/dịch vụ hoa. Không gửi địa chỉ shop, số điện thoại, email, mạng xã hội, link liên hệ hoặc thanh toán ngoài hệ thống.'

import { absoluteMedia } from '../services/media'

function localChatPolicyError(value) {
  const raw = (value || '').trim()
  if (!raw) return 'Tin nhắn không được để trống.'
  const norm = raw.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '').replaceAll('đ', 'd')
  if (/(?:https?:\/\/|www\.|[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,})/i.test(raw)) return CHAT_POLICY
  const terms = ['so dien thoai','sdt','dien thoai','hotline','email','gmail','zalo','facebook','messenger','instagram','telegram','whatsapp','tiktok','ib rieng','inbox rieng','lien he rieng','ket ban zalo','add zalo','nick zalo','dia chi shop','dia chi cua shop','dia chi cua hang','so nha','dia chi','vi tri shop','vi tri cua hang','shop o dau','cua hang o dau','ngo','ngach','toa nha','chung cu','duong so','chuyen khoan truc tiep','chuyen khoan cho shop','stk','so tai khoan','tai khoan ngan hang','thanh toan ngoai','thanh toan rieng','dat ngoai he thong','chot ngoai he thong','mua ngoai he thong','tra tien ngoai','coc ngoai','ban bao nhieu tuoi','shop bao nhieu tuoi','ban o dau','noi chuyen rieng','thoi tiet','bong da','phim','game','chinh tri']
  if (terms.some(x => norm.includes(x))) return CHAT_POLICY
  const digits = raw.replace(/[^0-9+]/g, '')
  if (/(?:\+84|0084|0)\d{9,10}/.test(digits) || /\b\d{3}[- .]?\d{3}[- .]?\d{3,4}\b/.test(raw)) return CHAT_POLICY
  if (/\b(?:phuong|quan|huyen|thi xa)\s+\d+[a-z]?\b/i.test(norm)) return CHAT_POLICY
  return ''
}

function ProductMessageCard({ m, user, onQuote, onAccept, accepting, onPin, storeProduct }) {
  const quote = m.message_type === 'QUOTE'
  const system = m.message_type === 'SYSTEM'
  if (system) return <div className="chatSystemMessage"><CheckCircle2 size={15} /><span>{m.content}</span></div>

  const img = absoluteMedia(m.product_image) || storeProduct?.image_url || null

  return (
    <div className={`sharedProductCard ${quote ? 'quoteCard' : ''}`}>
      <div className="sharedProductTop">
        <span className="sharedIcon"><Package size={17} /></span>
        <div style={{ flex: 1, minWidth: 0 }}>
          <b>{quote ? 'Báo giá từ shop' : 'Sản phẩm được gửi trong chat'}</b>
          <small>{m.product_name || 'Sản phẩm hoa'}</small>
        </div>
        {user?.role === 'CUSTOMER' && m.product_id && onPin && (
          <button
            type="button"
            className="pinProductMiniBtn"
            onClick={() => onPin(m)}
            title="Ghim sản phẩm này lên thanh chat"
          >
            <Pin size={12} /> Ghim
          </button>
        )}
      </div>

      <div className="sharedProductBody">
        {img ? (
          <img src={img} alt={m.product_name || 'Hoa'} className="sharedProductThumb" />
        ) : (
          <div className="sharedProductEmoji">{storeProduct?.emoji || '🌸'}</div>
        )}
        <div className="sharedProductInfo">
          <strong>{m.product_name}</strong>
          <span>Biến thể: {m.variant_name || 'Tiêu chuẩn'} · SL: {m.quantity || 1}</span>
          {m.option_summary && <span>Phụ kiện: {m.option_summary}</span>}
          <b>{money(m.unit_price)}</b>
        </div>
      </div>

      {m.content && <p className="sharedProductNote">{m.content}</p>}
      {quote && (
        <div className="quoteStatus">
          {m.quote_status === 'PENDING' ? 'Đang chờ khách xác nhận' : m.quote_status === 'ACCEPTED' ? 'Đã xác nhận' : 'Đã xử lý'}
        </div>
      )}
      {quote && user.role === 'CUSTOMER' && m.quote_status === 'PENDING' && (
        <button className="primary quoteAcceptBtn" disabled={accepting === m.id} onClick={() => onAccept(m)}>
          {accepting === m.id ? 'Đang xử lý...' : '✓ Xác nhận báo giá & thêm vào giỏ'}
        </button>
      )}
      {!quote && user.role === 'SELLER' && (
        <button className="secondary quoteBtn" onClick={() => onQuote(m)}>
          <BadgeDollarSign size={15} /> Báo giá mẫu này
        </button>
      )}
    </div>
  )
}

export default function Messages() {
  const { user, refreshCart, products } = useStore()
  const [searchParams] = useSearchParams()
  const nav = useNavigate()

  const [conversations, setConversations] = useState([])
  const [activeId, setActiveId] = useState(null)
  const [messages, setMessages] = useState([])
  const [text, setText] = useState('')
  const [loading, setLoading] = useState(true)
  const [sending, setSending] = useState(false)
  const [error, setError] = useState('')
  const [accepting, setAccepting] = useState(null)
  const [sharing, setSharing] = useState(false)
  const [conversationQuery, setConversationQuery] = useState('')
  const [sellerFilter, setSellerFilter] = useState('ALL')
  const [pinnedProduct, setPinnedProduct] = useState(null)

  const bottomRef = useRef(null)
  const sharedRef = useRef('')

  const isSeller = user?.role === 'SELLER'
  const shopParam = searchParams.get('shop')
  const active = useMemo(() => conversations.find(x => x.id === activeId) || null, [conversations, activeId])

  const shareRequested = searchParams.get('share_product') === '1'
  const shareKey = `${shopParam || ''}-${searchParams.get('product') || ''}-${searchParams.get('variant') || ''}-${searchParams.get('options') || ''}`

  const pinProductParam = searchParams.get('pin_product') || (!shareRequested ? searchParams.get('product') : null)
  const pinVariantParam = searchParams.get('pin_variant') || searchParams.get('variant')
  const pinOptionsParam = searchParams.get('options')

  // Load pinned product details whenever URL pin parameters change
  useEffect(() => {
    if (!pinProductParam || isSeller) {
      return
    }
    let alive = true
    const loadPinned = async () => {
      const pId = Number(pinProductParam)
      if (!pId) return
      try {
        let p = products?.find(item => item.id === pId)
        if (!p) {
          p = await api.product(pId)
        }
        if (!alive || !p) return

        const vId = pinVariantParam ? Number(pinVariantParam) : (p.variants?.[0]?.id || null)
        const selectedVar = p.variants?.find(v => v.id === vId) || p.variants?.[0] || null
        const optionIds = (pinOptionsParam || '').split(',').filter(Boolean).map(Number)
        const selectedOpts = (p.options || []).filter(o => optionIds.includes(o.id))
        const optPrice = selectedOpts.reduce((sum, o) => sum + Number(o.price || 0), 0)
        const unitPrice = Number(selectedVar?.price || p.price || p.base_price || 0) + optPrice
        const rawImg = selectedVar?.image_urls?.[0] || p.image_url || (p.image_urls?.[0]) || null

        setPinnedProduct({
          id: p.id,
          name: p.name,
          price: unitPrice,
          image_url: absoluteMedia(rawImg),
          variant_id: selectedVar?.id || null,
          variant_name: selectedVar?.name || null,
          option_ids: optionIds,
          option_summary: selectedOpts.map(o => o.name).join(', ') || null,
          emoji: p.emoji || '🌸',
        })
      } catch {
        // A missing pinned product does not stop the conversation from loading.
      }
    }
    loadPinned()
    return () => { alive = false }
  }, [pinProductParam, pinVariantParam, pinOptionsParam, products, isSeller])

  const unpinProduct = () => {
    setPinnedProduct(null)
    const nextParams = new URLSearchParams(searchParams)
    nextParams.delete('pin_product')
    nextParams.delete('pin_variant')
    nextParams.delete('options')
    nextParams.delete('product')
    nextParams.delete('variant')
    nav({ search: nextParams.toString() }, { replace: true })
  }

  const pinFromMessage = (m) => {
    if (!m.product_id) return
    const storeP = products?.find(p => p.id === m.product_id)
    setPinnedProduct({
      id: m.product_id,
      name: m.product_name,
      price: m.unit_price,
      image_url: absoluteMedia(m.product_image) || storeP?.image_url || null,
      variant_id: m.variant_id,
      variant_name: m.variant_name,
      option_ids: m.option_ids || [],
      option_summary: m.option_summary || null,
      emoji: storeP?.emoji || '🌸',
    })
  }

  const loadConversations = async (preferShop = false) => {
    if (!user) return
    try {
      const rows = await api.conversations()
      setConversations(rows)
      if (preferShop && user.role === 'CUSTOMER' && shopParam) {
        const shopId = Number(shopParam)
        if (shopId) {
          const existing = rows.find(x => x.shop_id === shopId)
          if (existing) {
            setActiveId(existing.id)
          } else {
            const created = await api.createConversation(shopId)
            setConversations(prev => [created, ...prev.filter(x => x.id !== created.id)])
            setActiveId(created.id)
          }
        }
      } else if (!activeId && rows[0]) {
        setActiveId(rows[0].id)
      }
    } catch (e) {
      setError(e.message)
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    setLoading(true)
    loadConversations(true)
  }, [user?.id, shopParam])

  useEffect(() => {
    if (!activeId) {
      setMessages([])
      return
    }
    let alive = true
    let markingRead = false
    const load = async () => {
      try {
        const rows = await api.messages(activeId)
        if (alive) {
          setMessages(rows)
          if (!markingRead && rows.some(message => message.sender_id !== user?.id && !message.read_at)) {
            markingRead = true
            try {
              await api.markConversationRead(activeId)
              if (alive) loadConversations(false)
            } finally {
              markingRead = false
            }
          }
        }
      } catch (e) {
        if (alive) setError(e.message)
      }
    }
    load()
    const timer = setInterval(load, 3000)
    return () => { alive = false; clearInterval(timer) }
  }, [activeId, user?.id])

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages.length])

  // Legacy auto-share support when explicit share_product=1 is requested
  useEffect(() => {
    const run = async () => {
      if (!activeId || !shareRequested || sharedRef.current === shareKey || user?.role !== 'CUSTOMER') return
      const productId = Number(searchParams.get('product'))
      const variantId = Number(searchParams.get('variant'))
      const optionIds = (searchParams.get('options') || '').split(',').filter(Boolean).map(Number)
      if (!productId || !variantId) return
      sharedRef.current = shareKey
      setSharing(true)
      try {
        const m = await api.shareProduct(activeId, { product_id: productId, variant_id: variantId, quantity: 1, option_ids: optionIds })
        setMessages(prev => prev.some(x => x.id === m.id) ? prev : [...prev, m])
      } catch (e) {
        setError(e.message)
        sharedRef.current = ''
      } finally {
        setSharing(false)
      }
    }
    run()
  }, [activeId, shareRequested, shareKey, user?.role])

  // Explicit share button on the pinned product banner
  const sharePinnedProduct = async () => {
    if (!activeId || !pinnedProduct || sharing) return
    setSharing(true)
    setError('')
    try {
      const m = await api.shareProduct(activeId, {
        product_id: pinnedProduct.id,
        variant_id: pinnedProduct.variant_id,
        quantity: 1,
        option_ids: pinnedProduct.option_ids || []
      })
      setMessages(prev => prev.some(x => x.id === m.id) ? prev : [...prev, m])
      loadConversations(false)
    } catch (err) {
      setError(err.message)
    } finally {
      setSharing(false)
    }
  }

  const send = async e => {
    e?.preventDefault()
    const value = text.trim()
    if (!value || !activeId || sending) return
    const policyError = localChatPolicyError(value)
    if (policyError) { setError(policyError); return }
    setSending(true)
    setError('')
    try {
      // Auto-share pinned product if not yet shared in this conversation so seller knows the context
      if (pinnedProduct && user?.role === 'CUSTOMER' && pinnedProduct.variant_id) {
        const alreadyShared = messages.some(m => m.message_type === 'PRODUCT' && m.product_id === pinnedProduct.id)
        if (!alreadyShared) {
          try {
            const pm = await api.shareProduct(activeId, {
              product_id: pinnedProduct.id,
              variant_id: pinnedProduct.variant_id,
              quantity: 1,
              option_ids: pinnedProduct.option_ids || []
            })
            setMessages(prev => prev.some(x => x.id === pm.id) ? prev : [...prev, pm])
          } catch {
            // Continue sending the message if the optional product share fails.
          }
        }
      }

      const m = await api.sendMessage(activeId, value)
      setMessages(prev => [...prev, m])
      setText('')
      loadConversations(false)
    } catch (e) {
      setError(e.message)
    } finally {
      setSending(false)
    }
  }

  const onQuote = async m => {
    const raw = window.prompt(`Nhập giá báo cho ${m.product_name} - ${m.variant_name} (đã gồm phụ kiện):`, String(Math.round(Number(m.unit_price || 0))))
    if (raw === null) return
    const price = Number(raw.replace(/[^0-9]/g, ''))
    if (!price || price <= 0) {
      setError('Giá báo phải lớn hơn 0.')
      return
    }
    try {
      const q = await api.createQuote(activeId, {
        product_id: m.product_id,
        variant_id: m.variant_id,
        quantity: m.quantity || 1,
        option_ids: m.option_ids || [],
        unit_price: price,
        note: `Shop báo giá ${money(price)}/sản phẩm.`
      })
      setMessages(prev => [...prev, q])
    } catch (e) {
      setError(e.message)
    }
  }

  const onAccept = async m => {
    setAccepting(m.id)
    setError('')
    try {
      await api.acceptQuote(activeId, m.id)
      await refreshCart()
      setMessages(prev => prev.map(x => x.id === m.id ? { ...x, quote_status: 'ACCEPTED' } : x))
      alert('Đã thêm báo giá vào giỏ. Bạn có thể vào thanh toán để hoàn tất đơn.')
      nav('/checkout')
    } catch (e) {
      setError(e.message)
    } finally {
      setAccepting(null)
    }
  }

  const visibleConversations = conversations.filter(c => {
    const name = isSeller ? c.customer_name : c.shop_name
    const matches = name?.toLowerCase().includes(conversationQuery.toLowerCase())
    const hasUnread = Number(c.unread_count || 0) > 0
    return matches && (!isSeller || sellerFilter === 'ALL' || (sellerFilter === 'UNREAD' && hasUnread))
  })

  if (!user) {
    return (
      <main className="page">
        <div className="empty">
          <div>💬</div>
          <h2>Đăng nhập để nhắn tin</h2>
          <p>Bạn có thể trò chuyện trực tiếp với shop trước khi đặt hoa.</p>
          <Link className="primary" to="/login">Đăng nhập</Link>
        </div>
      </main>
    )
  }

  return (
    <main className={`page messagesPage ${isSeller ? 'sellerMessages' : 'buyerMessages'}`}>
      <div className="pageHeader messagesHeader">
        <span className="eyebrow">{isSeller ? 'SELLER INBOX' : 'CUSTOMER MESSAGES'}</span>
        <h1>{isSeller ? 'Hộp thư khách hàng' : 'Tin nhắn với shop'}</h1>
        <p>
          {isSeller
            ? 'Theo dõi khách hàng, xử lý yêu cầu sản phẩm và gửi báo giá từ một nơi.'
            : 'Trao đổi riêng với shop về mẫu hoa, biến thể, phụ kiện và đơn hàng của bạn.'}
        </p>
      </div>

      <div className="messagesShell">
        <aside className="conversationList">
          <div className="conversationHeader">
            <div>
              <b>{isSeller ? 'Khách hàng' : 'Shop đã nhắn'}</b>
              <small>{conversations.length} cuộc trò chuyện</small>
            </div>
            <button title="Làm mới" onClick={() => loadConversations(false)}><RefreshCw size={15} /></button>
          </div>

          <div className="conversationTools">
            <input
              value={conversationQuery}
              onChange={e => setConversationQuery(e.target.value)}
              placeholder={isSeller ? 'Tìm khách hàng...' : 'Tìm shop...'}
            />
            {isSeller && (
              <div className="inboxFilters">
                <button className={sellerFilter === 'ALL' ? 'active' : ''} onClick={() => setSellerFilter('ALL')}>Tất cả</button>
                <button className={sellerFilter === 'UNREAD' ? 'active' : ''} onClick={() => setSellerFilter('UNREAD')}>Chưa đọc</button>
              </div>
            )}
          </div>

          {loading ? (
            <div className="conversationEmpty">Đang tải...</div>
          ) : conversations.length === 0 ? (
            <div className="conversationEmpty">
              <MessageCircle size={24} />
              <p>{isSeller ? 'Chưa có khách hàng nhắn tin.' : 'Chưa có cuộc trò chuyện.'}</p>
              {!isSeller && (
                <>
                  <Link to="/sellers">Tìm shop để nhắn →</Link>
                  <Link to="/search">Khám phá sản phẩm →</Link>
                </>
              )}
              <button type="button" onClick={() => loadConversations(false)}>Làm mới hộp thư</button>
            </div>
          ) : visibleConversations.length === 0 ? (
            <div className="conversationEmpty"><p>Không tìm thấy cuộc trò chuyện phù hợp.</p></div>
          ) : (
            visibleConversations.map(c => (
              <button
                key={c.id}
                className={`conversationItem ${activeId === c.id ? 'active' : ''}`}
                onClick={() => setActiveId(c.id)}
              >
                <span className="conversationAvatar">{isSeller ? <UserRound size={16} /> : <Store size={16} />}</span>
                <span className="conversationText">
                  <b>{isSeller ? c.customer_name : c.shop_name}</b>
                  <small>{c.last_message || 'Bắt đầu cuộc trò chuyện'}</small>
                  <em>{fmtTime(c.last_message_at)}</em>
                </span>
                {c.unread_count > 0 && <strong>{c.unread_count > 99 ? '99+' : c.unread_count}</strong>}
              </button>
            ))
          )}
        </aside>

        <section className="messagePanel">
          {active ? (
            <>
              <div className="messagePanelHead">
                <div className="conversationAvatar">{isSeller ? <UserRound size={17} /> : <Store size={17} />}</div>
                <div>
                  <b>{isSeller ? active.customer_name : active.shop_name}</b>
                  <small>{isSeller ? 'Khách hàng · tư vấn sản phẩm và báo giá' : 'Cuộc trò chuyện riêng với shop'}</small>
                </div>
              </div>

              <div className="messageBody">
                <div className="messageIntro">
                  <MessageCircle size={17} />
                  <span>
                    {isSeller
                      ? 'Tư vấn mẫu, kiểm tra tồn kho, báo giá và xác nhận nhu cầu khách hàng.'
                      : 'Hỏi shop về mẫu hoa, biến thể, phụ kiện, giá và giao hàng.'}
                  </span>
                </div>

                {messages.map(m => {
                  const storeP = products?.find(p => p.id === m.product_id)
                  return m.message_type === 'TEXT' ? (
                    <div key={m.id} className={`directMessage ${m.sender_id === user.id ? 'mine' : 'theirs'}`}>
                      <div className="messageBubble">{m.content}</div>
                      <small>{m.sender_id === user.id ? 'Bạn' : m.sender_name} · {fmtTime(m.created_at)}</small>
                    </div>
                  ) : (
                    <div key={m.id} className={`directMessage ${m.sender_id === user.id ? 'mine' : 'theirs'}`}>
                      <ProductMessageCard
                        m={m}
                        user={user}
                        onQuote={onQuote}
                        onAccept={onAccept}
                        accepting={accepting}
                        onPin={pinFromMessage}
                        storeProduct={storeP}
                      />
                      <small>{m.sender_id === user.id ? 'Bạn' : m.sender_name} · {fmtTime(m.created_at)}</small>
                    </div>
                  )
                })}

                {sharing && <div className="sharingHint">📦 Đang gửi sản phẩm vào chat...</div>}
                <div ref={bottomRef} />
              </div>

              {/* Chat Composer with Pinned Product Banner */}
              <div className="messageComposerWrap">
                {pinnedProduct && (
                  <div className="pinnedProductBar">
                    <div className="pinnedProductLeft">
                      <span className="pinnedBadge"><Pin size={13} /> Đang ghim sản phẩm</span>
                      <div className="pinnedProductMain">
                        {pinnedProduct.image_url ? (
                          <img src={pinnedProduct.image_url} alt={pinnedProduct.name} className="pinnedProductThumb" />
                        ) : (
                          <div className="pinnedProductEmoji">{pinnedProduct.emoji || '🌸'}</div>
                        )}
                        <div className="pinnedProductMeta">
                          <strong className="pinnedProductName">{pinnedProduct.name}</strong>
                          <span className="pinnedProductSub">
                            <b>{money(pinnedProduct.price)}</b>
                            {pinnedProduct.variant_name ? ` · ${pinnedProduct.variant_name}` : ''}
                            {pinnedProduct.option_summary ? ` · ${pinnedProduct.option_summary}` : ''}
                          </span>
                        </div>
                      </div>
                    </div>
                    <div className="pinnedProductActions">
                      <button
                        type="button"
                        className="pinnedSendBtn"
                        onClick={sharePinnedProduct}
                        disabled={sharing}
                        title="Gửi thẻ sản phẩm này vào cuộc trò chuyện"
                      >
                        <Package size={14} /> Gửi vào chat
                      </button>
                      <button
                        type="button"
                        className="pinnedDismissBtn"
                        onClick={unpinProduct}
                        title="Bỏ ghim sản phẩm này"
                      >
                        <X size={15} /> Bỏ ghim
                      </button>
                    </div>
                  </div>
                )}

                <form className="messageComposer" onSubmit={send}>
                  <input
                    value={text}
                    onChange={e => setText(e.target.value)}
                    placeholder={
                      pinnedProduct
                        ? `Hỏi shop về ${pinnedProduct.name}...`
                        : isSeller
                        ? 'Nhắn cho khách về sản phẩm, giá và thời gian chuẩn bị...'
                        : 'Nhắn cho shop về sản phẩm, giá và biến thể...'
                    }
                    maxLength={4000}
                  />
                  <button className="primary" disabled={sending || !text.trim()} title="Gửi tin nhắn">
                    <Send size={17} />
                  </button>
                </form>
              </div>
            </>
          ) : (
            <div className="conversationEmpty big">
              <MessageCircle size={38} />
              <h2>{isSeller ? 'Chọn một khách hàng' : 'Chọn một cuộc trò chuyện'}</h2>
              <p>{isSeller ? 'Chọn khách hàng để xem yêu cầu và xử lý báo giá.' : 'Chọn shop để bắt đầu trao đổi.'}</p>
            </div>
          )}
        </section>
      </div>

      {error && <div className="notice error" style={{ marginTop: 12 }}>{error}</div>}
    </main>
  )
}
