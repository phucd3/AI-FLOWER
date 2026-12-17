// Diagnostic events only. Never retain headers, request/response bodies, DOM
// text, cookies, storage, query strings, or the fixture credentials.
import { writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { createHash } from 'node:crypto'

async function bounded(operation) {
  let timer
  try {
    return await Promise.race([operation, new Promise((_, reject) => {
      timer = setTimeout(() => reject(new Error('Diagnostic deadline exceeded')), 2000)
    })])
  } finally { clearTimeout(timer) }
}

export function observeBrowserStartup(page, secrets = []) {
  const credentials = secrets.filter(value => typeof value === 'string' && value.length > 0)
  const path = value => {
    try {
      const url = new URL(value)
      if (!['http:', 'https:'].includes(url.protocol)) return '[non-HTTP URL]'
      let result = url.pathname
      for (const credential of credentials) {
        result = result.replaceAll(credential, '[REDACTED]').replaceAll(encodeURIComponent(credential), '[REDACTED]')
      }
      return result.slice(0, 400)
    } catch { return '[invalid URL]' }
  }
  const clean = value => {
    let text = String(value ?? '')
    for (const credential of credentials) text = text.replaceAll(credential, '[REDACTED]')
    return text.replace(/\b(?:data|blob):[^\s"']+/gi, '[non-HTTP URL]')
      .replace(/https?:\/\/[^\s"']+/gi, value => path(value)).slice(0, 1500)
  }
  const events = []
  const add = event => { if (events.length < 200) events.push(event) }
  page.on('pageerror', error => add({ type: 'pageerror', name: clean(error.name), message: clean(error.message) }))
  page.on('crash', () => add({ type: 'crash' }))
  page.context?.().browser?.()?.on('disconnected', () => add({ type: 'browser-disconnected' }))
  page.on('requestfailed', request => add({ type: 'requestfailed', path: path(request.url()),
    resource: request.resourceType(), method: request.method(), error: clean(request.failure()?.errorText) }))
  page.on('response', response => {
    const request = response.request()
    if (!['document', 'script', 'stylesheet'].includes(request.resourceType()) && response.status() < 400) return
    const headers = response.headers()
    add({ type: 'response', path: path(response.url()), resource: request.resourceType(), status: response.status(),
      contentType: clean(headers['content-type']), contentEncoding: clean(headers['content-encoding']) })
  })
  return {
    events,
    async save(directory, filename) {
      if (!directory) return
      let dom
      try {
        dom = await bounded(page.evaluate(() => ({ readyState: document.readyState,
          rootChildren: document.getElementById('root')?.childElementCount ?? null,
          emailInputs: document.querySelectorAll('input[type=email]').length,
          scripts: [...document.scripts].map(script => {
            if (!script.src) return { type: script.type, path: '[inline]' }
            const url = new URL(script.src)
            return { type: script.type, path: ['http:', 'https:'].includes(url.protocol) ? url.pathname : '[non-HTTP URL]' }
          }) })))
      } catch (error) { dom = { unavailable: clean(error.name) } }
      if (Array.isArray(dom.scripts)) dom.scripts = dom.scripts.map(script => ({ type: clean(script.type),
        path: ['[inline]', '[non-HTTP URL]'].includes(script.path) ? script.path : path(new URL(script.path, page.url()).href) }))
      await bounded(writeFile(join(directory, filename), JSON.stringify({ at: new Date().toISOString(),
        path: path(page.url()), events, dom }, null, 2)))
    },
  }
}

const loginRoutes = new Set([
  '/login', '/api/v1/auth/me', '/api/v1/auth/social/providers',
  '/api/v1/products', '/api/v1/storefront-mode',
])

export function loginResource(raw, origin) {
  const url = new URL(raw)
  if (url.origin !== origin) return { kind: 'external' }
  if (loginRoutes.has(url.pathname)) return { kind: 'known', path: url.pathname }
  if (url.pathname.startsWith('/api/v1/')) return { kind: 'api' }
  const extension = /\.(css|js|mjs|json|woff2?|png|webp|svg|jpg|ico)$/i.exec(url.pathname)?.[1].toLowerCase()
  if (extension) return {
    kind: 'asset',
    extension,
    pathFingerprint: createHash('sha256').update(url.pathname).digest('hex').slice(0, 16),
  }
  return { kind: 'other' }
}

function consoleSignal(type, text) {
  if (/chunkloaderror|dynamically imported module|importing a module script/i.test(text)) return 'chunk_load'
  if (/content security policy|mixed content|cors policy/i.test(text)) return 'browser_policy'
  if (/syntaxerror|unexpected token/i.test(text)) return 'syntax'
  if (/typeerror/i.test(text)) return 'type'
  if (/referenceerror/i.test(text)) return 'reference'
  if (/failed to load resource|net::err_/i.test(text)) return 'resource_load'
  return type === 'error' || type === 'pageerror' ? 'other_error' : 'other_warning'
}

function finiteTiming(value) {
  return Number.isFinite(value) && value >= 0 ? Math.round(value) : null
}

export function observeLoginStartup(page, origin) {
  const start = performance.now()
  const requested = new WeakMap()
  const events = []
  let truncated = 0
  const elapsed = () => finiteTiming(performance.now() - start)
  const add = event => {
    if (events.length === 200) { truncated++; return }
    events.push({ atMs: elapsed(), ...event })
  }
  page.on('request', request => {
    const identity = { ...loginResource(request.url(), origin), resource: request.resourceType() }
    requested.set(request, { identity, startMs: elapsed(), status: null })
    add({ type: 'request', ...identity })
  })
  page.on('response', response => {
    const lookup = requested.get(response.request())
    if (!lookup) return
    lookup.status = response.status()
    const [contentType] = (response.headers()['content-type'] ?? '').toLowerCase().split(';')
    const mediaType = /^(?:text|application|font|image)\/(?:html|plain|css|javascript|x-javascript|json|woff2?|png|webp|svg\+xml|jpeg|x-icon)$/.test(contentType)
      ? contentType : null
    add({ type: 'response', ...lookup.identity, status: lookup.status, mediaType,
      timeToHeadersMs: elapsed() - lookup.startMs })
  })
  page.on('requestfinished', request => {
    const lookup = requested.get(request)
    if (!lookup) return
    add({ type: 'requestfinished', ...lookup.identity, status: lookup.status,
      elapsedFromRequestMs: elapsed() - lookup.startMs })
  })
  page.on('requestfailed', request => {
    const lookup = requested.get(request)
    if (!lookup) return
    const reason = /net::ERR_[A-Z0-9_]+/.exec(request.failure()?.errorText ?? '')?.[0]
    add({ type: 'requestfailed', ...lookup.identity, status: lookup.status,
      error: reason ?? 'REQUEST_FAILED', elapsedFromRequestMs: elapsed() - lookup.startMs })
  })
  page.on('console', message => {
    const type = message.type()
    if (type !== 'error' && type !== 'warning') return
    add({ type: 'console', level: type, signal: consoleSignal(type, message.text()) })
  })
  page.on('pageerror', error => add({ type: 'pageerror', signal: consoleSignal('pageerror', error.toString()) }))
  page.on('crash', () => add({ type: 'crash' }))
  return {
    events,
    denied(resource, method, reason) {
      add({ type: 'request_denied', ...loginResource(resource, origin), method, reason })
    },
    async read() {
      let dom
      try {
        dom = await bounded(page.evaluate(() => ({
          readyState: document.readyState,
          rootChildren: document.getElementById('root')?.childElementCount ?? null,
          reactManagedRoot: Boolean(Array.from(document.getElementById('root')?.children ?? [])
            .some(node => Object.keys(node).some(key => key.startsWith('__reactFiber$')))),
          form: { emails: document.querySelectorAll('input[type=email]').length,
            passwords: document.querySelectorAll('input[type=password]').length },
          entryScripts: Array.from(document.scripts).filter(script => Boolean(script.src)).length,
        })))
      } catch { dom = { unavailable: true } }
      return { observationMs: elapsed(), events, truncated, dom }
    },
  }
}
