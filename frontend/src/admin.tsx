import { useEffect, useRef, useState } from 'react'
import { Brand } from './brand'

type Release = { release_id: string; state: string; scenario: string; created_at: string; checks: { name: string; passed: boolean }[] }
type Item = { release_id: string; id: string; product: string; kind: string; approval: string; locator: string; definition: unknown; excerpt: string; source_url: string; source_version: string }
type AuditEvent = { id: number; action: string; actor: string; target: string; created_at: string }
type Change = { url: string; kind: string; fields: string[] }
type Status = {
  active: string | null; last_success: string | null; database: string; provider: string; releases: Release[];
  corpus: 'local' | 'approved'; role: string; worker_last_poll: string | null;
  inventory: { canonical_url: string; fetched_at: string; quarantined: boolean; stale: boolean; authority?: string }[];
  jobs: { id: string; scenario: string; state: string; created_at: string; finished_at: string | null; trigger: string; impact: { changes?: Change[]; affected?: unknown[] } }[];
  review_items: Item[]; attempts: { canonical_url: string; status: string; reason: string | null; checked_at: string; request_count: number }[];
  coverage: { status: string; count: number }[]; audit: AuditEvent[];
  quarantine: { version_id: number; reason: string; recorded_at: string }[];
}

const label = (value: string) => value.replaceAll('_', ' ')
const date = (value?: string | null, fallback = 'Unavailable') => value ? new Date(value).toLocaleString() : fallback
const tones: Record<string, string> = {
  active: 'good', complete: 'good', ready: 'good', pass: 'good', approved: 'good', current: 'good', indexed: 'good',
  pending: 'warn', pending_approval: 'warn', stale: 'warn', queued: 'warn', material: 'warn',
  quarantined: 'bad', rejected: 'bad', fail: 'bad', failed: 'bad', removed: 'bad',
}
function State({ value, text = label(value) }: { value: string; text?: string }) {
  return <span className={`tag state-tag tone-${tones[value] ?? 'neutral'}`}>{text}</span>
}

function Audit({ events }: { events: AuditEvent[] }) {
  return events.length ? <ol className="operation-list">{events.map(event => <li key={event.id}>
    <strong>{label(event.action)}</strong> · {event.actor}<small>{event.target} · {date(event.created_at)}</small>
  </li>)}</ol> : <p className="muted">No events in this view.</p>
}

