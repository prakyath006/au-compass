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
  Object.assign(panel.style, { position: 'fixed', right: '16px', bottom: 'max(16px, env(safe-area-inset-bottom))', zIndex: '1000', display: 'grid', justifyItems: 'end', gap: '10px' })
  const button = document.createElement('button')
  Object.assign(button.style, { color: 'white', background: '#39215a', border: '1px solid #815e99', borderRadius: '999px', padding: '11px 16px', minHeight: '48px', cursor: 'pointer', font: '650 14px system-ui, sans-serif', outlineOffset: '3px', boxShadow: '0 4px 15px #27173740', display: 'flex', gap: '8px', alignItems: 'center' })
  button.type = 'button'
  const mark = document.createElement('span')
  mark.textContent = '✦'
  mark.setAttribute('aria-hidden', 'true')
  mark.style.color = '#ffd1a6'
  const label = document.createElement('span')
  const openLabel = script.dataset.label || 'Open AU Compass'
  label.textContent = openLabel
  button.append(mark, label)
  button.setAttribute('aria-expanded', 'false')
  button.setAttribute('aria-controls', 'au-compass-widget-frame')
  const frame = document.createElement('iframe')
  frame.id = 'au-compass-widget-frame'
  frame.title = 'AU Compass conversational widget'
  frame.setAttribute('sandbox', 'allow-scripts allow-same-origin allow-forms')
  frame.setAttribute('allow', `microphone ${source.origin}`)
  frame.referrerPolicy = 'no-referrer'
  Object.assign(frame.style, { width: 'min(436px, calc(100vw - 32px))', height: 'min(660px, calc(100dvh - 94px - env(safe-area-inset-bottom)))', border: '1px solid #bda7d2', borderRadius: '16px', background: 'white', boxShadow: '0 12px 44px #2817383d' })
  frame.hidden = true
  function close() {
    frame.hidden = true
    label.textContent = openLabel
    button.setAttribute('aria-expanded', 'false')
    button.focus()
  }
  button.addEventListener('click', () => {
    if (frame.hidden) {
      if (!frame.hasAttribute('src')) frame.src = source.href
      frame.hidden = false
      label.textContent = 'Close AU Compass'
      button.setAttribute('aria-expanded', 'true')
    } else close()
  })
  panel.addEventListener('keydown', event => { if (event.key === 'Escape' && !frame.hidden) close() })
  window.addEventListener('message', event => {
    if (!frame.hidden && event.source === frame.contentWindow && event.origin === source.origin && event.data === 'au-compass:close') close()
  })
  button.style.gridRow = '2'
  frame.style.gridRow = '1'
  panel.append(button, frame)
  container.append(panel)
  document.body.append(mount)
})()
