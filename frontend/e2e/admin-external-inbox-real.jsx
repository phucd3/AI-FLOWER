import React from 'react'
import {createRoot} from 'react-dom/client'
import AdminOperationsInbox from '../src/components/AdminOperationsInbox'
import '../src/styles.css'
import '../src/commercial-ui.css'
import '../src/admin-workflow.css'
createRoot(document.getElementById('root')).render(<main className="commercial-ui" style={{maxWidth:1000,margin:"24px auto",padding:12}}><AdminOperationsInbox onIncident={()=>{throw new Error('External parcel cannot use internal Driver incident')}} onAccounts={()=>{}} onOrder={()=>{}}/></main>)
