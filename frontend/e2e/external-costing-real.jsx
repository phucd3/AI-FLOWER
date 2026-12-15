import {createRoot} from 'react-dom/client'
import InventoryCosting from '../src/components/InventoryCosting'
import '../src/styles.css'
import '../src/premium.css'
import '../src/premium-seller.css'
import '../src/components/financialMIS.css'
import '../src/pages/sellerFinance.css'
import '../src/commercial-ui.css'
import '../src/admin-workflow.css'
// Shared report component, no replacement business API or local report state.
// Product creation forms are outside this report-only browser qualification.
createRoot(document.getElementById('root')).render(<main className="commercial-ui" style={{maxWidth:1100,margin:'24px auto',padding:12}}><InventoryCosting shopId={1} products={[]}/></main>)
