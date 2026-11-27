import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const frontendRoot = fileURLToPath(new URL('.', import.meta.url))

export default defineConfig({
  plugins: [react()],
  server: {
    host: '127.0.0.1',
    port: 5173,
    strictPort: true,
    proxy: {
      '/api/v1': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
        ws: true,
        bypass(req, res) {
          // Protect /auth/demo/otp: block proxying this sensitive endpoint
          // so requests via Vite cannot spoof the backend loopback guard.
          if (req.url && (req.url.includes('/auth/demo/otp') || req.url.includes('/demo/otp'))) {
            res.statusCode = 404
            res.setHeader('Content-Type', 'application/json')
            res.end(JSON.stringify({ detail: 'Not Found' }))
            return false
          }
        },
      },
      '/media': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
  build: {
    rollupOptions: {
      input: {
        storefront: resolve(frontendRoot, 'index.html'),
        misDemo: resolve(frontendRoot, 'mis-demo.html'),
      },
    },
  },
})
