/**
 * AI FLOWER E-COMMERCE DEMO — Main Entry
 * Self-contained React app. No backend. No auth. No database writes.
 */
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import EcommerceDemo from './pages/EcommerceDemo.jsx'
import './demoStyles.css'

createRoot(document.getElementById('ecommerce-demo-root')).render(
  <StrictMode>
    <EcommerceDemo />
  </StrictMode>
)
