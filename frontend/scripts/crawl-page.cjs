// Controlled, credential-free Chromium navigation for app.browser_crawl.
const fs = require('node:fs')
const { chromium } = require('playwright')

async function run(config) {
  let count = 0
  let result
  let stopped = false
  const deadline = Date.now() + config.timeout_ms
  const browser = await chromium.launch({
    ...(config.chrome ? { channel: 'chrome' } : {}),
    chromiumSandbox: true,
    timeout: config.timeout_ms,
    args: [
      `--host-resolver-rules=MAP ${config.host} ${config.ip.includes(':') ? `[${config.ip}]` : config.ip}, MAP * ~NOTFOUND`,
      '--proxy-server=direct://', '--disable-background-networking', '--dns-prefetch-disable',
      '--force-webrtc-ip-handling-policy=disable_non_proxied_udp',
    ],
  })
  try {
    const plain = await browser.newPage()
    const ordinaryAgent = await plain.evaluate(() => navigator.userAgent)
    await plain.close()
    const context = await browser.newContext({
      userAgent: `${ordinaryAgent} ${config.agent}`, acceptDownloads: false, serviceWorkers: 'block',
    })
    await context.routeWebSocket('**/*', socket => socket.close())
    const page = await context.newPage()
    await context.route('**/*', async route => {
      // Block popups, frames and unrelated requests even when they have a separate CDP target.
      const request = route.request()
      let mainFrame
      try { mainFrame = request.frame() === page.mainFrame() } catch { mainFrame = false }
      if (!mainFrame || request.method() !== 'GET' || (request.url() !== config.url
          && !(request.resourceType() === 'script' && config.resources.includes(request.url())))) {
        return route.abort()
      }
      return route.continue()
    })
    const cdp = await context.newCDPSession(page)
    const send = (method, params) => cdp.send(`Fetch.${method}`, params)
    const abort = requestId => send('failRequest', { requestId, errorReason: 'Aborted' })
    const challenge = /(?:<title>\s*(?:just a moment|attention required|access denied|request blocked|verify (?:you are|that you are) human)|_cf_chl_opt|\/cdn-cgi\/challenge-platform\/)/i
    const resources = new Set(config.resources)
    const seen = new Set()
    let lastStart = 0
    let bytes = 0

    async function readBody(requestId) {
      const { stream } = await send('takeResponseBodyAsStream', { requestId })
      const parts = []
      try {
        for (;;) {
          const chunk = await cdp.send('IO.read', { handle: stream, size: 32768 })
          const part = Buffer.from(chunk.data, chunk.base64Encoded ? 'base64' : 'utf8')
          bytes += part.length
          if (bytes > config.maximum || Date.now() >= deadline) throw new Error('size or time limit')
          parts.push(part)
          if (chunk.eof) return Buffer.concat(parts)
        }
      } finally {
        await cdp.send('IO.close', { handle: stream }).catch(() => {})
      }
    }

    cdp.on('Fetch.requestPaused', async event => {
      const { requestId, request, resourceType, responseStatusCode, responseHeaders = [] } = event
      const primary = request.url === config.url && resourceType === 'Document'
      try {
        if (responseStatusCode === undefined) {
          const script = resourceType === 'Script' && resources.has(request.url)
          if (stopped || request.method !== 'GET' || (!primary && !script) || seen.has(request.url)
              || count >= config.remaining || Date.now() >= deadline) return await abort(requestId)
          // Reserve before waiting so simultaneous script requests cannot share a slot.
          seen.add(request.url)
          const scheduled = Math.max(Date.now(), lastStart + config.spacing_ms)
          lastStart = scheduled
          if (scheduled >= deadline) return await abort(requestId)
          await new Promise(resolve => setTimeout(resolve, scheduled - Date.now()))
          if (stopped || count >= config.remaining || Date.now() >= deadline) return await abort(requestId)
          count += 1
          return await send('continueRequest', { requestId })
        }

        const headers = Object.fromEntries(responseHeaders.map(({ name, value }) => [name.toLowerCase(), value]))
        const status = responseStatusCode
        const media = (headers['content-type'] || '').split(';')[0].trim().toLowerCase()
        if ([401, 403, 407, 429, 451].includes(status) || headers['cf-mitigated']) {
          stopped = true
          result = { status: status === 200 ? 403 : status, headers, body: '' }
          return await abort(requestId)
        }
        if (status !== 200) {
          // Let the existing crawler evaluate each redirect before any navigation to its target.
          if (primary) result = { status, headers, body: '' }
          return await abort(requestId)
        }
        if (Number(headers['content-length']) > config.maximum - bytes) throw new Error('size limit')
        const body = await readBody(requestId)
        if (primary && media === 'text/html' && challenge.test(body.toString('utf8'))) {
          stopped = true
          result = { status: 403, headers: { ...headers, 'cf-mitigated': 'challenge-markup' }, body: '' }
          return await abort(requestId)
        }
        if (primary) {
          result = { status, headers, body: body.toString('base64') }
          if (media !== 'text/html') return await abort(requestId)
        }
        await send('fulfillRequest', {
          requestId, responseCode: status, body: body.toString('base64'),
          responseHeaders: responseHeaders.filter(({ name }) => !/^(content-length|content-encoding|transfer-encoding)$/i.test(name)),
        })
      } catch {
        stopped = true
        result = { error: 'Chromium response exceeded its navigation or byte boundary; canary stopped' }
        await abort(requestId).catch(() => {})
      }
    })
    await send('enable', { patterns: [{ requestStage: 'Request' }, { requestStage: 'Response' }] })
    let loaded = false
    await page.goto(config.url, { waitUntil: 'domcontentloaded', timeout: Math.max(1, deadline - Date.now()) })
      .then(() => { loaded = true }, () => {})
    if (result?.status === 200 && !stopped && result.headers['content-type']?.startsWith('text/html')) {
      if (!loaded || page.url() !== config.url || Date.now() >= deadline) {
        result = { error: 'Chromium did not complete the permitted document navigation' }
        stopped = true
      } else {
        await page.waitForTimeout(Math.max(0, Math.min(400, deadline - Date.now())))
        const html = await page.content()
        if (challenge.test(html)) {
          result = { status: 403, headers: { 'cf-mitigated': 'challenge-markup' }, body: '' }
          stopped = true
        } else if (Buffer.byteLength(html) <= config.maximum && !stopped && Date.now() < deadline) {
          result.body = Buffer.from(html).toString('base64')
        } else {
          result = { error: 'Rendered document exceeded approved capture limits' }
          stopped = true
        }
      }
    }
    if (result?.headers) {
      result.headers = Object.fromEntries(Object.entries(result.headers).filter(([key]) =>
        ['content-type', 'location', 'retry-after', 'cf-mitigated', 'date', 'server'].includes(key)))
    }
    return { ...(result || { error: 'Chromium did not receive a usable response' }), requests: count, stop: stopped || !result }
  } finally {
    await browser.close()
  }
}

run(JSON.parse(fs.readFileSync(0, 'utf8'))).then(value => {
  process.stdout.write(JSON.stringify(value))
}).catch(() => {
  process.stdout.write(JSON.stringify({ error: 'Chromium launch or navigation failed; canary stopped', requests: 0, stop: true }))
  process.exitCode = 1
})