export function Admin() {
  const [entry, setEntry] = useState('')
  const [token, setToken] = useState('')
  const [status, setStatus] = useState<Status | null>(null)
  const [scenario, setScenario] = useState('baseline')
  const [rationale, setRationale] = useState('')
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const credentialRef = useRef('')
  const permits = (role: string) => status?.role === 'local-admin' || status?.role === role

  async function request(path: string, body?: object, credential = token) {
    const response = await fetch(`/api/v1/admin${path}`, {
      method: body ? 'POST' : 'GET', headers: { Authorization: `Bearer ${credential}`, 'Content-Type': 'application/json' },
      body: body ? JSON.stringify(body) : undefined, signal: AbortSignal.timeout(8000),
    })
    const data = await response.json()
    if (!response.ok) throw new Error(data.error?.message ?? 'The operation could not be completed.')
    return data
  }

  useEffect(() => {
    if (!token) return
    const timer = window.setInterval(() => {
      void request('/status', undefined, token).then(data => {
        if (credentialRef.current === token) setStatus(data)
      }).catch(() => {
        if (credentialRef.current === token) setMessage('Could not refresh operations data.')
      })
    }, 2500)
    return () => window.clearInterval(timer)
  }, [token])

  async function signIn() {
    try {
      setStatus(await request('/status', undefined, entry))
      credentialRef.current = entry
      setToken(entry)
      setEntry('')
      setMessage('')
    } catch (error) { setMessage(error instanceof Error ? error.message : 'Sign-in failed.') }
  }

  function signOut() {
    credentialRef.current = ''
    setToken('')
    setStatus(null)
    setRationale('')
    setMessage('')
    setBusy(false)
  }

  async function action(path: string, body: object = {}) {
    setBusy(true)
    try {
      await request(path, body)
      const updated = await request('/status')
      if (credentialRef.current === token) {
        setStatus(updated)
        setMessage('Action recorded.')
      }
    } catch (error) {
      if (credentialRef.current === token) setMessage(error instanceof Error ? error.message : 'Action failed.')
    } finally {
      if (credentialRef.current === token) setBusy(false)
    }
  }

  const pending = status?.review_items.filter(item => item.approval === 'pending' &&
    status.releases.some(release => release.release_id === item.release_id && release.state === 'pending_approval')) ?? []
  const transitions = status?.audit.filter(event => event.action === 'activated' || event.action === 'rolled_back') ?? []

  return <main className="operations">
    <header className="app-header"><div className="header-inner">
      <Brand />
      <div className="header-actions">
        <a className="header-link" href="/">Customer experience</a>
        {token && <button type="button" className="header-link" onClick={signOut}>Sign out</button>}
      </div>
    </div></header>
    <div className="operations-body">
      <div className="operations-title">
        <div><h1>Knowledge operations</h1><p>Monitor sources, review rule changes, and manage releases.</p></div>
        {status && <div className="ops-badges"><span className="tag">{status.corpus === 'approved' ? 'Approved inventory' : 'Synthetic inventory'}</span><span className="tag">Role · {label(status.role)}</span></div>}
      </div>
      {!token && <form className="ops-card sign-in" onSubmit={event => { event.preventDefault(); void signIn() }}>
        <h2>Operator sign-in</h2>
        <label>Administrator token <input required type="password" autoComplete="off" value={entry} onChange={event => setEntry(event.target.value)} /></label>
        <button className="primary-button" type="submit" disabled={!entry.trim()}>Sign in</button>
      </form>}
      {message && <p role="status" className="operations-message">{message}</p>}
      {status && <>
        <nav className="ops-nav" aria-label="Operations sections"><a href="#operations-overview">Overview</a><a href="#operations-releases">Releases</a><a href="#operations-refresh">Refresh</a><a href="#operations-sources">Sources and audit</a></nav>
        <section id="operations-overview" className="ops-overview" aria-label="System status">
          <article className="ops-card active-release">
            <h2>Active knowledge release</h2>
            {status.active ? <details className="disclosure"><summary><code className="inline-release">{status.active.slice(0, 18)}…</code> · Full release ID</summary><code>{status.active}</code></details>
              : <p className="muted">Unavailable</p>}
            <div className="ops-badges"><State value={status.database} text={`Database ${status.database}`} /><span className="tag">Provider · {status.provider}</span></div>
          </article>
          <article className="ops-card"><h2>Refresh health</h2>
            <dl className="ops-facts"><dt>Last successful refresh</dt><dd>{date(status.last_success, 'Pending')}</dd><dt>Worker last polled</dt><dd>{date(status.worker_last_poll)}</dd></dl>
          </article>
          <article className="ops-card"><h2>Review and coverage</h2>
            <dl className="ops-totals"><div><dt>Active-release sources shown</dt><dd>{status.inventory.length}</dd></div><div><dt>Pending rules shown</dt><dd>{pending.length}</dd></div><div><dt>Quarantined versions shown</dt><dd>{status.quarantine.length}</dd></div></dl>
          </article>
        </section>
        <section className="ops-card lifecycle" aria-labelledby="lifecycle-heading">
          <h2 id="lifecycle-heading">Knowledge CI/CD lifecycle</h2>
          <ol>{['Detect', 'Analyse', 'Compile', 'Validate', 'Approve', 'Publish'].map((step, index) => <li key={step}><span aria-hidden="true">{index + 1}</span>{step}</li>)}</ol>
        </section>
        <div className="operations-grid">
          <section id="operations-releases" className="ops-card">
            <div className="ops-section-head"><div><h2>Candidate releases</h2><p className="muted">Release history and regression validation</p></div><span className="count">{status.releases.length}</span></div>
            {permits('review') && <label className="ops-field">Review rationale <input value={rationale} onChange={event => setRationale(event.target.value)} maxLength={300} /></label>}
            {status.releases.length === 0 && <p className="muted">No releases are recorded.</p>}
            {status.releases.map(release => <article key={release.release_id} className="ops-record">
              <h3 className="record-head">{label(release.scenario)} <State value={release.state} text={`· ${label(release.state)}`} /></h3>
              <p className="record-meta">{date(release.created_at)} <code>{release.release_id}</code></p>
              {release.checks.length > 0 && <details className="disclosure"><summary>Regression checks · {release.checks.filter(check => check.passed).length}/{release.checks.length} passed</summary><ul className="operation-list">{release.checks.map(check => <li key={check.name}><State value={check.passed ? 'pass' : 'fail'} /> {check.name}</li>)}</ul></details>}
              {status.review_items.filter(item => item.release_id === release.release_id).map(item => <div className="review-item" key={item.id}>
                <div className="record-head"><h4 className="product-name">{item.product} · {label(item.kind)}</h4><State value={item.approval} /></div>
                <details className="disclosure"><summary>{item.locator}</summary><blockquote>{item.excerpt}</blockquote><p className="record-meta">{item.source_url} · {item.source_version}</p><pre>{JSON.stringify(item.definition, null, 2)}</pre></details>
                {permits('review') && item.approval === 'pending' && release.state === 'pending_approval' && <div className="ops-actions">{['approved', 'rejected'].map(decision => <button key={decision} type="button" className={decision === 'approved' ? 'primary-button' : 'secondary-button'} disabled={!rationale.trim() || busy} onClick={() => action(`/releases/${release.release_id}/review`, { item_id: item.id, decision, rationale })}>{decision === 'approved' ? 'Approve rule' : 'Reject rule'}</button>)}</div>}
              </div>)}
              {permits('publish') && release.state === 'pending_approval' && <button type="button" className="primary-button" disabled={busy} onClick={() => action(`/releases/${release.release_id}/activate`)}>Activate release</button>}
              {permits('publish') && release.state === 'superseded' && <button type="button" className="secondary-button" disabled={busy} onClick={() => action(`/releases/${release.release_id}/rollback`)}>Attempt safe rollback</button>}
            </article>)}
          </section>
          <section id="operations-refresh" className="ops-card">
            <h2>Refresh coverage and impact</h2><p className="muted">Source attempts and recent policy changes</p>
            {permits('refresh') && <div className="ops-actions">{status.corpus === 'local' && <label>Synthetic scenario <select value={scenario} onChange={event => setScenario(event.target.value)}>
              {['original', 'baseline', 'updated', 'formatting', 'invalid', 'temporary', 'timeout', 'removed'].map(option => <option key={option}>{option}</option>)}
            </select></label>}
            <button type="button" className="primary-button" disabled={busy} onClick={() => action('/refresh', { scenario: status.corpus === 'approved' ? 'inventory' : scenario })}>Queue refresh</button></div>}
            {status.coverage.length > 0 && <dl className="coverage">{status.coverage.map(entry => <div key={entry.status}><dt>{label(entry.status)}</dt><dd>{entry.count}</dd></div>)}</dl>}
            {status.jobs.length === 0 && <p className="muted">No refresh jobs are recorded.</p>}
            {status.jobs.map(job => <details className="disclosure" key={job.id}>
              <summary>{job.scenario} · {job.state} · {job.impact?.changes?.length ?? 0} changes · {job.impact?.affected?.length ?? 0} impacted items</summary>
              <p className="record-meta">{date(job.finished_at ?? job.created_at)} · {job.trigger}</p>
              {job.impact?.changes?.map((change, index) => <p className="policy-change" key={index}><State value={change.kind} /> <span>{change.url}<small>{change.fields.join(', ')}</small></span></p>)}
              <pre>{JSON.stringify(job.impact, null, 2)}</pre>
            </details>)}
            <details className="disclosure"><summary>Latest source attempts</summary>
              {status.attempts.length === 0 && <p className="muted">No source attempts are recorded.</p>}
              <ul className="operation-list">{status.attempts.map((attempt, index) => <li key={index}><State value={attempt.status} /> {attempt.canonical_url}<small>{attempt.reason && `${attempt.reason} · `}{attempt.request_count} requests · {date(attempt.checked_at)}</small></li>)}</ul>
            </details>
          </section>
        </div>
        <section id="operations-sources" className="ops-card">
          <h2>Source inventory and audit</h2><p className="muted">The operations endpoint returns a bounded view of sources and recent activity.</p>
          <details className="disclosure"><summary>Source inventory · {status.inventory.length}</summary>
            {status.inventory.length === 0 && <p className="muted">No active-release sources are recorded.</p>}
            <ul className="operation-list">{status.inventory.map(source => <li key={source.canonical_url}><State value={source.quarantined ? 'quarantined' : source.stale ? 'stale' : 'current'} /> {source.canonical_url}<small>Fetched {date(source.fetched_at)}{source.authority && ` · ${source.authority}`}</small></li>)}</ul>
          </details>
          <details className="disclosure"><summary>Quarantined knowledge · {status.quarantine.length}</summary>
            {status.quarantine.length === 0 && <p className="muted">No quarantined versions in this view.</p>}
            <ul className="operation-list">{status.quarantine.map(item => <li key={item.version_id}>Version {item.version_id} · {item.reason}<small>{date(item.recorded_at)}</small></li>)}</ul>
          </details>
          <details className="disclosure"><summary>Activation and rollback history · {transitions.length}</summary><Audit events={transitions} /></details>
          <details className="disclosure"><summary>Operation history · {status.audit.length}</summary><Audit events={status.audit} /></details>
        </section>
      </>}
    </div>
  </main>
}
