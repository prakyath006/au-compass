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
  Object.assign(button.style, { color: 'white', background: '#29163d', border: '1px solid #29163d', borderRadius: '8px', padding: '10px 13px', minHeight: '48px', cursor: 'pointer', font: '650 14px system-ui, sans-serif', outlineOffset: '3px', boxShadow: '0 4px 12px #27173730', display: 'flex', gap: '9px', alignItems: 'center' })
  button.type = 'button'
  const mark = document.createElement('span')
  mark.setAttribute('aria-hidden', 'true')
  Object.assign(mark.style, { display: 'grid', placeItems: 'center', width: '21px', height: '21px', borderRadius: '50%', border: '1px solid #f7d6ba' })
  const needle = document.createElement('span')
  Object.assign(needle.style, { width: '6px', height: '13px', clipPath: 'polygon(50% 0, 100% 50%, 50% 100%, 0 50%)', background: '#f58220', transform: 'rotate(39deg)' })
  mark.append(needle)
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
  Object.assign(frame.style, { width: 'min(452px, calc(100vw - 32px))', height: 'min(637px, calc(100dvh - 94px - env(safe-area-inset-bottom)))', border: '1px solid #b9aca1', borderRadius: '9px', background: 'white', boxShadow: '0 12px 34px #28173830' })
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
