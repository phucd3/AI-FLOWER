import { mkdir, writeFile } from 'node:fs/promises'
import { lookup } from 'node:dns/promises'
import { dirname, resolve, sep } from 'node:path'
import { fileURLToPath } from 'node:url'
import { parseArgs } from 'node:util'
import { chromium } from 'playwright'
import { loginResource, observeLoginStartup } from './browser-diagnostics.mjs'

const { values } = parseArgs({ options: {
  url: { type: 'string' }, out: { type: 'string' }, attempts: { type: 'string', default: '1' },
  browser: { type: 'string', default: 'chrome' }, 'confirmed-isolated-test': { type: 'boolean' },
} })
if (!values['confirmed-isolated-test'] || !values.url || !values.out) {
  throw new Error('Provide --confirmed-isolated-test --url <loopback TEST /login> --out <new JSON in output/marketplace-upgrade>.')
}
const url = new URL(values.url)
if (!['http:', 'https:'].includes(url.protocol) ||
    !['127.0.0.1', '[::1]', 'localhost'].includes(url.hostname) ||
    !url.port || Number(url.port) < 1024 || url.pathname !== '/login' ||
    url.search || url.hash || url.username || url.password) {
  throw new Error('Use an explicit loopback TEST port and the /login path. Production, Academic and remote origins are out of scope.')
}
if (url.hostname === 'localhost') {
  const addresses = await lookup('localhost', { all: true })
  if (!addresses.length || !addresses.every(({ address }) => address === '127.0.0.1' || address === '::1')) {
    throw new Error('localhost must resolve only to loopback addresses.')
  }
}
const attempts = Number(values.attempts)
if (!Number.isInteger(attempts) || attempts < 1 || attempts > 5) throw new Error('Select 1 to 5 cold observations.')
if (!['chromium', 'chrome', 'msedge'].includes(values.browser)) throw new Error('Select chromium, chrome or msedge.')
const output = resolve(values.out)
const evidenceRoot = resolve(dirname(fileURLToPath(import.meta.url)), '../../output/marketplace-upgrade')
if (!output.startsWith(evidenceRoot + sep) || !output.endsWith('.json')) {
  throw new Error('Write the trace to a new JSON file under output/marketplace-upgrade.')
}
await mkdir(dirname(output), { recursive: true })

const observations = []
let browser
try {
  browser = await chromium.launch(values.browser === 'chromium' ? {} : { channel: values.browser })
  for (let attempt = 1; attempt <= attempts; attempt++) {
    const context = await browser.newContext({ serviceWorkers: 'block' })
    const page = await context.newPage()
    const observer = observeLoginStartup(page, url.origin)
    try {
      await context.routeWebSocket('**/*', socket => socket.close())
      await context.route('**/*', async route => {
        const request = route.request()
        const resource = loginResource(request.url(), url.origin)
        const method = request.method()
        if (!['GET', 'HEAD'].includes(method) || !['known', 'asset'].includes(resource.kind)) {
          observer.denied(request.url(), ['GET', 'HEAD'].includes(method) ? method : 'OTHER', 'outside_read_only_trace')
          return route.abort('blockedbyclient')
        }
        try {
          const response = await route.fetch({
            maxRedirects: 0, maxRetries: 0, timeout: 6000,
            headers: { Accept: request.headers()['accept'] ?? '*/*' },
          })
          if (response.status() >= 300 && response.status() < 400) {
            observer.denied(request.url(), method, 'redirect_blocked')
            return route.fulfill({ status: 424, body: '' })
          }
          const headers = response.headers()
          delete headers['set-cookie']
          await route.fulfill({ response, headers })
        } catch {
          await route.abort('failed').catch(() => {})
        }
      })
      page.on('dialog', dialog => dialog.dismiss().catch(() => {}))
      let responseStatus = null
      let navigation = 'completed'
      try {
        responseStatus = (await page.goto(url.href, { waitUntil: 'domcontentloaded', timeout: 10000 }))?.status() ?? null
      } catch { navigation = 'failed_or_timeout' }
      const visible = await page.waitForFunction(() => {
        const isVisible = input => input?.checkVisibility({ opacityProperty: true, visibilityProperty: true })
        return isVisible(document.querySelector('input[type=email]')) &&
          isVisible(document.querySelector('input[type=password]'))
      }, null, { timeout: 6000 }).then(() => true, () => false)
      observations.push({ attempt, responseStatus, navigation, loginFormVisible: visible, ...await observer.read() })
    } finally { await context.close() }
  }
} finally {
  await browser?.close()
  const status = observations.length !== attempts ? 'TRACE_INCOMPLETE'
    : observations.every(item => item.loginFormVisible) ? 'FORM_VISIBLE_IN_SAMPLE' : 'FORM_NOT_VISIBLE_OBSERVED'
  const report = { status, capturedAt: new Date().toISOString(), browser: browser?.version() ?? null,
    scope: 'Credential-free loopback TEST read probe. Console categories and numeric request timings only.',
    observations }
  await writeFile(output, JSON.stringify(report, null, 2) + '\n', { encoding: 'utf8', flag: 'wx' })
  console.log(status)
  if (status !== 'FORM_VISIBLE_IN_SAMPLE') process.exitCode = 1
}
