import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const frontendRoot = fileURLToPath(new URL('.', import.meta.url))

export default defineConfig({
  plugins: [react()],
  define: {
    // Ensure both laptop and mobile browser use relative path for API calls
    'import.meta.env.VITE_API_BASE': JSON.stringify('/api/v1'),
  },
  server: {
    host: '0.0.0.0',
    port: 5173,
    strictPort: true,
    proxy: {
      '/api/v1': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
        bypass(req, res) {
          const method = (req.method || 'GET').toUpperCase()
          const rawUrl = req.url || ''
          const pathname = rawUrl.split('?')[0]

          // 1. Block all write operations
          if (['POST', 'PUT', 'PATCH', 'DELETE'].includes(method)) {
            res.statusCode = 403
            res.setHeader('Content-Type', 'application/json')
            res.end(JSON.stringify({
              detail: 'Forbidden: Write operations are disabled in LAN Demo mode.',
              code: 'LAN_DEMO_WRITE_BLOCKED',
            }))
            return false
          }

          // 2. Block sensitive endpoints (OTP, auth, accounts)
          if (pathname.includes('/auth/demo/otp') || pathname.includes('/demo/otp')) {
            res.statusCode = 404
            res.setHeader('Content-Type', 'application/json')
            res.end(JSON.stringify({ detail: 'Not Found' }))
            return false
          }

          // 3. Block mutations / admin / seller / cart / order / AI / documentation
          if (
            pathname.includes('/auth/') ||
            pathname === '/api/v1/auth' ||
            pathname.includes('/seller/shop') || // Hidden write on GET
            pathname.includes('/seller/') ||
            pathname.includes('/admin/') ||
            pathname.includes('/cart') ||
            pathname.includes('/orders') ||
            pathname.includes('/drivers/') ||
            pathname.includes('/conversations/') ||
            pathname.includes('/customer/') ||
            pathname.includes('/wishlist') ||
            pathname.includes('/vouchers') ||
            pathname.includes('/ai/') ||
            pathname.includes('/docs') ||
            pathname.includes('/redoc') ||
            pathname.includes('/openapi.json')
          ) {
            res.statusCode = 403
            res.setHeader('Content-Type', 'application/json')
            res.end(JSON.stringify({
              detail: 'Forbidden: Endpoint not permitted in LAN Demo mode.',
              code: 'LAN_DEMO_ENDPOINT_BLOCKED',
            }))
            return false
          }

          // 4. Strict allowlist for read-only showcase
          const isAllowed =
            pathname === '/api/v1/shops' ||
            pathname.startsWith('/api/v1/shops/') ||
            pathname === '/api/v1/products' ||
            pathname.startsWith('/api/v1/products/')

          if (!isAllowed) {
            res.statusCode = 403
            res.setHeader('Content-Type', 'application/json')
            res.end(JSON.stringify({
              detail: 'Forbidden: Endpoint not in LAN Demo allowlist.',
              code: 'LAN_DEMO_NOT_IN_ALLOWLIST',
            }))
            return false
          }

          // Allowed read-only request: let Vite proxy forward to Backend
          return undefined
        },
      },
      '/media': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
        bypass(req, res) {
          const method = (req.method || 'GET').toUpperCase()
          if (method !== 'GET' && method !== 'HEAD') {
            res.statusCode = 403
            res.setHeader('Content-Type', 'application/json')
            res.end(JSON.stringify({ detail: 'Forbidden' }))
            return false
          }
          return undefined
        },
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
