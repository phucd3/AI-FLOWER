import {createRoot} from 'react-dom/client'
import {BrowserRouter} from 'react-router-dom'
import {StoreProvider,useStore} from '../src/context/StoreContext'
import VoucherWorkspace from '../src/components/VoucherWorkspace'
import '../src/styles.css'
import '../src/commercial-ui.css'
function Journey(){const {user}=useStore();return <main className="commercial-ui"><h1>Phát hành ưu đãi TEST</h1>{user&&<VoucherWorkspace key={user.id} role={user.role} sellerShop={user.role==='SELLER'?{id:1,name:'Shop TEST'}:null}/>}</main>}
createRoot(document.getElementById('root')).render(<BrowserRouter><StoreProvider><Journey/></StoreProvider></BrowserRouter>)
