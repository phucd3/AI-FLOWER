import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  server: {
    host: '0.0.0.0',
    port: 5173,
    strictPort: true,
    proxy: {
      '/api/v1': {
        target: process.env.E2E_API_TARGET || 'http://api:8000',
        changeOrigin: true,
      },
    },
  },
})
