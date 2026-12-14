import { StrictMode, useState } from 'react'
import type { FormEvent } from 'react'
import { createRoot } from 'react-dom/client'
import './styles.css'

interface Citation {
  id: string
  url: string
  title: string
  excerpt: string
  source_version: string
  locator: string
  checked_at: string
}

interface QueryResponse {
  status: 'answered' | 'clarification' | 'abstained'
  mode: 'fixture'
  answer: string
  citations: Citation[]
  clarification?: string | null
  product_matches?: { product: string; satisfied: string[]; unsatisfied: string[]; unknown: string[] }[]
}

type Result = { kind: 'idle' | 'loading' } | { kind: 'error'; message: string } |
  { kind: 'response'; data: QueryResponse }

function App() {
  const [question, setQuestion] = useState('')
  const [result, setResult] = useState<Result>({ kind: 'idle' })

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (result.kind === 'loading' || !question.trim()) return
    const query = question.trim()
    setQuestion('')
    setResult({ kind: 'loading' })

    try {
      const response = await fetch('/api/v1/query', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ query }),
        signal: AbortSignal.timeout(10_000),
      })
      const data = await response.json()
      if (!response.ok) {
        const message = data?.error?.code === 'sensitive_input'
          ? 'Remove sensitive information and try again.'
          : 'AU Compass could not answer right now. Try again.'
        setResult({ kind: 'error', message })
      } else if (data.mode === 'fixture' && ['answered', 'clarification', 'abstained'].includes(data.status)) {
        setResult({ kind: 'response', data })
      } else {
        setResult({ kind: 'error', message: 'The synthetic knowledge service is unavailable.' })
      }
    } catch {
      setResult({ kind: 'error', message: 'AU Compass could not reach the knowledge service. Try again.' })
    }
  }

  return (
    <main className="mx-auto max-w-3xl px-5 py-10 sm:py-16">
      <header className="mb-8">
        <h1 className="text-4xl font-semibold tracking-tight text-slate-950">AU Compass</h1>
        <p className="mt-3 rounded-md bg-amber-50 px-4 py-3 text-sm text-amber-950">
          Synthetic fixture mode. All products and evidence are fictional.
        </p>
      </header>
      <form className="rounded-xl border border-slate-200 bg-white p-5" onSubmit={submit} aria-busy={result.kind === 'loading'}>
        <label htmlFor="question" className="block font-medium">Ask about a fictional banking product</label>
        <p id="question-hint" className="mt-1 text-sm text-slate-600">
          Remove personal or financial identifiers before submitting.
        </p>
        <textarea id="question" aria-describedby="question-hint" value={question} maxLength={500} required
          onChange={event => setQuestion(event.target.value)} rows={3}
          className="mt-3 w-full rounded-md border border-slate-300 p-3 focus-visible:outline-2 focus-visible:outline-indigo-700" />
        <button type="submit" disabled={!question.trim() || result.kind === 'loading'}
          className="mt-3 rounded-md bg-indigo-800 px-5 py-2 font-medium text-white hover:bg-indigo-900 disabled:opacity-50">
          Ask Compass
        </button>
      </form>
      <div className="mt-5" aria-live="polite">
        {result.kind === 'loading' && <p role="status">Searching the synthetic sources…</p>}
        {result.kind === 'error' && <p role="alert" className="rounded-md bg-red-50 p-4 text-red-900">{result.message}</p>}
        {result.kind === 'response' && (
          <section className="rounded-xl border border-slate-200 bg-white p-5" aria-labelledby="result-heading">
            <h2 id="result-heading" className="text-lg font-semibold">
              {result.data.status === 'answered' ? 'Answer' : result.data.status === 'clarification'
                ? 'More information needed' : 'Insufficient evidence'}
            </h2>
            <p className="mt-2 whitespace-pre-line">{result.data.answer}</p>
            {result.data.clarification && <p className="mt-2 font-medium">{result.data.clarification}</p>}
            {result.data.product_matches?.map(match => (
              <div key={match.product} className="mt-3">
                <h3 className="font-semibold capitalize">{match.product}</h3>
                {match.satisfied.length > 0 && <p>Satisfied · {match.satisfied.join(', ')}</p>}
                {match.unsatisfied.length > 0 && <p>Unsatisfied · {match.unsatisfied.join(', ')}</p>}
                {match.unknown.length > 0 && <p>Unknown · {match.unknown.join(', ')}</p>}
              </div>
            ))}
            {result.data.citations.length > 0 && (
              <div className="mt-5 border-t border-slate-200 pt-4">
                <h3 className="font-semibold">Source evidence</h3>
                <ol className="mt-2 space-y-3">
                  {result.data.citations.map(citation => (
                    <li key={citation.id} className="rounded-md bg-slate-50 p-3 text-sm">
                      <p className="font-medium">{citation.title}</p>
                      <p>{citation.locator}</p>
                      <blockquote className="mt-2 border-l-2 border-indigo-300 pl-3">{citation.excerpt}</blockquote>
                      <p className="mt-2 break-all text-slate-600">{citation.url}</p>
                      <p className="break-all text-slate-600">Source version {citation.source_version}</p>
                    </li>
                  ))}
                </ol>
              </div>
            )}
          </section>
        )}
      </div>
    </main>
  )
}

createRoot(document.getElementById('root')!).render(<StrictMode><App /></StrictMode>)
