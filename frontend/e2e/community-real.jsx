import {useState} from 'react'
import {createRoot} from 'react-dom/client'
import {BrowserRouter} from 'react-router-dom'
import {StoreProvider,useStore} from '../src/context/StoreContext'
import ShopFollowButton from '../src/components/ShopFollowButton'
import VoucherCenter from '../src/pages/VoucherCenter'
import '../src/styles.css'
import '../src/commercial-ui.css'
function Journey(){const [shopId,setShopId]=useState(1);const {storefrontMode,storefrontModeStatus}=useStore();const enabled=storefrontModeStatus==='ready'&&storefrontMode?.community_enabled===true;return <div className="commercial-ui"><header className="container"><h2>Shop TEST</h2><button type="button" onClick={()=>setShopId(v=>v===1?2:1)}>Đổi Shop TEST</button><ShopFollowButton shopId={shopId} enabled={enabled}/></header><VoucherCenter enabled={enabled}/></div>}
createRoot(document.getElementById('root')).render(<BrowserRouter><StoreProvider><Journey/></StoreProvider></BrowserRouter>)
