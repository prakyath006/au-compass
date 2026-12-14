import { useEffect, useState } from 'react'

type Release = { release_id: string; state: string; scenario: string; checks: { name: string; passed: boolean }[] }
type Item = { release_id: string; id: string; product: string; kind: string; approval: string; locator: string; definition: unknown; excerpt: string; source_url: string; source_version: string }
type Status = {
  active: string | null; last_success: string | null; database: string; provider: string; releases: Release[];
  corpus: 'local' | 'approved'; role: string; worker_last_poll: string | null;
  inventory: { canonical_url: string; fetched_at: string; quarantined: boolean; stale: boolean; authority?: string }[];
  jobs: { id: string; scenario: string; state: string; candidate: string | null; impact: { changes?: unknown[]; affected?: unknown[] } }[];
  review_items: Item[]; attempts: { canonical_url: string; status: string; reason: string | null; checked_at: string; request_count: number }[];
  coverage: { status: string; count: number }[]; audit: { id: number; action: string; actor: string; target: string }[];
  quarantine: { version_id: number; reason: string }[];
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
  const [message, setMessage] = useState('')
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
      void Promise.all([request('/status', undefined, token), request('/gaps', undefined, token)])
        .then(([nextStatus, nextGaps]) => { setStatus(nextStatus); setGaps(nextGaps) })
        .catch(() => setMessage('Could not refresh operations data.'))
    }, 2500)
    return () => window.clearInterval(timer)
  }, [token])

  async function signIn() {
    try {
      const [nextStatus, nextGaps] = await Promise.all([
        request('/status', undefined, entry),
        request('/gaps', undefined, entry),
      ])
      setStatus(nextStatus)
      setGaps(nextGaps)
      setToken(entry)
      setEntry('')
      setMessage('')
    } catch (error) { setMessage(error instanceof Error ? error.message : 'Sign-in failed.') }
  }

  async function action(path: string, body: object = {}) {
    try {
      await request(path, body)
      const [nextStatus, nextGaps] = await Promise.all([request('/status'), request('/gaps')])
      setStatus(nextStatus)
      setGaps(nextGaps)
      setMessage('Action recorded.')
    } catch (error) { setMessage(error instanceof Error ? error.message : 'Action failed.') }
  }

  return <main className="mx-auto max-w-5xl space-y-5 px-5 py-8">
    <header><h1 className="text-3xl font-semibold">Knowledge operations</h1><p className="text-slate-600">AU Compass{status ? ` · ${status.corpus === 'approved' ? 'Approved inventory' : 'Synthetic inventory'}` : ''}</p></header>
    {!token && <form className="space-y-3 rounded border bg-white p-4" onSubmit={event => { event.preventDefault(); void signIn() }}>
      <label className="block">Administrator token <input type="password" className="ml-2 rounded border p-2" autoComplete="off" value={entry} onChange={event => setEntry(event.target.value)} /></label>
      <button className="rounded bg-indigo-800 px-4 py-2 text-white" type="submit">Sign in</button>
    </form>}
    {message && <p role="status" className="rounded bg-slate-100 p-3">{message}</p>}
    {status && <>
      <section className="rounded border bg-white p-4" aria-label="System status">
        <h2 className="text-lg font-semibold">Active knowledge release</h2><p className="break-all">{status.active ?? 'Unavailable'}</p>
        <p>Database {status.database} · Provider {status.provider}</p><p>Last successful refresh {status.last_success ? new Date(status.last_success).toLocaleString() : 'pending'}</p>
        <p>Worker last polled {status.worker_last_poll ? new Date(status.worker_last_poll).toLocaleString() : 'unavailable'}</p>
        {permits('refresh') && <>{status.corpus === 'local' && <label className="mt-3 inline-block">Synthetic scenario <select className="ml-2 border p-1" value={scenario} onChange={event => setScenario(event.target.value)}>
          {['original', 'baseline', 'updated', 'formatting', 'invalid', 'temporary', 'timeout', 'removed'].map(option => <option key={option}>{option}</option>)}
        </select></label>}
        <button className="ml-3 rounded bg-indigo-800 px-4 py-2 text-white" onClick={() => action('/refresh', { scenario: status.corpus === 'approved' ? 'inventory' : scenario })}>Queue refresh</button></>}
      </section>
      <section className="rounded border bg-white p-4"><h2 className="text-lg font-semibold">Candidate releases</h2>
        <label>Review rationale <input className="ml-2 rounded border p-1" value={rationale} onChange={event => setRationale(event.target.value)} maxLength={300} /></label>
        {status.releases.map(release => <article key={release.release_id} className="my-3 rounded border p-3">
          <p className="font-medium">{release.scenario} · {release.state}</p><code className="break-all text-xs">{release.release_id}</code>
          {release.checks.length > 0 && <details><summary>Regression checks</summary><ul>{release.checks.map(check => <li key={check.name}>{check.passed ? 'Pass' : 'Fail'} · {check.name}</li>)}</ul></details>}
          {status.review_items.filter(item => item.release_id === release.release_id).map(item => <div className="mt-2 border-t pt-2" key={item.id}>
            <p>{item.product} · {item.kind} · {item.approval}</p><details><summary>{item.locator}</summary><blockquote className="border-l-2 pl-2">{item.excerpt}</blockquote><p className="break-all text-xs">{item.source_url} · {item.source_version}</p><pre className="whitespace-pre-wrap text-xs">{JSON.stringify(item.definition, null, 2)}</pre></details>
            {permits('review') && item.approval === 'pending' && release.state === 'pending_approval' && ['approved', 'rejected'].map(decision => <button key={decision} className="mr-2 mt-1 rounded border px-2 py-1" disabled={!rationale.trim()} onClick={() => action(`/releases/${release.release_id}/review`, { item_id: item.id, decision, rationale })}>{decision === 'approved' ? 'Approve rule' : 'Reject rule'}</button>)}
          </div>)}
          {permits('publish') && release.state === 'pending_approval' && <button className="mt-2 rounded border px-2 py-1" onClick={() => action(`/releases/${release.release_id}/activate`)}>Activate release</button>}
          {permits('publish') && release.state === 'superseded' && <button className="mt-2 rounded border px-2 py-1" onClick={() => action(`/releases/${release.release_id}/rollback`)}>Attempt safe rollback</button>}
        </article>)}
      </section>
      <section className="rounded border bg-white p-4"><h2 className="text-lg font-semibold">Refresh coverage and impact</h2>
        <p>{status.coverage.map(entry => `${entry.status} ${entry.count}`).join(' · ')}</p>
        {status.jobs.map(job => <details key={job.id}><summary>{job.scenario} · {job.state} · {job.impact?.changes?.length ?? 0} changes · {job.impact?.affected?.length ?? 0} impacted items</summary><pre className="whitespace-pre-wrap break-all text-xs">{JSON.stringify(job.impact, null, 2)}</pre></details>)}
        <details><summary>Latest source attempts</summary>{status.attempts.map((attempt, index) => <p key={index} className="break-all">{attempt.canonical_url} · {attempt.status} {attempt.reason} · {attempt.request_count} requests · {new Date(attempt.checked_at).toLocaleString()}</p>)}</details>
      </section>
      <section className="rounded border bg-white p-4"><h2 className="text-lg font-semibold">Source inventory and audit</h2>
        <p>{status.inventory.length} active-release sources · {status.quarantine.length} quarantined versions in the recent view</p>
        <details><summary>Source inventory</summary>{status.inventory.map(source => <p key={source.canonical_url} className="break-all">{source.canonical_url} · {source.fetched_at} {source.authority ?? ''} {source.quarantined ? '· suspended' : source.stale ? '· stale' : ''}</p>)}</details>
        <details><summary>Operation history</summary>{status.audit.map(event => <p key={event.id} className="break-all">{event.action} · {event.actor} · {event.target}</p>)}</details>
      </section>
      {gaps && <section className="rounded border bg-white p-4"><h2 className="text-lg font-semibold">Knowledge gaps and feedback</h2>
        <p>Eligible interactions {gaps.interactions.total_eligible_interactions} · Answered {gaps.interactions.answered} · Clarified {gaps.interactions.clarification} · Abstained {gaps.interactions.abstained} · Genuine knowledge gaps {gaps.interactions.genuine_knowledge_gaps}</p>
        <p>Submitted feedback {gaps.feedback.feedback_submitted} · Helpful {gaps.feedback.helpful_count} · Not helpful {gaps.feedback.not_helpful_count}{gaps.feedback.helpful_rate !== null ? ` · Helpful rate ${(gaps.feedback.helpful_rate * 100).toFixed(1)}%` : ''}</p>
        {gaps.categories.length > 0 && <details><summary>Gap categories ({gaps.measurement_scope})</summary><ul>{gaps.categories.map(item => <li key={item.category}>{item.category}: {item.count} {item.is_genuine_gap ? '(genuine gap)' : '(non-gap)'}</li>)}</ul></details>}
        {gaps.advisory_workflow.items.length > 0 && <details><summary>Advisory priorities (auto-apply disabled)</summary><ul>{gaps.advisory_workflow.items.map(item => <li key={item.product}>{item.priority} · {item.product} · {item.primary_gap_category} ({item.observed_count}) — {item.recommended_next_step}</li>)}</ul></details>}
      </section>}
    </>}
  </main>
}
