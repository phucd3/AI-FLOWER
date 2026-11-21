import { reviewRating } from '../services/reviewRating'
import { createContext, useContext, useEffect, useMemo, useState } from 'react'
import { api, clearToken, setToken } from '../services/api'
import { toast } from '../utils/toast'
const StoreContext=createContext(null)
const fallbackEmoji=['🌹','🌻','🌷','💐','🌸','🌺']
import { absoluteMedia } from '../services/media'
const normalize=(p,i=0)=>({...p,image_url:absoluteMedia(p.image_url),image_urls:(p.image_urls||[]).map(absoluteMedia),video_urls:(p.video_urls||[]).map(absoluteMedia),shop:p.shop_name||'FlowerAI Seller',emoji:p.emoji||fallbackEmoji[i%fallbackEmoji.length],rating:reviewRating(p),reviews:p.review_count||0,category:p.occasion||'Khác',variants:(p.variants||[]).map(v=>({...v,price:Number(v.price),image_urls:(v.image_urls||[]).map(absoluteMedia)})),options:(p.options||[]).map(o=>({...o,price:Number(o.price)}))})
export function StoreProvider({children}){
 const [products,setProducts]=useState([]); const [cart,setCart]=useState([]); const [user,setUser]=useState(null); const [loading,setLoading]=useState(true); const [error,setError]=useState('')
 const refreshCart=async()=>{if(!localStorage.getItem('flowerai_token')){setCart([]);return} if(user && user.role!=='CUSTOMER'){setCart([]);return} try{const c=await api.cart();setCart(c.items.map(x=>{const matchingProduct=products.find(p=>p.id===x.product_id);const matchingVariant=matchingProduct?.variants?.find(v=>v.id===x.variant_id);const rawImage=x.image_url||matchingVariant?.image_urls?.[0]||matchingProduct?.image_url||matchingProduct?.image_urls?.[0]||null;return {cartId:x.id,productId:x.product_id,variantId:x.variant_id,name:x.name,image_url:absoluteMedia(rawImage),shop:x.shop_name||'Marketplace',shopId:x.shop_id,shopCity:x.shop_city,shopDistrict:x.shop_district,deliveryFee:null,emoji:matchingProduct?.emoji||'🌸',selectedVariant:{id:x.variant_id,name:x.variant_name,price:Number(x.unit_price),availability_type:x.availability_type,minimum_preorder_days:Number(x.minimum_preorder_days||0),preparation_time_days:Number(x.preparation_time_days||0),daily_capacity:x.daily_capacity,stock_quantity:Number(x.stock_quantity||0),image_urls:(x.image_urls||matchingVariant?.image_urls||[]).map(absoluteMedia)},selectedOptions:(x.options||[]).map(o=>({...o,price:Number(o.price)})),quantity:x.quantity,price:Number(x.unit_price),lineTotal:Number(x.line_total),optionIds:x.option_ids||[]}}))}catch(e){setCart([]);if(e?.status!==403)setError(e.message)}}
 useEffect(()=>{(async()=>{try{const ps=await api.products();setProducts(ps.map(normalize));if(localStorage.getItem('flowerai_token')){try{setUser(await api.me())}catch{clearToken()}}}catch(e){setError(e.message)}finally{setLoading(false)}})()},[])
 useEffect(()=>{ if(!user) return; if(user.role!=='CUSTOMER'){setCart([]);return} refreshCart().catch(()=>{}) },[user?.role])
 const login=async(email,password)=>{const t=await api.login(email,password);setToken(t.access_token);const u=await api.me();setUser(u);return u}
 const logout=()=>{clearToken();setUser(null);setCart([])}
 useEffect(() => {
   function expire() {
     setUser(null)
     setCart([])
     toast.info('Phiên đã hết hạn. Vui lòng đăng nhập lại.')
   }
   window.addEventListener('flowerai-session-expired', expire)
   return () => window.removeEventListener('flowerai-session-expired', expire)
 }, [])
 const addToCart=async(product,variant=product.variants?.[0],options=[],quantity=1)=>{if(!user)throw new Error('Vui lòng đăng nhập trước khi thêm vào giỏ.');if(!Number.isInteger(Number(quantity))||Number(quantity)<1)throw new Error('Số lượng thêm vào giỏ không hợp lệ.');await api.addCart({product_id:product.id,variant_id:variant.id,quantity:Number(quantity),option_ids:options.map(o=>o.id)});await refreshCart();toast.cart('Đã thêm vào giỏ hoa', product.name)}
 const removeFromCart=async id=>{const removed=cart.find(x=>x.cartId===id);await api.deleteCart(id);await refreshCart();toast.info('Đã xoá khỏi giỏ', removed?.name||'')}
 const updateCartQuantity=async(id,quantity)=>{const current=cart.find(x=>x.cartId===id);if(!current)throw new Error('Không tìm thấy sản phẩm trong giỏ.');if(!Number.isInteger(Number(quantity))||Number(quantity)<1)throw new Error('Số lượng cần là số nguyên dương.');await api.updateCartItem(id,Number(quantity));await refreshCart()}
 const total=useMemo(()=>cart.reduce((s,x)=>s+(x.lineTotal ?? (x.price*x.quantity)),0),[cart])
 const updateProfile=async body=>{const updated=await api.updateProfile(body);setUser(updated);return updated}
 const changePassword=body=>api.changePassword(body)
 return <StoreContext.Provider value={{products,cart,user,loading,error,login,logout,refreshCart,addToCart,removeFromCart,updateCartQuantity,total,updateProfile,changePassword}}>{children}</StoreContext.Provider>
}
export const useStore=()=>useContext(StoreContext)
