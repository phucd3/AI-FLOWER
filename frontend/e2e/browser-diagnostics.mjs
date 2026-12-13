// Diagnostic events only. Never retain headers, request/response bodies, DOM
// text, cookies, storage, query strings, or the fixture credentials.
import { writeFile } from 'node:fs/promises'
import { join } from 'node:path'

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
