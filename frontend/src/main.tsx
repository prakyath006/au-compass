/// <reference types="vite/client" />
import { StrictMode, useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { createRoot } from 'react-dom/client'
import { Admin } from './admin'
import { VoiceInput } from './voice'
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
  mode: 'fixture' | 'live' | 'deterministic-only'
  answer: string
  citations: Citation[]
  session_id: string
  answer_ref?: string | null
  knowledge_release?: string
  language?: 'en' | 'hi' | 'hinglish'
  clarification?: string | null
  product_matches?: { product: string; satisfied: string[]; unsatisfied: string[]; unknown: string[] }[]
}

type FeedbackReason = 'outdated_information' | 'did_not_address_question' | 'source_or_citation_issue' | 'other'
const feedbackReasons: { value: FeedbackReason; label: string }[] = [
  { value: 'outdated_information', label: 'Information appears outdated' },
  { value: 'did_not_address_question', label: 'Did not address question' },
  { value: 'source_or_citation_issue', label: 'Source or citation issue' },
  { value: 'other', label: 'Other predefined reason' },
]

type Language = 'en' | 'hi' | 'hinglish'
const strings = {
  en: { title: 'Ask about a fictional banking product', ask: 'Ask Compass', answer: 'Answer', clarify: 'More information needed', abstain: 'Insufficient evidence', evidence: 'Source evidence', loading: 'Searching the synthetic sources…' },
  hi: { title: 'किसी काल्पनिक बैंकिंग उत्पाद के बारे में पूछें', ask: 'कम्पास से पूछें', answer: 'उत्तर', clarify: 'और जानकारी चाहिए', abstain: 'पर्याप्त प्रमाण उपलब्ध नहीं', evidence: 'स्रोत प्रमाण', loading: 'स्रोत खोजे जा रहे हैं…' },
  hinglish: { title: 'Kisi fictional banking product ke baare mein poochhein', ask: 'Compass se poochhein', answer: 'Jawaab', clarify: 'Aur jaankari chahiye', abstain: 'Kaafi saboot nahi mila', evidence: 'Source evidence', loading: 'Synthetic sources khoj rahe hain…' },
}

const parameters = new URLSearchParams(location.search)
const embedded = parameters.get('embed') === '1'
const api = (() => {
  const requested = parameters.get('api')
  if (!embedded || !requested) return ''
  try {
    const target = new URL(requested)
    const allowed = ((import.meta.env.VITE_COMPASS_WIDGET_API_ORIGINS ?? '') as string).split(',').map(value => value.trim())
    if (target.origin !== location.origin && !allowed.includes(target.origin)) return null
    if (target.pathname !== '/' || target.username || target.password || target.search || target.hash) return null
    if (target.protocol !== 'https:' && !(target.protocol === 'http:' && ['localhost', '127.0.0.1'].includes(target.hostname))) return null
    return target.origin
  } catch { return null }
})()

type Result = { kind: 'idle' | 'loading' } | { kind: 'error'; message: string } |
  { kind: 'response'; data: QueryResponse }

