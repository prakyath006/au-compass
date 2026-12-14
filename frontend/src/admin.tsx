import { useEffect, useState } from 'react'

type Release = { release_id: string; state: string; scenario: string; checks: { name: string; passed: boolean }[] }
type Item = { release_id: string; id: string; product: string; kind: string; approval: string; locator: string; definition: unknown }
type Status = {
  active: string | null; last_success: string | null; database: string; provider: string; releases: Release[];
  inventory: { canonical_url: string; fetched_at: string; quarantined: boolean }[];
  jobs: { id: string; scenario: string; state: string; candidate: string | null; impact: { changes?: unknown[]; affected?: unknown[] } }[];
  review_items: Item[]; attempts: { canonical_url: string; status: string; reason: string | null }[];
  coverage: { status: string; count: number }[]; audit: { id: number; action: string; actor: string; target: string }[];
  quarantine: { version_id: number; reason: string }[];
}

export function Admin() {
  const [entry, setEntry] = useState('')
  const [token, setToken] = useState('')
  const [status, setStatus] = useState<Status | null>(null)
  const [scenario, setScenario] = useState('baseline')
  const [rationale, setRationale] = useState('')
  const [message, setMessage] = useState('')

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
      void request('/status', undefined, token).then(setStatus).catch(() => setMessage('Could not refresh operations data.'))
    }, 2500)
    return () => window.clearInterval(timer)
  }, [token])

  async function signIn() {
    try {
      setStatus(await request('/status', undefined, entry))
      setToken(entry)
      setEntry('')
      setMessage('')
    } catch (error) { setMessage(error instanceof Error ? error.message : 'Sign-in failed.') }
  }

  async function action(path: string, body: object = {}) {
    try {
      await request(path, body)
      setStatus(await request('/status'))
      setMessage('Action recorded.')
    } catch (error) { setMessage(error instanceof Error ? error.message : 'Action failed.') }
  }

  return <main className="mx-auto max-w-5xl space-y-5 px-5 py-8">
    <header><h1 className="text-3xl font-semibold">Knowledge operations</h1><p className="text-slate-600">AU Compass · Synthetic local environment</p></header>
    {!token && <form className="space-y-3 rounded border bg-white p-4" onSubmit={event => { event.preventDefault(); void signIn() }}>
      <label className="block">Administrator token <input type="password" className="ml-2 rounded border p-2" autoComplete="off" value={entry} onChange={event => setEntry(event.target.value)} /></label>
      <button className="rounded bg-indigo-800 px-4 py-2 text-white" type="submit">Sign in</button>
    </form>}
    {message && <p role="status" className="rounded bg-slate-100 p-3">{message}</p>}
    {status && <>
      <section className="rounded border bg-white p-4" aria-label="System status">
        <h2 className="text-lg font-semibold">Active knowledge release</h2><p className="break-all">{status.active ?? 'Unavailable'}</p>
        <p>Database {status.database} · Provider {status.provider}</p><p>Last successful refresh {status.last_success ? new Date(status.last_success).toLocaleString() : 'pending'}</p>
        <label className="mt-3 inline-block">Synthetic scenario <select className="ml-2 border p-1" value={scenario} onChange={event => setScenario(event.target.value)}>
          {['original', 'baseline', 'updated', 'formatting', 'invalid', 'temporary', 'timeout', 'removed'].map(option => <option key={option}>{option}</option>)}
        </select></label>
        <button className="ml-3 rounded bg-indigo-800 px-4 py-2 text-white" onClick={() => action('/refresh', { scenario })}>Queue refresh</button>
      </section>
      <section className="rounded border bg-white p-4"><h2 className="text-lg font-semibold">Candidate releases</h2>
        <label>Review rationale <input className="ml-2 rounded border p-1" value={rationale} onChange={event => setRationale(event.target.value)} maxLength={300} /></label>
        {status.releases.map(release => <article key={release.release_id} className="my-3 rounded border p-3">
          <p className="font-medium">{release.scenario} · {release.state}</p><code className="break-all text-xs">{release.release_id}</code>
          {release.checks.length > 0 && <details><summary>Regression checks</summary><ul>{release.checks.map(check => <li key={check.name}>{check.passed ? 'Pass' : 'Fail'} · {check.name}</li>)}</ul></details>}
          {status.review_items.filter(item => item.release_id === release.release_id).map(item => <div className="mt-2 border-t pt-2" key={item.id}>
            <p>{item.product} · {item.kind} · {item.approval}</p><details><summary>{item.locator}</summary><pre className="whitespace-pre-wrap text-xs">{JSON.stringify(item.definition, null, 2)}</pre></details>
            {item.approval === 'pending' && release.state === 'pending_approval' && ['approved', 'rejected'].map(decision => <button key={decision} className="mr-2 mt-1 rounded border px-2 py-1" disabled={!rationale.trim()} onClick={() => action(`/releases/${release.release_id}/review`, { item_id: item.id, decision, rationale })}>{decision === 'approved' ? 'Approve rule' : 'Reject rule'}</button>)}
          </div>)}
          {release.state === 'pending_approval' && <button className="mt-2 rounded border px-2 py-1" onClick={() => action(`/releases/${release.release_id}/activate`)}>Activate release</button>}
          {release.state === 'superseded' && <button className="mt-2 rounded border px-2 py-1" onClick={() => action(`/releases/${release.release_id}/rollback`)}>Attempt safe rollback</button>}
        </article>)}
      </section>
      <section className="rounded border bg-white p-4"><h2 className="text-lg font-semibold">Refresh coverage and impact</h2>
        <p>{status.coverage.map(entry => `${entry.status} ${entry.count}`).join(' · ')}</p>
        {status.jobs.map(job => <details key={job.id}><summary>{job.scenario} · {job.state} · {job.impact?.changes?.length ?? 0} changes · {job.impact?.affected?.length ?? 0} impacted items</summary><pre className="whitespace-pre-wrap break-all text-xs">{JSON.stringify(job.impact, null, 2)}</pre></details>)}
        <details><summary>Latest source attempts</summary>{status.attempts.map((attempt, index) => <p key={index} className="break-all">{attempt.canonical_url} · {attempt.status} {attempt.reason}</p>)}</details>
      </section>
      <section className="rounded border bg-white p-4"><h2 className="text-lg font-semibold">Source inventory and audit</h2>
        <p>{status.inventory.length} active-release sources · {status.quarantine.length} quarantined versions in the recent view</p>
        <details><summary>Source inventory</summary>{status.inventory.map(source => <p key={source.canonical_url} className="break-all">{source.canonical_url} · {source.fetched_at} {source.quarantined ? '· suspended' : ''}</p>)}</details>
        <details><summary>Operation history</summary>{status.audit.map(event => <p key={event.id} className="break-all">{event.action} · {event.actor} · {event.target}</p>)}</details>
      </section>
    </>}
  </main>
}
