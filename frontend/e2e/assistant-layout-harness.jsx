import { createRoot } from 'react-dom/client'
import { BrowserRouter, Routes, Route } from 'react-router-dom'
import { StoreProvider } from '../src/context/StoreContext'
import AIChat from '../src/components/AIChat'
import '../src/styles.css'
import '../src/premium.css'

function Harness() {
  const full = new URLSearchParams(window.location.search).get('mode') === 'full'
  return <div className={`app commercial-ui ${full ? 'assistantApp' : ''}`}>
    <header><strong>AI FLOWER · TEST layout</strong><span>API và dữ liệu tổng hợp</span></header>
    <div className="routeView">{full ? <AIChat full standalone/> : <>
      <main className="page"><h1>Website TEST</h1><p>Floating assistant và trang đầy đủ dùng cùng component.</p></main>
      <AIChat/>
    </>}</div>
  </div>
}
createRoot(document.getElementById('root')).render(<StoreProvider><BrowserRouter>
  <Routes><Route path="*" element={<Harness/>}/></Routes>
</BrowserRouter></StoreProvider>)
