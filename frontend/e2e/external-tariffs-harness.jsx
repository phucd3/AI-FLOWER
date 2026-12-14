import {createRoot} from 'react-dom/client'
import {StoreProvider} from '../src/context/StoreContext'
import SellerExternalTariffs from '../src/components/SellerExternalTariffs'
import '../src/styles.css'
import '../src/premium.css'
import '../src/premium-seller.css'
import '../src/commercial-ui.css'
createRoot(document.getElementById('root')).render(<StoreProvider><main className="commercial-ui sellerShell" style={{maxWidth:1080,margin:'auto',padding:12}}><h1>Biểu phí TEST</h1><SellerExternalTariffs shopId={1} products={[{id:1,name:'Hoa sáp TEST',variants:[{id:7,name:'Hộp quà 10 bông',is_active:true}]}]}/></main></StoreProvider>)
