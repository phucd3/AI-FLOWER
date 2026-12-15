import { reviewRating } from '../services/reviewRating'
import { createContext, useContext, useEffect, useMemo, useRef, useState } from 'react'
import {
  ACADEMIC_DEMO, COMMERCIAL_LIVE, COOKIE_SESSION, SESSION_STORAGE_KEY, TOKEN_KEY,
  api, browserSessionMarker, clearToken, forgetBrowserSession, getToken, setToken,
} from '../services/api'
import { absoluteMedia } from '../services/media'
import { academicCatalogImage } from '../utils/academicCatalog'
import { CART_INTEGER_MAX } from '../utils/cartCheckout'
import { toast } from '../utils/toast'
const StoreContext=createContext(null)
const fallbackEmoji=['🌹','🌻','🌷','💐','🌸','🌺']
export const normalizeCatalogProduct=(p,i=0)=>({...p,image_url:absoluteMedia(p.image_url) || (ACADEMIC_DEMO ? academicCatalogImage(p) : p.image_url),image_urls:(p.image_urls||[]).map(absoluteMedia),video_urls:(p.video_urls||[]).map(absoluteMedia),shop:p.shop_name||'AI FLOWER Seller',emoji:p.emoji||fallbackEmoji[i%fallbackEmoji.length],rating:reviewRating(p),reviews:p.review_count||0,category:p.occasion||'Khác',variants:(p.variants||[]).map(v=>({...v,price:Number(v.price),image_urls:(v.image_urls||[]).map(absoluteMedia)})),options:(p.options||[]).map(o=>({...o,price:Number(o.price)}))})
export function StoreProvider({children}){
 const [products,setProducts]=useState([]); const [cart,setCart]=useState([]); const [user,setUser]=useState(null); const [loading,setLoading]=useState(true); const [error,setError]=useState(''); const [catalogLoading,setCatalogLoading]=useState(true); const [catalogAttempt,setCatalogAttempt]=useState(0)
 const [cartStatus, setCartStatus] = useState('loading')
 const [storefrontMode, setStorefrontMode] = useState(null)
 const [storefrontModeStatus, setStorefrontModeStatus] = useState(COMMERCIAL_LIVE ? 'loading' : 'not-applicable')
 useEffect(() => {
   if (!COMMERCIAL_LIVE) return
   const controller = new AbortController()
   api.storefrontMode(controller.signal).then(mode => {
     if (typeof mode?.demo_read_only !== 'boolean') throw new Error('Invalid operational mode')
     setStorefrontMode(mode); setStorefrontModeStatus('ready')
   }).catch(() => { if (!controller.signal.aborted) setStorefrontModeStatus('error') })
   return () => controller.abort()
 }, [])
 const [sessionCheckFailed, setSessionCheckFailed] = useState(false)
 const [sessionCheckAttempt, setSessionCheckAttempt] = useState(0)
 const hasCartSnapshot = useRef(false)
 const cartSequence = useRef(0)
 const refreshCart = async () => {
   const token = getToken()
   if (!token || (user && user.role !== 'CUSTOMER')) return null
   const sequence = ++cartSequence.current
   const current = () => sequence === cartSequence.current && getToken() === token
   setCartStatus(hasCartSnapshot.current ? 'refreshing' : 'loading')
   try {
     const c = await api.cart()
     if (!current()) return null
     const mapped = c.items.map(x=>{const matchingProduct=products.find(p=>p.id===x.product_id);const matchingVariant=matchingProduct?.variants?.find(v=>v.id===x.variant_id);const rawImage=x.image_url||matchingVariant?.image_urls?.[0]||matchingProduct?.image_url||matchingProduct?.image_urls?.[0]||null;return {cartId:x.id,productId:x.product_id,variantId:x.variant_id,name:x.name,image_url:absoluteMedia(rawImage),shop:x.shop_name||'Marketplace',commerceIssue:x.commerce_issue,shopId:x.shop_id,shopCity:x.shop_city,shopDistrict:x.shop_district,deliveryFee:null,emoji:matchingProduct?.emoji||'🌸',selectedVariant:{id:x.variant_id,name:x.variant_name,price:Number(x.unit_price),availability_type:x.availability_type,shipping_method:x.shipping_method||'INTERNAL',minimum_preorder_days:Number(x.minimum_preorder_days||0),preparation_time_days:Number(x.preparation_time_days||0),daily_capacity:x.daily_capacity,stock_quantity:x.stock_quantity == null ? null : Number(x.stock_quantity),image_urls:(x.image_urls||matchingVariant?.image_urls||[]).map(absoluteMedia)},selectedOptions:(x.options||[]).map(o=>({...o,price:Number(o.price)})),quantity:x.quantity,price:Number(x.unit_price),lineTotal:Number(x.line_total),optionIds:x.option_ids||[]}})
     setCart(mapped)
     hasCartSnapshot.current = true
     setCartStatus('ready')
     return mapped
   } catch {
     if (current()) setCartStatus(hasCartSnapshot.current ? 'stale' : 'error')
     return null
   }
 }

 useEffect(() => {
   let active = true
   setCatalogLoading(true)
   setError('')
   api.products().then(items => {
     if (active) setProducts(items.map(normalizeCatalogProduct))
   }).catch(error => {
     if (active) setError(error.message || 'Không thể tải danh mục.')
   }).finally(() => { if (active) setCatalogLoading(false) })
   return () => { active = false }
 }, [catalogAttempt])
 useEffect(() => {
   const controller = new AbortController()
   const token = getToken()
   const marker = browserSessionMarker()
   const current = () => !controller.signal.aborted && getToken() === token && browserSessionMarker() === marker
   setSessionCheckFailed(false)
   if (!token && !COOKIE_SESSION) {
     setLoading(false)
     return
   }
   setLoading(true)
   const cancelProbe = () => controller.abort()
   window.addEventListener('pagehide', cancelProbe)
   api.me(controller.signal).then(account => {
     // api.me can learn a new cookie-session marker from this response.
     if (!controller.signal.aborted && getToken() === token) {
       if (COOKIE_SESSION) setToken()
       setUser(account)
     }
   }).catch(error => {
     if (!current()) return
     if (error.status === 401) clearToken()
     else setSessionCheckFailed(true)
   }).finally(() => {
     if (!controller.signal.aborted) setLoading(false)
   })
   // A document returned from the back-forward cache still needs a session probe.
   const resumeProbe = event => { if (event.persisted) setSessionCheckAttempt(n => n + 1) }
   window.addEventListener('pageshow', resumeProbe)
   return () => {
     controller.abort()
     window.removeEventListener('pagehide', cancelProbe)
     window.removeEventListener('pageshow', resumeProbe)
   }
 }, [sessionCheckAttempt])
 useEffect(()=>{ if(!user) return; if(user.role!=='CUSTOMER'){setCart([]);return} refreshCart().catch(()=>{}) },[user?.id,user?.role])

 const resetSession = () => {
   setUser(null)
   cartSequence.current += 1
   hasCartSnapshot.current = false
   setCartStatus('loading')
   setCart([])
 }
 const login = async (email, password) => {
   const loginResult = await api.login(email, password)
   const token = setToken(loginResult.access_token)
   try {
     const account = await api.me()
     if (getToken() !== token) throw new Error('Phiên đăng nhập đã thay đổi.')
     setUser(account)
     return account
   } catch (error) {
     if (getToken() === token) clearToken()
     throw error
   }
 }
 const logout = () => {
   const finish = () => {
     clearToken()
     if (!COMMERCIAL_LIVE) localStorage.removeItem('flowerai_remember_email')
     resetSession()
   }
   if (COMMERCIAL_LIVE) {
     const marker = browserSessionMarker()
     const token = getToken()
     const finishCurrent = () => {
       if (getToken() !== token || browserSessionMarker() !== marker) return false
       finish()
       forgetBrowserSession()
       return true
     }
     return api.logout().then(finishCurrent).catch(error => {
       if (error.sessionTransitionHandled) return false
       if (error.status === 401) return finishCurrent()
       toast.info('Chưa kết thúc được phiên đăng nhập. Vui lòng thử lại.')
       return false
     })
   }
   if (COOKIE_SESSION) {
     return api.logout().then(() => { finish(); return true }).catch(error => {
       if (error.status === 401) { finish(); return true }
       toast.info('Chưa kết thúc được phiên đăng nhập. Vui lòng thử lại.')
       return false
     })
   }
   if (getToken()) api.logout().catch(error => {
     if (error.status !== 401) toast.info('Đã đăng xuất trên thiết bị này. Chưa xác nhận kết thúc phiên trên máy chủ.')
   })
   finish()
   return true
 }
 useEffect(() => {
   const expire = event => {
     resetSession()
     if (COMMERCIAL_LIVE && event.detail?.replaced) {
       const path = '/login?session=replaced'
       if (window.location.pathname + window.location.search !== path) window.location.replace(path)
       return
     }
     toast.info('Phiên đã hết hạn. Vui lòng đăng nhập lại.')
   }
   const syncSession = event => {
     if (COMMERCIAL_LIVE && event.type === 'storage' && event.key === SESSION_STORAGE_KEY &&
         event.newValue !== event.oldValue) {
       // All tabs share the HttpOnly cookie. Reload to drop state tied to the
       // previous account or browser session, then use the shared cookie.
       window.location.reload()
       return
     }
     if ((event.type === 'pageshow' || event.key === TOKEN_KEY || event.key === null) && !getToken()) resetSession()
   }
   window.addEventListener('flowerai-session-expired', expire)
   window.addEventListener('storage', syncSession)
   window.addEventListener('pageshow', syncSession)
   return () => {
     window.removeEventListener('flowerai-session-expired', expire)
     window.removeEventListener('storage', syncSession)
     window.removeEventListener('pageshow', syncSession)
   }
 }, [])
 useEffect(() => {
   if (!COMMERCIAL_LIVE || !user?.id) return
   const controller = new AbortController()
   let checking = false
   const checkSession = async () => {
     if (controller.signal.aborted || checking || !getToken()) return
     checking = true
     try {
       const current = await api.me(controller.signal)
       if (!controller.signal.aborted && current.id !== user.id) window.location.reload()
     } catch {
       // Auth errors are handled centrally. A network outage is not a logout.
     } finally { checking = false }
   }
   const timer = window.setInterval(checkSession, 8000)
   document.addEventListener('visibilitychange', checkSession)
   window.addEventListener('pageshow', checkSession)
   window.addEventListener('online', checkSession)
   return () => {
     controller.abort()
     window.clearInterval(timer)
     document.removeEventListener('visibilitychange', checkSession)
     window.removeEventListener('pageshow', checkSession)
     window.removeEventListener('online', checkSession)
   }
 }, [user?.id])
 const cartWriteInFlight = useRef(false)
 const writeCart = async write => {
   if (cartWriteInFlight.current) throw new Error('Giỏ hàng đang được cập nhật. Vui lòng chờ.')
   cartWriteInFlight.current = true
   const token = getToken()
   const priorStatus = cartStatus
   setCartStatus(hasCartSnapshot.current ? 'refreshing' : 'loading')
   try {
     const result = await write()
     const items = getToken() === token ? await refreshCart() : null
     return { result, items }
   } catch (error) {
     if (getToken() === token) {
       const rejected = error.status >= 400 && error.status < 500 && error.status !== 408
       setCartStatus(hasCartSnapshot.current ? (rejected ? priorStatus : 'stale') : 'error')
     }
     throw error
   } finally {
     cartWriteInFlight.current = false
   }
 }
 const addToCart = async (product, variant, options = [], quantity = 1) => {
   if (user?.role !== 'CUSTOMER') throw new Error('Chỉ khách hàng mới có thể thêm vào giỏ.')
   if (!variant || !Number.isInteger(quantity) || quantity < 1 || quantity > CART_INTEGER_MAX) throw new Error('Mẫu hoặc số lượng chưa hợp lệ.')
   const { result, items } = await writeCart(() => api.addCart({
     product_id: product.id, variant_id: variant.id, quantity, option_ids: options.map(option => option.id),
   }))
   const refreshed = Boolean(items?.some(item => item.cartId === result.cart_item_id))
   if (refreshed) toast.cart('Đã thêm vào giỏ hoa', product.name)
   else toast.info('Đã ghi vào giỏ. Danh sách giỏ chưa xác nhận được.')
   return { cartId: result.cart_item_id, refreshed }
 }

 const removeFromCart = async id => {
   const { items } = await writeCart(() => api.deleteCart(id))
   if (items && !items.some(item => item.cartId === id)) toast.info('Đã xoá khỏi giỏ')
   else toast.info('Đã ghi yêu cầu xóa. Hãy tải lại để xem giỏ mới nhất.')
 }
 const updateCartQuantity = async (id, quantity) => {
   if (!cart.some(item => item.cartId === id)) throw new Error('Không tìm thấy sản phẩm trong giỏ.')
   if (!Number.isInteger(quantity) || quantity < 1 || quantity > CART_INTEGER_MAX) throw new Error('Số lượng vượt giới hạn của giỏ.')
   const { items } = await writeCart(() => api.updateCartItem(id, quantity))
   if (!items) toast.info('Đã ghi số lượng. Hãy tải lại để xem giỏ mới nhất.')
 }

 const total=useMemo(()=>cart.reduce((s,x)=>s+(x.lineTotal ?? (x.price*x.quantity)),0),[cart])
 const updateProfile=async body=>{const token=getToken();const updated=await api.updateProfile(body);if(getToken()===token)setUser(updated);return updated}
 const changePassword=body=>api.changePassword(body)
 return <StoreContext.Provider value={{products,cart,cartStatus,user,loading,sessionCheckFailed,retrySessionCheck:()=>setSessionCheckAttempt(n=>n+1),catalogLoading,error,storefrontMode,storefrontModeStatus,retryCatalog:()=>setCatalogAttempt(n=>n+1),login,logout,refreshCart,addToCart,removeFromCart,updateCartQuantity,total,updateProfile,changePassword}}>{children}</StoreContext.Provider>
}
export const useStore=()=>useContext(StoreContext)
