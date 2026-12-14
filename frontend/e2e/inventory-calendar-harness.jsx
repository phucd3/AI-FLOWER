import {createRoot} from 'react-dom/client'
import {StoreProvider} from '../src/context/StoreContext'
import SellerAvailabilityCalendar from '../src/components/SellerAvailabilityCalendar'
import '../src/styles.css'
import '../src/premium-seller.css'
function Harness(){return <StoreProvider><main style={{maxWidth:760,margin:'0 auto',padding:12}}><h1>Lịch công suất TEST</h1><SellerAvailabilityCalendar variant={{id:7,daily_capacity:5,availability_type:'PRE_ORDER'}}/></main></StoreProvider>}
createRoot(document.getElementById('root')).render(<Harness/> )
