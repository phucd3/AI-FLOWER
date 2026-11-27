import React from 'react'
import { createRoot } from 'react-dom/client'
import { MemoryRouter } from 'react-router-dom'
import AIChat from '../components/AIChat'
import { StoreProvider } from '../context/StoreContext'
import '../styles.css'

createRoot(document.getElementById('root')).render(
  <MemoryRouter initialEntries={['/ai']}>
    <StoreProvider>
      <AIChat full />
    </StoreProvider>
  </MemoryRouter>,
)
