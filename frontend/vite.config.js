import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const frontendRoot = fileURLToPath(new URL('.', import.meta.url))
const commercial = process.env.VITE_COMMERCIAL_LIVE === 'true'

export default defineConfig({
  plugins: [react()],
  server: {
    host: 'localhost',
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
        configure: (proxy) => {
          proxy.on('error', (err, _req, _res) => {
            // suppress unhandled ECONNRESET
          })
        },
      },
      '/media': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
        configure: (proxy) => {
          proxy.on('error', (err, _req, _res) => {
            // suppress unhandled ECONNRESET
          })
        },
      },
    },
  },
  build: {
    rollupOptions: {
      input: {
        storefront: resolve(frontendRoot, 'index.html'),
        ...(!commercial && {
          misDemo: resolve(frontendRoot, 'mis-demo.html'),
          ecommerceDemo: resolve(frontendRoot, 'ecommerce-demo.html'),
        }),
      },
    },
  },
})
