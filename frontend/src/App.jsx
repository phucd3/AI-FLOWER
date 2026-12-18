import { BrowserRouter, Routes, Route, Navigate, Link, useLocation } from 'react-router-dom'
import { lazy, Suspense, useEffect } from 'react'
import { roleHome } from './utils/roleHome'
import Layout from './components/Layout'
import AccountNotifications from './components/AccountNotifications'
import Home from './pages/Home'
import SearchPage from './pages/Search'
import Sellers from './pages/Sellers'
import Settings from './pages/Settings'
import Login from './pages/Login'
import Register from './pages/Register'
import ForgotPassword from './pages/ForgotPassword'
import ShopPage from './pages/ShopPage'
import VoucherCenter from './pages/VoucherCenter'
import { StoreProvider, useStore } from './context/StoreContext'

import { OnboardingStatus } from './components/Onboarding'
import { COMMERCIAL_LIVE } from './services/api'

const ProductDetail = lazy(() => import('./pages/ProductDetail'))
const Cart = lazy(() => import('./pages/Cart'))
const Checkout = lazy(() => import('./pages/Checkout'))
const Profile = lazy(() => import('./pages/Profile'))
const OrderDetail = lazy(() => import('./pages/OrderDetail'))
const Messages = lazy(() => import('./pages/Messages'))
const Wallet = lazy(() => import('./pages/Wallet'))
const SellerDashboard = lazy(() => import('./pages/SellerDashboard'))
const AdminDashboard = lazy(() => import('./pages/AdminDashboard'))
const DriverDashboard = lazy(() => import('./pages/DriverDashboard'))
const ImageSearchPage = lazy(() => import('./pages/ImageSearchPage'))
const AIPage = lazy(() => import('./pages/AIPage'))
const PaymentResult = lazy(() => import('./pages/PaymentResult'))
const CommercialTerms = lazy(() => import('./pages/CommercialTerms'))

function SessionLoading(){
 return <main className="page"><div className="dataCard appLoading" role="status" aria-live="polite"><span className="skeletonLine"/><span className="skeletonLine isShort"/><span className="skeletonLine"/><small>Đang kiểm tra phiên đăng nhập...</small></div></main>
}

function RequireAuth({children, roles}){
 const {user,loading,sessionCheckFailed,retrySessionCheck}=useStore()
 const location=useLocation()
 if(loading)return <SessionLoading/>
 if(sessionCheckFailed)return <main className="page"><div className="empty">
  <h1>Chưa kiểm tra được phiên đăng nhập</h1>
  <p>Kiểm tra kết nối rồi thử lại.</p>
  <button type="button" className="primary" onClick={retrySessionCheck}>Thử lại</button>
 </div></main>
 if(!user)return <Navigate to="/login" replace state={{from:location.pathname + location.search}}/>
 if(user.approval_required)return <OnboardingStatus/>
 if(roles && !roles.includes(user.role))return <RouteNotice denied/>
 return children
}

// Guest + customer only storefront. Seller/Admin accounts are sent to their own workspace.
function StorefrontRoute({children}){
 const {user,loading}=useStore()
 if(loading && !COMMERCIAL_LIVE)return <SessionLoading/>
 if(user && user.role!=='CUSTOMER')return <Navigate to={roleHome(user.role)} replace/>
 return children
}

function RedirectToEcommerceDemo(){
 useEffect(()=>{ window.location.href='/ecommerce-demo.html' },[])
 return <main className="page"><div className="dataCard" style={{textAlign:'center',padding:40}}>Đang chuyển đến E-Commerce Demo...</div></main>
}

function RouteNotice({ denied = false }) {
 const { user, loading } = useStore()
 if (loading) return <SessionLoading/>
 return <main className="page">
  <div className="empty">
   <h1>{denied ? 'Bạn không có quyền truy cập trang này' : 'Không tìm thấy trang'}</h1>
   <Link className="primary" to={roleHome(user?.role)}>Về trang chính</Link>
  </div>
 </main>
}

function CommunityPage() { const { storefrontMode, storefrontModeStatus } = useStore(); return <VoucherCenter enabled={storefrontModeStatus === 'ready' && storefrontMode?.community_enabled === true}/> }

const settingsRoles = COMMERCIAL_LIVE ? ['CUSTOMER', 'SELLER', 'DRIVER'] : ['CUSTOMER']

function AccountSettingsPage() {
 const { user } = useStore()
 if (user?.role === 'CUSTOMER') return <Settings/>
 return <main className="page settingsPage"><AccountNotifications key={user?.id}/></main>
}

export default function App(){return <StoreProvider><BrowserRouter><Layout><Suspense fallback={<SessionLoading/>}><Routes>{COMMERCIAL_LIVE && <Route path="/terms" element={<CommercialTerms/>}/>}{!COMMERCIAL_LIVE && <Route path="/ecommerce-demo" element={<RedirectToEcommerceDemo/>}/>}<Route path="/" element={<StorefrontRoute><Home/></StorefrontRoute>}/><Route path="/image-search" element={<StorefrontRoute><ImageSearchPage/></StorefrontRoute>}/><Route path="/search" element={<StorefrontRoute><SearchPage/></StorefrontRoute>}/><Route path="/product/:id" element={<StorefrontRoute><ProductDetail/></StorefrontRoute>}/><Route path="/cart" element={<RequireAuth roles={['CUSTOMER']}><Cart/></RequireAuth>}/><Route path="/checkout" element={<RequireAuth roles={['CUSTOMER']}><Checkout/></RequireAuth>}/><Route path="/vouchers" element={<RequireAuth roles={['CUSTOMER']}><CommunityPage/></RequireAuth>}/><Route path="/wallet" element={<RequireAuth roles={['CUSTOMER']}><Wallet/></RequireAuth>}/><Route path="/login" element={<Login/>}/><Route path="/register" element={<Register/>}/><Route path="/forgot-password" element={<ForgotPassword/>}/><Route path="/orders/:id/payment" element={<RequireAuth roles={['CUSTOMER']}><PaymentResult/></RequireAuth>}/><Route path="/orders/:id" element={<RequireAuth roles={['CUSTOMER']}><OrderDetail/></RequireAuth>}/><Route path="/messages" element={<RequireAuth roles={['CUSTOMER','SELLER']}><Messages/></RequireAuth>}/><Route path="/sellers" element={<StorefrontRoute><Sellers/></StorefrontRoute>}/><Route path="/shop/:id" element={<ShopPage/>}/><Route path="/account" element={<RequireAuth roles={['CUSTOMER']}><Navigate to="/profile" replace/></RequireAuth>}/><Route path="/orders" element={<RequireAuth roles={['CUSTOMER']}><Navigate to="/profile?tab=orders" replace/></RequireAuth>}/><Route path="/profile" element={<RequireAuth roles={['CUSTOMER']}><Profile/></RequireAuth>}/><Route path="/settings" element={<RequireAuth roles={settingsRoles}><AccountSettingsPage/></RequireAuth>}/><Route path="/ai" element={<RequireAuth roles={['CUSTOMER']}><AIPage/></RequireAuth>}/><Route path="/seller" element={<RequireAuth roles={['SELLER']}><SellerDashboard/></RequireAuth>}/><Route path="/driver" element={<RequireAuth roles={['DRIVER']}><DriverDashboard/></RequireAuth>}/><Route path="/admin" element={<RequireAuth roles={['ADMIN']}><AdminDashboard/></RequireAuth>}/><Route path="*" element={<RouteNotice/>}/></Routes></Suspense></Layout></BrowserRouter></StoreProvider>}
