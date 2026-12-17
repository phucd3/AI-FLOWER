import {createRoot} from 'react-dom/client'
import {BrowserRouter,Routes,Route,Link} from 'react-router-dom'
import {StoreProvider} from '../src/context/StoreContext'
import Cart from '../src/pages/Cart'
import Checkout from '../src/pages/Checkout'
import '../src/styles.css'
import '../src/premium.css'
import '../src/commercial-ui.css'
createRoot(document.getElementById('root')).render(<BrowserRouter><StoreProvider><div className="commercial-ui"><Routes>
  <Route path="/checkout" element={<Checkout/>}/><Route path="/orders/:id/payment" element={<main><h1>Đơn TEST chờ thanh toán</h1><p>Không gọi provider, không chuyển tiền.</p><Link to="/cart">Về giỏ hàng</Link></main>}/>
  <Route path="*" element={<Cart/>}/>
</Routes></div></StoreProvider></BrowserRouter>)
