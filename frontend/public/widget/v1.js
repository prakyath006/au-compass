(() => {
  const script = document.currentScript
  if (!script) return
  const source = new URL(script.dataset.app || '/', script.src)
  const local = source.protocol === 'http:' && ['localhost', '127.0.0.1'].includes(source.hostname)
  if (!(source.protocol === 'https:' || local) || source.username || source.password) return
  source.search = ''
  source.hash = ''
  source.searchParams.set('embed', '1')
  if (script.dataset.api) source.searchParams.set('api', script.dataset.api)

  const mount = document.createElement('div')
  const container = mount.attachShadow({ mode: 'open' })
  const panel = document.createElement('div')
  Object.assign(panel.style, { position: 'fixed', right: '16px', bottom: '16px', zIndex: '1000', display: 'grid', justifyItems: 'end', gap: '8px' })
  const button = document.createElement('button')
  Object.assign(button.style, { color: 'white', background: '#312e81', border: '0', borderRadius: '8px', padding: '12px 16px', cursor: 'pointer' })
  button.type = 'button'
  button.textContent = script.dataset.label || 'Open AU Compass'
  button.setAttribute('aria-expanded', 'false')
  button.setAttribute('aria-controls', 'au-compass-widget-frame')
  const frame = document.createElement('iframe')
  frame.id = 'au-compass-widget-frame'
  frame.title = 'AU Compass conversational widget'
  frame.setAttribute('sandbox', 'allow-scripts allow-same-origin allow-forms')
  frame.setAttribute('allow', `microphone ${source.origin}`)
  frame.referrerPolicy = 'no-referrer'
  Object.assign(frame.style, { width: 'min(470px, calc(100vw - 32px))', height: 'min(530px, calc(100vh - 90px))', border: '1px solid #cbd5e1', borderRadius: '12px', background: 'white' })
  frame.hidden = true
  button.addEventListener('click', () => {
    if (frame.hidden) {
      if (!frame.hasAttribute('src')) frame.src = source.href
      frame.hidden = false
      button.textContent = 'Close AU Compass'
      button.setAttribute('aria-expanded', 'true')
    } else {
      frame.hidden = true
      button.textContent = script.dataset.label || 'Open AU Compass'
      button.setAttribute('aria-expanded', 'false')
      button.focus()
    }
  })
  panel.addEventListener('keydown', event => { if (event.key === 'Escape' && !frame.hidden) button.click() })
  panel.append(frame, button)
  container.append(panel)
  document.body.append(mount)
})()
