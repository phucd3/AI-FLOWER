import {createRoot} from 'react-dom/client'
import ExternalShipment from '../src/components/ExternalShipment'
import AccountNotifications from '../src/components/AccountNotifications'
import {StoreProvider} from '../src/context/StoreContext'
import '../src/styles.css'
import '../src/premium.css'
import '../src/commercial-ui.css'
const role=new URLSearchParams(location.search).get('role')||'SELLER'
createRoot(document.getElementById('root')).render(<main className="commercial-ui" style={{maxWidth:850,margin:'24px auto',padding:12}}><h1>Kiện tổng hợp TEST</h1>{new URLSearchParams(location.search).has('inbox')?<StoreProvider><AccountNotifications/></StoreProvider>:<ExternalShipment parcelId={1} role={role} items={[{id:11,product_name:'Hộp hoa sáp TEST',variant_name:'Mẫu đỏ'}]}/>}</main>)
