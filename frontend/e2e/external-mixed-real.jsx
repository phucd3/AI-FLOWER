import {createRoot} from 'react-dom/client'
import {BrowserRouter,Routes,Route,Link} from 'react-router-dom'
import {StoreProvider,useStore} from '../src/context/StoreContext'
import FinanceConfirmation from '../src/components/FinanceConfirmation'
import VoucherWorkspace from '../src/components/VoucherWorkspace'
import Cart from '../src/pages/Cart'
import Checkout from '../src/pages/Checkout'
import OrderDetail from '../src/pages/OrderDetail'
import '../src/styles.css'
import '../src/premium.css'
import '../src/commercial-ui.css'
function ShippingIssuance() {
  const {user}=useStore()
  if (!user || !['ADMIN','SELLER'].includes(user.role)) return null
  return <main>{user.role==='ADMIN'&&<FinanceConfirmation/>}
    <VoucherWorkspace role={user.role} sellerShop={{id:1,name:'Shop TEST'}}/>
  </main>
}
createRoot(document.getElementById('root')).render(<BrowserRouter><StoreProvider><div className="commercial-ui"><Routes>
  <Route path="/e2e/external-mixed-real.html" element={new URLSearchParams(window.location.search).has('shipping-issuance') ? <ShippingIssuance/> : <Cart/>}/>
  <Route path="/checkout" element={<Checkout/>}/><Route path="/orders/:id/payment" element={<main><h1>Đơn TEST chờ thanh toán</h1><p>Không gọi provider, không chuyển tiền.</p><Link to="/cart">Về giỏ hàng</Link></main>}/>
  <Route path="/orders/:id" element={<OrderDetail/>}/>
  <Route path="*" element={<Cart/>}/>
</Routes></div></StoreProvider></BrowserRouter>)
