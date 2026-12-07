// TEST-only diagnostics: never record request bodies, headers, cookies or tokens.
import { mkdir, writeFile } from 'node:fs/promises'
import { join } from 'node:path'

async function within(promise, fallback) {
  let deadline
  try {
    return await Promise.race([promise,
      new Promise(resolve => { deadline = setTimeout(() => resolve(fallback), 1000) })])
  } finally { clearTimeout(deadline) }
}

export function observeDemoMode(page, role, directory) {
  const modes = [], failures = [], pageErrors = []
  const pending = new Set()
  const paths = new Set(['/api/v1/storefront-mode', '/api/v1/auth/me', '/api/v1/products',
    '/api/v1/orders', '/api/v1/seller/shop', '/api/v1/drivers/jobs', '/api/v1/admin/summary'])
  const onResponse = response => {
    if (new URL(response.url()).pathname !== '/api/v1/storefront-mode') return
    if (modes.length >= 16) return
    const row = { status: response.status(), demo_read_only: null }
    modes.push(row)
    const task = (async () => {
      let value
      try { value = await response.json() } catch { value = null }
      row.demo_read_only = typeof value?.demo_read_only === 'boolean' ? value.demo_read_only : null
    })()
    pending.add(task)
    task.finally(() => pending.delete(task)).catch(() => {})
  }
  const onFailed = request => {
    const path = new URL(request.url()).pathname
    if (!paths.has(path) || failures.length >= 16) return
    const code = request.failure()?.errorText
    failures.push({ path, method: request.method(),
      category: /^net::ERR_[A-Z_]+$/.test(code || '') ? code : 'UNKNOWN_TRANSPORT_ERROR' })
  }
  const onError = () => { if (pageErrors.length < 16) pageErrors.push('PAGE_ERROR') }
  page.on('response', onResponse)
  page.on('requestfailed', onFailed)
  page.on('pageerror', onError)
  return {
    async expect(phase) {
      try {
        await page.getByRole('status').filter({ hasText: 'Chế độ trình diễn' }).waitFor()
      } catch (error) {
        await within(Promise.allSettled([...pending]))
        const dom = await within(page.evaluate(() => ({
          path: location.pathname, ready: document.readyState,
          demoNodes: [...document.querySelectorAll('.commercialTermsNotice')]
            .filter(el => el.textContent.includes('Chế độ trình diễn')).map(el => {
              const box = el.getBoundingClientRect(), css = getComputedStyle(el)
              return { role: el.getAttribute('role'), width: box.width, height: box.height,
                display: css.display, visibility: css.visibility,
                hiddenAncestor: !!el.closest('[hidden], [aria-hidden="true"], [inert]') }
            }),
          dialogs: document.querySelectorAll('[role="dialog"]').length,
        })), { category: 'DOCUMENT_PROBE_TIMEOUT' }).catch(() => ({ category: 'DOCUMENT_UNAVAILABLE' }))
        const proof = { scope: 'TEST_DIAGNOSTIC_ONLY_NOT_PASS', role, phase,
          modes, failures, pageErrors, dom }
        console.error('DEMO_MODE_DIAGNOSTIC ' + JSON.stringify(proof))
        if (directory) {
          try {
            await mkdir(directory, { recursive: true })
            const name = `demo-mode-${role}-${phase}`
            await writeFile(join(directory, name + '.json'), JSON.stringify(proof, null, 2) + '\n')
            await page.screenshot({ path: join(directory, name + '.png'), timeout: 5000 })
          } catch { console.error('DEMO_DIAGNOSTIC_STORAGE_FAILURE') }
        }
        throw error
      }
    },
    dispose() {
      page.off('response', onResponse)
      page.off('requestfailed', onFailed)
      page.off('pageerror', onError)
    },
  }
}
