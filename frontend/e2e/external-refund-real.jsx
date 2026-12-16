import {createRoot} from 'react-dom/client'
import {BrowserRouter} from 'react-router-dom'
import {StoreProvider} from '../src/context/StoreContext'
import {AdminSellerFinance} from '../src/pages/SellerFinance'
import ExternalClaimWorkspace from '../src/components/ExternalClaimWorkspace'
import FinanceConfirmation from '../src/components/FinanceConfirmation'
import '../src/styles.css'
import '../src/premium.css'
import '../src/commercial-ui.css'
import '../src/admin-workflow.css'
const parcelId=Number(new URLSearchParams(location.search).get('parcel'))
if(!Number.isSafeInteger(parcelId)||parcelId<=0)throw new Error('A genuine TEST parcel is required')
createRoot(document.getElementById('root')).render(<BrowserRouter><StoreProvider><main className="commercial-ui" style={{maxWidth:1100,margin:'24px auto',padding:12}}><FinanceConfirmation/><ExternalClaimWorkspace parcelId={parcelId} role="ADMIN"/><AdminSellerFinance/></main></StoreProvider></BrowserRouter>)
