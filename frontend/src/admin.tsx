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
  jobs: { id: string; scenario: string; state: string; candidate: string | null; created_at: string; finished_at: string | null; trigger: string; impact: { changes?: Change[]; affected?: unknown[] } }[];
  review_items: Item[]; attempts: { canonical_url: string; status: string; reason: string | null; checked_at: string; request_count: number }[];
  coverage: { status: string; count: number }[]; audit: AuditEvent[];
  quarantine: { version_id: number; reason: string; recorded_at: string }[];
}

const shortId = (value: string) => `${value.slice(0, 16)}…`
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
type GapAnalytics = {
  corpus: 'local' | 'approved'; measurement_scope: string;
  interactions: { total_eligible_interactions: number; answered: number; clarification: number; abstained: number; genuine_knowledge_gaps: number; genuine_gap_rate: number };
  categories: { category: string; count: number; is_genuine_gap: boolean }[];
  product_gaps: { product: string; total_gaps: number }[];
  advisory_workflow: { auto_apply_permitted: boolean; items: { priority: string; product: string; primary_gap_category: string; observed_count: number; recommended_next_step: string }[] };
  feedback: { feedback_submitted: number; helpful_count: number; not_helpful_count: number; helpful_rate: number | null };
}

export function Admin() {
  const [entry, setEntry] = useState('')
  const [token, setToken] = useState('')
  const [status, setStatus] = useState<Status | null>(null)
  const [gaps, setGaps] = useState<GapAnalytics | null>(null)
  const [scenario, setScenario] = useState('baseline')
  const [rationale, setRationale] = useState('')
  const [feedback, setFeedback] = useState<{ text: string; error?: boolean } | null>(null)
  const [busy, setBusy] = useState(false)
  const [section, setSection] = useState('overview')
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
    const timer = window.setInterval(() => {
      void Promise.all([
        request('/status', undefined, token),
        request('/gaps', undefined, token).catch(() => null),
      ]).then(([data, gapData]) => {
        if (credentialRef.current === token) {
          setStatus(data)
          if (gapData) setGaps(gapData)
        }
      }).catch(() => {
        if (credentialRef.current === token) setFeedback({ text: 'Could not refresh operations data.', error: true })
      })
    }, 2500)
    return () => window.clearInterval(timer)
  }, [token])

  async function signIn() {
    try {
      const [nextStatus, nextGaps] = await Promise.all([
        request('/status', undefined, entry),
        request('/gaps', undefined, entry).catch(() => null),
      ])
      setStatus(nextStatus)
      setGaps(nextGaps)
      credentialRef.current = entry
      setToken(entry)
      setEntry('')
      setFeedback(null)
    } catch (error) { setFeedback({ text: error instanceof Error ? error.message : 'Sign-in failed.', error: true }) }
  }

  function signOut() {
    credentialRef.current = ''
    setToken('')
    setStatus(null)
    setGaps(null)
    setSection('overview')
    setRationale('')
    setFeedback(null)
    setBusy(false)
  }

  async function action(path: string, body: object = {}) {
    setBusy(true)
    setFeedback(null)
    try {
      await request(path, body)
      const [updated, nextGaps] = await Promise.all([
        request('/status'),
        request('/gaps').catch(() => null),
      ])
      if (credentialRef.current === token) {
        setStatus(updated)
        if (nextGaps) setGaps(nextGaps)
        setFeedback({ text: 'Action recorded.' })
      }
    } catch (error) {
      if (credentialRef.current === token) {
        const operation = { rollback: 'Rollback declined', activate: 'Activation failed', review: 'Review failed', refresh: 'Refresh failed' }
        const name = path.split('/').at(-1) as keyof typeof operation
        const detail = error instanceof Error ? error.message : 'Action failed.'
        setFeedback({ text: `${operation[name]} · ${detail}`, error: true })
      }
    } finally {
      if (credentialRef.current === token) setBusy(false)
    }
  }

  const pending = status?.review_items.filter(item => item.approval === 'pending' &&
    status.releases.some(release => release.release_id === item.release_id && release.state === 'pending_approval')) ?? []
  const transitions = status?.audit.filter(event => event.action === 'activated' || event.action === 'rolled_back') ?? []
  const activeRelease = status?.releases.find(release => release.release_id === status.active)
  const latestJob = status?.jobs[0]
  const candidate = status?.releases.find(release => release.release_id === latestJob?.candidate)
  const indexed = status?.coverage.find(entry => entry.status === 'indexed')
  const changes = latestJob?.impact?.changes
  const steps = [
    { name: 'Detect', detail: latestJob ? label(latestJob.state) : 'No refresh reported' },
    { name: 'Analyse', detail: changes ? `${changes.length} changes identified` : 'No impact reported' },
    { name: 'Compile', detail: latestJob?.candidate ? 'Candidate recorded' : 'No candidate reported' },
    { name: 'Validate', detail: candidate?.checks.length ? `${candidate.checks.filter(check => check.passed).length}/${candidate.checks.length} checks passed` : 'No checks reported' },
    { name: 'Approve', detail: candidate ? candidate.state === 'pending_approval' ? `${pending.filter(item => item.release_id === candidate.release_id).length} pending in view` : label(candidate.state) : 'No candidate reported' },
    { name: 'Publish', detail: candidate ? candidate.release_id === status?.active ? 'Active release' : label(candidate.state) : 'No candidate reported' },
  ]
  const sections = [
    ['overview', 'Overview'], ['sources', 'Sources'], ['refresh', 'Refresh activity'],
    ['approvals', 'Rule approvals'], ['releases', 'Knowledge releases'], ['gaps', 'Knowledge gaps'], ['audit', 'Audit history'],
  ]

  return <main className="operations">
    <header className="app-header"><div className="header-inner">
      <Brand />
      <div className="header-actions">
        <a className="header-link" href="/">Customer experience</a>
        {token && <button type="button" className="header-link" onClick={signOut}>Sign out</button>}
      </div>
    </div></header>
    {!status ? <div className="operator-entry">
      <div><p className="section-kicker">Operations console</p><h1>Knowledge operations</h1><p className="muted">Sign in to monitor source changes, review financial rules and manage knowledge releases.</p></div>
      <form className="sign-in" onSubmit={event => { event.preventDefault(); void signIn() }}>
        <h2>Operator sign-in</h2>
        <label>Administrator token <input required type="password" autoComplete="off" value={entry} onChange={event => setEntry(event.target.value)} /></label>
        <button className="primary-button" type="submit" disabled={!entry.trim()}>Sign in</button>
        {feedback && <p role="status" className="operations-message is-error">{feedback.text}</p>}
      </form>
    </div> : <div className="operations-layout">
      <aside className="ops-sidebar">
        <nav className="ops-nav" aria-label="Operations sections">
          <span className="nav-caption">Workspace</span>
          {sections.map(([key, title]) => <a key={key} href={`#operations-${key}`} aria-current={section === key ? 'location' : undefined} onClick={() => setSection(key)}>{title}{key === 'approvals' && pending.length > 0 && <span>{pending.length}</span>}</a>)}
        </nav>
        <p className="ops-environment"><span aria-hidden="true" />{status.corpus === 'approved' ? 'Approved inventory' : 'Synthetic inventory'}<small>{label(status.role)} role</small></p>
      </aside>
      <div className="operations-body">
        <section id="operations-overview" className="ops-section" aria-label="System status">
          <header className="operations-title"><div><p className="section-kicker">Operations console</p><h1>Knowledge operations</h1></div><p className="system-line"><State value={status.database} text={`Database ${status.database}`} /><span>Provider · {status.provider}</span></p></header>
          <div className="ops-metrics">
            <div className="metric"><h2>Active knowledge release</h2>
              {status.active ? <details className="release-label"><summary><strong>{activeRelease ? label(activeRelease.scenario) : 'Active release'}</strong> <code>{shortId(status.active)}</code></summary><code>{status.active}</code></details> : <p className="muted">Unavailable</p>}
            </div>
            <div className="metric"><h2>Indexed sources</h2><strong>{indexed?.count ?? '—'}</strong><small>Latest crawl · {status.inventory.length} active sources shown</small></div>
            <div className="metric"><h2>Pending approvals</h2><strong>{pending.length}</strong><small>Rules in the current view</small></div>
            <div className="metric"><h2>Quarantined knowledge</h2><strong>{status.quarantine.length}</strong><small>Versions in the current view</small></div>
          </div>
          <dl className="ops-health"><div><dt>Last successful refresh</dt><dd>{date(status.last_success, 'Pending')}</dd></div><div><dt>Worker last polled</dt><dd>{date(status.worker_last_poll)}</dd></div></dl>
          <div className="lifecycle" aria-labelledby="lifecycle-heading">
            <div className="ops-section-head"><div><h2 id="lifecycle-heading">Knowledge CI/CD lifecycle</h2><p className="muted">{latestJob ? `Latest refresh · ${label(latestJob.scenario)}` : 'No refresh recorded'}</p></div>{latestJob && <State value={latestJob.state} />}</div>
            <ol>{steps.map(step => <li key={step.name}><strong>{step.name}</strong><small>{step.detail}</small></li>)}</ol>
          </div>
        </section>

        <section id="operations-sources" className="ops-section">
          <h2>Source inventory</h2><p className="muted">Active release and recent quarantined versions</p>
          {status.inventory.length === 0 ? <p className="ops-empty">No active-release sources are recorded.</p> :
            <div className="table-wrap" role="region" aria-label="Source inventory table" tabIndex={0}><table><thead><tr><th scope="col">Source</th><th scope="col">Fetched</th><th scope="col">Status</th></tr></thead>
              <tbody>{status.inventory.map(source => <tr key={source.canonical_url}><th scope="row">{source.canonical_url}{source.authority && <small>{source.authority}</small>}</th><td>{date(source.fetched_at)}</td><td><State value={source.quarantined ? 'quarantined' : source.stale ? 'stale' : 'current'} /></td></tr>)}</tbody>
            </table></div>}
          <details className="disclosure"><summary>Quarantined knowledge · {status.quarantine.length}</summary>
            {status.quarantine.length === 0 ? <p className="muted">No quarantined versions in this view.</p> :
              <ul className="operation-list">{status.quarantine.map(item => <li key={item.version_id}>Version {item.version_id} · {item.reason}<small>{date(item.recorded_at)}</small></li>)}</ul>}
          </details>
        </section>

        <section id="operations-refresh" className="ops-section">
          <div className="ops-section-head"><div><h2>Refresh activity</h2><p className="muted">Coverage, recent policy changes, and source attempts</p></div>
            {permits('refresh') && <div className="ops-actions">
              {status.corpus === 'local' && <label>Synthetic scenario <select value={scenario} onChange={event => setScenario(event.target.value)}>
                {['original', 'baseline', 'updated', 'formatting', 'invalid', 'temporary', 'timeout', 'removed'].map(option => <option key={option}>{option}</option>)}
              </select></label>}
              <button type="button" className="primary-button" disabled={busy} onClick={() => action('/refresh', { scenario: status.corpus === 'approved' ? 'inventory' : scenario })}>Queue refresh</button>
            </div>}
          </div>
          {status.coverage.length > 0 && <dl className="coverage">{status.coverage.map(entry => <div key={entry.status}><dt>{label(entry.status)}</dt><dd>{entry.count}</dd></div>)}</dl>}
          {status.jobs.length === 0 && <p className="ops-empty">No refresh jobs are recorded.</p>}
          <div className="ops-list">{status.jobs.map(job => <details className="disclosure" key={job.id}>
            <summary><span>{job.scenario} · {job.state} · {job.impact?.changes?.length ?? 0} changes · {job.impact?.affected?.length ?? 0} impacted items</span><small>{date(job.finished_at ?? job.created_at)}</small></summary>
            <p className="record-meta">Triggered by {job.trigger}</p>
            {job.impact?.changes?.map((change, index) => <p className="policy-change" key={index}><State value={change.kind} /> <span>{change.url}<small>{change.fields.join(', ')}</small></span></p>)}
            <details className="raw-record"><summary>Raw refresh record</summary><pre>{JSON.stringify(job.impact, null, 2)}</pre></details>
          </details>)}</div>
          <details className="disclosure"><summary>Latest source attempts · {status.attempts.length}</summary>
            {status.attempts.length === 0 ? <p className="muted">No source attempts are recorded.</p> :
              <ul className="operation-list">{status.attempts.map((attempt, index) => <li key={index}><State value={attempt.status} /> {attempt.canonical_url}<small>{attempt.reason && `${attempt.reason} · `}{attempt.request_count} requests · {date(attempt.checked_at)}</small></li>)}</ul>}
          </details>
        </section>

        <section id="operations-approvals" className="ops-section">
          <div className="ops-section-head"><div><h2>Rule approvals</h2><p className="muted">Review the versioned evidence and exact rule before recording a decision.</p></div><span className="count">{pending.length} pending</span></div>
          {permits('review') && <label className="ops-field">Review rationale <input value={rationale} onChange={event => setRationale(event.target.value)} maxLength={300} /></label>}
          {!status.review_items.length && <p className="ops-empty">No rules in the review queue.</p>}
          <div className="ops-list">{status.review_items.map(item => <article className="review-item" key={`${item.release_id}-${item.id}`}>
            <div className="record-head"><div><h3 className="product-name">{item.product} · {label(item.kind)}</h3><p className="record-meta">Release <code title={item.release_id}>{shortId(item.release_id)}</code></p></div><State value={item.approval} /></div>
            <details className="disclosure"><summary>{item.locator}</summary><blockquote>{item.excerpt}</blockquote><p className="record-meta">{item.source_url} · {item.source_version}</p><p className="record-meta">Release <code>{item.release_id}</code></p><pre>{JSON.stringify(item.definition, null, 2)}</pre></details>
            {permits('review') && pending.includes(item) && <div className="ops-actions">{['approved', 'rejected'].map(decision => <button key={decision} type="button" className={decision === 'approved' ? 'primary-button' : 'secondary-button'} disabled={!rationale.trim() || busy} onClick={() => action(`/releases/${item.release_id}/review`, { item_id: item.id, decision, rationale })}>{decision === 'approved' ? 'Approve rule' : 'Reject rule'}</button>)}</div>}
          </article>)}</div>
        </section>

        <section id="operations-releases" className="ops-section">
          <div className="ops-section-head"><div><h2>Knowledge releases</h2><p className="muted">Candidate checks, activation and safe rollback</p></div><span className="count">{status.releases.length} releases</span></div>
          {status.releases.length === 0 && <p className="ops-empty">No releases are recorded.</p>}
          <div className="ops-list">{status.releases.map(release => <article key={release.release_id} className="ops-record">
            <div className="record-head"><h3>{label(release.scenario)} <State value={release.state} text={`· ${label(release.state)}`} /></h3><small>{date(release.created_at)}</small></div>
            <details className="release-label"><summary><code>{shortId(release.release_id)}</code> <span>Full release ID</span></summary><code>{release.release_id}</code></details>
            {release.checks.length > 0 && <details className="disclosure"><summary>Regression checks · {release.checks.filter(check => check.passed).length}/{release.checks.length} passed</summary><ul className="operation-list">{release.checks.map(check => <li key={check.name}><State value={check.passed ? 'pass' : 'fail'} /> {check.name}</li>)}</ul></details>}
            {permits('publish') && release.state === 'pending_approval' && <button type="button" className="primary-button" disabled={busy} onClick={() => action(`/releases/${release.release_id}/activate`)}>Activate release</button>}
            {permits('publish') && release.state === 'superseded' && <button type="button" className="secondary-button" disabled={busy} onClick={() => action(`/releases/${release.release_id}/rollback`)}>Attempt safe rollback</button>}
          </article>)}</div>
        </section>

        {gaps && <section id="operations-gaps" className="ops-section">
          <div className="ops-section-head"><div><h2>Knowledge gaps and feedback</h2><p className="muted">Privacy-preserving interaction gaps and advisory feedback ({gaps.measurement_scope})</p></div><span className="count">{gaps.interactions.genuine_knowledge_gaps} gaps</span></div>
          <div className="ops-metrics">
            <div className="metric"><h2>Eligible interactions</h2><strong>{gaps.interactions.total_eligible_interactions}</strong><small>{gaps.interactions.answered} answered · {gaps.interactions.clarification} clarified · {gaps.interactions.abstained} abstained</small></div>
            <div className="metric"><h2>Genuine gap rate</h2><strong>{(gaps.interactions.genuine_gap_rate * 100).toFixed(1)}%</strong><small>{gaps.interactions.genuine_knowledge_gaps} missing/insufficient/conflicting</small></div>
            <div className="metric"><h2>Submitted feedback</h2><strong>{gaps.feedback.feedback_submitted}</strong><small>{gaps.feedback.helpful_count} helpful · {gaps.feedback.not_helpful_count} not helpful</small></div>
            <div className="metric"><h2>Helpful rate</h2><strong>{gaps.feedback.helpful_rate !== null ? `${(gaps.feedback.helpful_rate * 100).toFixed(1)}%` : '—'}</strong><small>Denominator: submitted feedback only</small></div>
          </div>
          {gaps.categories.length > 0 && <details className="disclosure"><summary>Gap categories · {gaps.categories.length}</summary>
            <ul className="operation-list">{gaps.categories.map(item => <li key={item.category}>{label(item.category)}: <strong>{item.count}</strong> · {item.is_genuine_gap ? 'Genuine gap' : 'Non-gap'}</li>)}</ul>
          </details>}
          {gaps.advisory_workflow.items.length > 0 && <details className="disclosure"><summary>Advisory priorities (auto-apply disabled) · {gaps.advisory_workflow.items.length}</summary>
            <ul className="operation-list">{gaps.advisory_workflow.items.map(item => <li key={item.product}><strong>{item.priority}</strong> · {item.product} · {label(item.primary_gap_category)} ({item.observed_count})<small>{item.recommended_next_step}</small></li>)}</ul>
          </details>}
        </section>}

        <section id="operations-audit" className="ops-section">
          <h2>Audit history</h2><p className="muted">Recent actions recorded by the operations service</p>
          <details className="disclosure"><summary>Activation and rollback history · {transitions.length}</summary><Audit events={transitions} /></details>
          <details className="disclosure" open><summary>Operation history · {status.audit.length}</summary><Audit events={status.audit} /></details>
        </section>
      </div>
      {feedback && <p role="status" className={`operations-message operations-toast${feedback.error ? ' is-error' : ''}`}>{feedback.text}</p>}
    </div>}
  </main>
}
