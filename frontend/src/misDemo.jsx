import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import MISDemoDashboard from './pages/MISDemoDashboard'
import './styles.css'

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <MISDemoDashboard />
  </StrictMode>,
)
