import React from 'react'
import { createRoot } from 'react-dom/client'
import App from './App'
import './styles.css'
import './premium.css'
import './premium-customer.css'
import './premium-admin.css'
import './premium-seller.css'
import './premium-driver.css'
import './commercial-ui.css'
import './checkbox.css'
import './storefront-uat.css'

class ErrorBoundary extends React.Component {
  constructor(props){ super(props); this.state={error:null} }
  static getDerivedStateFromError(error){ return {error} }
  render(){
    if(this.state.error){
      return <div style={{fontFamily:'Segoe UI,Arial,sans-serif',padding:'40px',maxWidth:'900px',margin:'0 auto',color:'#292624'}}>
        <h1 style={{marginBottom:'8px'}}>AI FLOWER chưa thể hiển thị</h1>
        <p style={{color:'#756c66'}}>Vui lòng tải lại trang để tiếp tục.</p>
        <button onClick={()=>location.reload()} style={{background:'#9d5c65',color:'#fff',border:0,borderRadius:'10px',padding:'10px 16px',cursor:'pointer'}}>Tải lại</button>
      </div>
    }
    return this.props.children
  }
}

createRoot(document.getElementById('root')).render(<React.StrictMode><ErrorBoundary><App/></ErrorBoundary></React.StrictMode>)
