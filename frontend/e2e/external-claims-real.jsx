import {createRoot} from 'react-dom/client'
import ExternalShipment from '../src/components/ExternalShipment'
import ExternalClaimWorkspace from '../src/components/ExternalClaimWorkspace'
import FinanceConfirmation from '../src/components/FinanceConfirmation'
import '../src/styles.css'
import '../src/premium.css'
import '../src/commercial-ui.css'
import '../src/admin-workflow.css'
import '../src/pages/sellerFinance.css'
const query=new URLSearchParams(location.search),role=query.get('role'),parcelId=Number(query.get('parcel'))
createRoot(document.getElementById('root')).render(<main className="commercial-ui" style={{maxWidth:900,margin:'24px auto',padding:12}}><h1>Giao nhận TEST · {role}</h1><FinanceConfirmation/>{role!=='ADMIN'&&<ExternalShipment parcelId={parcelId} role={role}/>}<ExternalClaimWorkspace parcelId={parcelId} role={role}/></main>)
