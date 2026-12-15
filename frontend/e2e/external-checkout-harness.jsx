import {createRoot} from 'react-dom/client'
import {BrowserRouter,Routes,Route} from 'react-router-dom'
import {StoreProvider} from '../src/context/StoreContext'
import Checkout from '../src/pages/Checkout'
import Cart from '../src/pages/Cart'
import '../src/styles.css'
import '../src/premium.css'
import '../src/commercial-ui.css'
createRoot(document.getElementById('root')).render(<BrowserRouter><StoreProvider><div className="commercial-ui"><Routes><Route path="/cart" element={<Cart/>}/><Route path="/orders/42/payment" element={<h1>Đơn TEST chờ thanh toán · chưa gọi provider</h1>}/><Route path="*" element={<Checkout/>}/></Routes></div></StoreProvider></BrowserRouter>)
