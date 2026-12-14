import {useState} from 'react'
import {createRoot} from 'react-dom/client'
import {StoreProvider} from '../src/context/StoreContext'
import AdminAccounts from '../src/components/AdminAccounts'
import AdminOperationsInbox from '../src/components/AdminOperationsInbox'
import AccountNotifications from '../src/components/AccountNotifications'
import FinanceConfirmation from '../src/components/FinanceConfirmation'
import '../src/styles.css'
function Harness(){const [selected,setSelected]=useState(null);return <StoreProvider><FinanceConfirmation/><main className="commercial-ui"><h1>Quản trị TEST</h1><AdminAccounts selectedAccountId={selected}/><AccountNotifications/><AdminOperationsInbox onOrder={id=>{document.getElementById('action').textContent='ORDER:'+id}} onAccounts={id=>{setSelected(id);document.getElementById('action').textContent='ACCOUNT:'+id}} onIncident={id=>{document.getElementById('action').textContent='INCIDENT:'+id}}/><output id="action"/></main></StoreProvider>}
createRoot(document.getElementById('root')).render(<Harness/>)
