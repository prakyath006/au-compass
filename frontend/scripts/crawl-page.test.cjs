const assert = require('node:assert/strict')
const http = require('node:http')
const { spawn } = require('node:child_process')
const path = require('node:path')
const { test } = require('node:test')

test('Chromium renders bounded scripts and stops before redirects and challenge pages', async () => {
  const requests = []
  const server = http.createServer((req, res) => {
    requests.push(req.url)
    if (req.url === '/page') {
      res.setHeader('Content-Type', 'text/html; charset=utf-8')
      res.end(`<h1 id="fact">Loading</h1><script src="/allowed.js"></script><img src="/unapproved">
        <iframe src="/outside-frame"></iframe><script>fetch('/unapproved-fetch'); window.open('/popup')</script>`)
    } else if (req.url === '/allowed.js') {
      res.setHeader('Content-Type', 'application/javascript')
      res.end("document.getElementById('fact').textContent = 'Rendered synthetic banking terms'")
    } else if (req.url === '/redirect') {
      res.writeHead(302, { Location: '/redirect-target' }).end()
    } else if (req.url === '/challenge') {
      res.writeHead(403, { 'cf-mitigated': 'challenge' }).end()
    } else if (req.url === '/challenge-markup') {
      res.writeHead(200, { 'Content-Type': 'text/html' }).end('<title>Just a moment</title>')
    } else if (req.url === '/terms.pdf') {
      res.writeHead(200, { 'Content-Type': 'application/pdf' }).end('%PDF-1.7\nsynthetic bytes\n')
    } else {
      res.writeHead(404).end()
    }
  })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  const origin = `http://127.0.0.1:${server.address().port}`
  const get = pathname => new Promise((resolve, reject) => {
    const child = spawn(process.execPath, [path.join(__dirname, 'crawl-page.cjs')])
    let json = ''
    child.stdout.setEncoding('utf8').on('data', chunk => { json += chunk })
    child.on('error', reject)
    child.on('close', code => {
      if (code) reject(new Error(json))
      else resolve(JSON.parse(json))
    })
    child.stdin.end(JSON.stringify({
      url: origin + pathname, host: '127.0.0.1', ip: '127.0.0.1', agent: 'AUCompassDiscovery',
      maximum: 65536, timeout_ms: 9000, spacing_ms: 10, remaining: 2,
      resources: [origin + '/allowed.js'], chrome: process.env.COMPASS_CHROMIUM_CHANNEL === 'chrome',
    }))
  })
  try {
    const rendered = await get('/page')
    assert.equal(rendered.status, 200)
    assert.match(Buffer.from(rendered.body, 'base64').toString(), /Rendered synthetic banking terms/)
    assert.equal(rendered.requests, 2)
    const redirected = await get('/redirect')
    assert.equal(redirected.status, 302)
    assert.equal(redirected.headers.location, '/redirect-target')
    const denied = await get('/challenge')
    assert.equal(denied.status, 403)
    assert.equal(denied.stop, true)
    assert.equal(denied.body, '')
    const masked = await get('/challenge-markup')
    assert.equal(masked.status, 403)
    assert.equal(masked.stop, true)
    const pdf = await get('/terms.pdf')
    assert.equal(pdf.status, 200)
    assert.equal(Buffer.from(pdf.body, 'base64').toString(), '%PDF-1.7\nsynthetic bytes\n')
    assert.deepEqual(requests, ['/page', '/allowed.js', '/redirect', '/challenge', '/challenge-markup', '/terms.pdf'])
  } finally {
    server.close()
  }
})