function App() {
  const [question, setQuestion] = useState('')
  const [sourceScope, setSourceScope] = useState<'fixture' | 'approved' | null>(null)
  const [result, setResult] = useState<Result>({ kind: 'idle' })
  const [language, setLanguage] = useState<Language | 'auto'>('auto')
  const [session, setSession] = useState<string | undefined>()
  const [history, setHistory] = useState<{ question: string; answer: string }[]>([])
  const [feedback, setFeedback] = useState<'idle' | 'choosing' | 'sending' | 'sent' | 'error'>('idle')
  const resultPanel = useRef<HTMLDivElement>(null)
  const display = language === 'auto' ? (result.kind === 'response' ? result.data.language ?? 'en' : 'en') : language
  const copy = strings[display]
  const prompt = sourceScope === 'approved' ? {
    en: 'Ask about a banking product', hi: 'किसी बैंकिंग उत्पाद के बारे में पूछें', hinglish: 'Banking product ke baare mein poochhein',
  }[display] : copy.title

  useEffect(() => {
    if (api === null) return
    const controller = new AbortController()
    void fetch(`${api}/api/v1/capabilities`, { signal: controller.signal })
      .then(response => response.ok ? response.json() : null)
      .then(data => { if (data?.scope === 'fixture' || data?.scope === 'approved') setSourceScope(data.scope) })
      .catch(() => {})
    return () => controller.abort()
  }, [])

  useEffect(() => {
    if (embedded && (result.kind === 'response' || result.kind === 'error')) {
      resultPanel.current?.scrollIntoView({ block: 'start' })
    }
  }, [result])

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (result.kind === 'loading' || !question.trim() || api === null) return
    const query = question.trim()
    setQuestion('')
    setFeedback('idle')
    setResult({ kind: 'loading' })

    try {
      const response = await fetch(`${api}/api/v1/query`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ query, session_id: session, language }),
        signal: AbortSignal.timeout(10_000),
      })
      const data = await response.json()
      if (!response.ok) {
        const message = data?.error?.code === 'sensitive_input'
          ? 'Remove sensitive information and try again.'
          : 'AU Compass could not answer right now. Try again.'
        setResult({ kind: 'error', message })
      } else if (['fixture', 'live', 'deterministic-only'].includes(data.mode) && ['answered', 'clarification', 'abstained'].includes(data.status)) {
        setSourceScope(data.mode === 'fixture' ? 'fixture' : 'approved')
        setResult({ kind: 'response', data })
        setSession(data.session_id)
        setHistory(previous => [...previous.slice(-5), { question: query, answer: data.answer }])
      } else {
        setResult({ kind: 'error', message: 'The knowledge service is unavailable.' })
      }
    } catch {
      setResult({ kind: 'error', message: 'AU Compass could not reach the knowledge service. Try again.' })
    }
  }

  async function sendFeedback(rating: 'helpful' | 'not_helpful', reason: 'none' | FeedbackReason = 'none') {
    if (result.kind !== 'response' || !result.data.answer_ref || api === null) return
    setFeedback('sending')
    try {
      const response = await fetch(`${api}/api/v1/feedback`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          session_id: result.data.session_id,
          answer_ref: result.data.answer_ref,
          rating,
          reason,
        }),
        signal: AbortSignal.timeout(8_000),
      })
      setFeedback(response.ok ? 'sent' : 'error')
    } catch {
      setFeedback('error')
    }
  }

  return (
    <main className={`mx-auto max-w-3xl px-5 ${embedded ? 'py-5' : 'py-8 sm:py-12'}`} lang={display === 'hi' ? 'hi' : 'en'}>
      <header className="mb-8">
        <div className="flex flex-wrap items-center justify-between gap-3"><h1 className="text-4xl font-semibold tracking-tight text-slate-950">AU Compass</h1>
          <label className="text-sm">Language <select className="ml-1 rounded border px-2 py-1" value={language} onChange={event => setLanguage(event.target.value as Language | 'auto')}>
            <option value="auto">Auto</option><option value="en">English</option><option value="hi">हिन्दी</option><option value="hinglish">Hinglish</option>
          </select></label>
        </div>
        <p className="mt-3 rounded-md bg-amber-50 px-4 py-3 text-sm text-amber-950">
          {sourceScope === 'fixture' ? 'Synthetic fixture mode. All products and evidence are fictional.'
            : sourceScope === 'approved' ? 'Use published information for guidance. Confirm eligibility and terms with the bank.'
              : 'Checking available knowledge sources.'}
        </p>
      </header>
      {api === null && <p role="alert" className="rounded border bg-red-50 p-4">This widget API origin is unavailable.</p>}
      <form className="rounded-xl border border-slate-200 bg-white p-5" onSubmit={submit} aria-busy={result.kind === 'loading'}>
        <label htmlFor="question" className="block font-medium">{prompt}</label>
        <p id="question-hint" className="mt-1 text-sm text-slate-600">
          Remove personal or financial identifiers before submitting.
        </p>
        {sourceScope === 'fixture' && !history.length && <div className="mt-3 flex flex-wrap gap-2">
          {['What is a bank statement?', 'Compare Juniper Savings and Maple Savings'].map(starter => <button key={starter} type="button" onClick={() => setQuestion(starter)} className="rounded border border-slate-200 px-2 py-1 text-sm">{starter}</button>)}
        </div>}
        <textarea id="question" aria-describedby="question-hint" value={question} maxLength={500} required
          onChange={event => setQuestion(event.target.value)} rows={3}
          className="mt-3 w-full rounded-md border border-slate-300 p-3 focus-visible:outline-2 focus-visible:outline-indigo-700" />
        <button type="submit" disabled={!question.trim() || result.kind === 'loading' || api === null}
          className="mt-3 rounded-md bg-indigo-800 px-5 py-2 font-medium text-white hover:bg-indigo-900 disabled:opacity-50">
          {copy.ask}
        </button>
        {api !== null && <VoiceInput api={api} language={display} onTranscript={setQuestion} />}
      </form>
      <div ref={resultPanel} className="mt-5" aria-live="polite">
        {result.kind === 'loading' && <p role="status">{copy.loading}</p>}
        {result.kind === 'error' && <p role="alert" className="rounded-md bg-red-50 p-4 text-red-900">{result.message}</p>}
        {result.kind === 'response' && (
          <section className="rounded-xl border border-slate-200 bg-white p-5" aria-labelledby="result-heading">
            <h2 id="result-heading" className="text-lg font-semibold">
              {result.data.status === 'answered' ? copy.answer : result.data.status === 'clarification' ? copy.clarify : copy.abstain}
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
                <h3 className="font-semibold">{copy.evidence}</h3>
                <ol className="mt-2 space-y-3">
                  {result.data.citations.map(citation => (
                    <li key={citation.id} className="rounded-md bg-slate-50 p-3 text-sm">
                      <details open><summary className="font-medium">{citation.title}</summary>
                      <p>{citation.locator}</p>
                      <blockquote className="mt-2 border-l-2 border-indigo-300 pl-3">{citation.excerpt}</blockquote>
                      <p className="mt-2 break-all text-slate-600">{citation.url}</p>
                      <p className="break-all text-slate-600">Source version {citation.source_version}</p>
                      <p className="text-slate-600">Source checked {new Date(citation.checked_at).toLocaleString()}</p>
                      </details>
                    </li>
                  ))}
                </ol>
              </div>
            )}
            {result.data.status === 'answered' && result.data.answer_ref && (
              <div className="mt-4 border-t border-slate-200 pt-3 text-sm">
                {feedback === 'sent' && <p role="status" className="text-slate-700">Feedback recorded. Thank you.</p>}
                {feedback === 'error' && <p role="status" className="text-red-800">Could not record feedback.</p>}
                {(feedback === 'idle' || feedback === 'sending') && (
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-slate-600">Was this answer helpful?</span>
                    <button type="button" disabled={feedback === 'sending'} onClick={() => void sendFeedback('helpful')} className="rounded border px-2 py-1">Helpful</button>
                    <button type="button" disabled={feedback === 'sending'} onClick={() => setFeedback('choosing')} className="rounded border px-2 py-1">Not helpful</button>
                  </div>
                )}
                {feedback === 'choosing' && (
                  <div className="space-y-2">
                    <p className="text-slate-700">Select an issue reason (no free text):</p>
                    <div className="flex flex-wrap gap-2">
                      {feedbackReasons.map(item => (
                        <button key={item.value} type="button" onClick={() => void sendFeedback('not_helpful', item.value)} className="rounded border px-2 py-1">{item.label}</button>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            )}
          </section>
        )}
      </div>
      {history.length > 0 && <details className="mt-4 rounded border bg-white p-3"><summary>Conversation history</summary><ol className="mt-2 space-y-2">
        {history.map((turn, index) => <li key={index}><p className="font-medium">{turn.question}</p><p>{turn.answer}</p></li>)}
      </ol><button type="button" disabled={result.kind === 'loading'} className="mt-2 rounded border px-2 py-1" onClick={() => { setHistory([]); setSession(undefined); setResult({ kind: 'idle' }) }}>Start a new conversation</button></details>}
    </main>
  )
}

createRoot(document.getElementById('root')!).render(<StrictMode>{!embedded && parameters.get('admin') === '1' ? <Admin /> : <App />}</StrictMode>)
