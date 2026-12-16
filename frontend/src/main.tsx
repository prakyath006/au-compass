/// <reference types="vite/client" />
import { StrictMode, useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { createRoot } from 'react-dom/client'
import { Admin } from './admin'
import { Answer, type QueryResponse } from './answer'
import { Brand } from './brand'
import { VoiceInput } from './voice'
import './styles.css'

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
  hinglish: { title: 'Kisi fictional banking product ke baare mein poochhein', ask: 'Compass se poochhein', answer: 'Jawaab', clarify: 'Aur jaankari chahiye', abstain: 'Kaafi saboot nahi mila', evidence: 'Source evidence', loading: 'Sources khoj rahe hain…' },
}

const parameters = new URLSearchParams(location.search)
const embedded = parameters.get('embed') === '1'
if (embedded && window.parent !== window) {
  window.addEventListener('keydown', event => {
    if (!event.defaultPrevented && event.key === 'Escape') window.parent.postMessage('au-compass:close', '*')
  })
}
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
  const [history, setHistory] = useState<{ question: string; answer: string; id: string }[]>([])
  const [expandedTurn, setExpandedTurn] = useState<string | null>(null)
  const [feedback, setFeedback] = useState<'idle' | 'choosing' | 'sending' | 'sent' | 'error'>('idle')
  const input = useRef<HTMLTextAreaElement>(null)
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
    if (result.kind === 'response' || result.kind === 'error') {
      resultPanel.current?.parentElement?.scrollTo({ top: 0 })
    }
  }, [result])

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (result.kind === 'loading' || !question.trim() || api === null) return
    const query = question.trim()
    setQuestion('')
    setExpandedTurn(null)
    setFeedback('idle')
    setResult({ kind: 'loading' })

    try {
      const response = await fetch(`${api}/api/v1/query`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ query, session_id: session, language }),
        signal: AbortSignal.timeout(15_000),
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
        setHistory(previous => [...previous.slice(-5), { question: query, answer: data.answer, id: data.request_id }])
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

  const starters = sourceScope === 'fixture' ? [
    { glyph: '↔', label: 'Compare products', question: 'Compare Juniper Savings and Maple Savings' },
    { glyph: '✓', label: 'Check eligibility', question: 'Am I eligible for Juniper Savings for an urban branch and online application?' },
    { glyph: '₹', label: 'Balances & fees', question: 'What is the monthly minimum balance for Maple Savings?' },
    { glyph: '≡', label: 'Banking terms', question: 'What is a bank statement?' },
  ] : [
    { glyph: '↔', label: 'Compare products', question: 'What savings products can I compare?' },
    { glyph: '✓', label: 'Check eligibility', question: 'What are the published eligibility conditions for savings accounts?' },
    { glyph: '₹', label: 'Balances & fees', question: 'Which savings accounts have minimum balance requirements?' },
  ]
  const activeProduct = result.kind === 'response' ? result.data.product_matches?.[0]?.product ?? result.data.execution_traces?.[0]?.product : undefined
  const scopeLabel = sourceScope === 'fixture' ? 'Synthetic fixture mode' : sourceScope === 'approved' ? 'Approved sources' : 'Source scope unconfirmed'
  const closeWidget = () => window.parent.postMessage('au-compass:close', '*')
  const pickQuestion = (value: string) => { setQuestion(value); input.current?.focus() }
  const welcome = result.kind === 'idle' && api !== null

  function resetConversation() {
    setHistory([])
    setExpandedTurn(null)
    setFeedback('idle')
    setSession(undefined)
    setQuestion('')
    setResult({ kind: 'idle' })
    input.current?.focus()
  }

  return (
    <main className={embedded ? 'app-shell embedded' : 'app-shell'}>
      <header className="app-header">
        <div className="header-inner">
          <Brand />
          <div className="header-actions">
            <span className="scope-tag">{scopeLabel}</span>
            <label className="language-control"><span>Language</span>
              <select value={language} onChange={event => setLanguage(event.target.value as Language | 'auto')}>
                <option value="auto">Auto</option><option value="en">English</option><option value="hi" lang="hi">हिन्दी</option><option value="hinglish">Hinglish</option>
              </select>
            </label>
            {embedded && window.parent !== window && <button type="button" className="widget-close" aria-label="Close banking assistant" onClick={closeWidget}>×</button>}
          </div>
        </div>
      </header>
      <div className="customer-layout">
        {!embedded && <div className="conversation-nav" aria-label="Conversation tools">
          <span className="workspace-name">Personal banking <span aria-hidden="true">/</span> <strong>Discovery</strong></span>
          <details className="history-panel">
            <summary>History{history.length > 0 && <span className="history-count">{history.length}</span>}</summary>
            <div className="history-body">
              <h2>Conversation history</h2>
              {history.length === 0 ? <p className="muted">Your questions will appear here.</p> :
                <ol>{history.map(turn => <li key={turn.id}>
                  <button type="button" title={turn.question} aria-expanded={expandedTurn === turn.id} onClick={() => setExpandedTurn(expandedTurn === turn.id ? null : turn.id)}>{turn.question}</button>
                  {expandedTurn === turn.id && <div className="history-preview"><p>{turn.answer}</p><button type="button" onClick={() => pickQuestion(turn.question)}>Use question again</button></div>}
                </li>)}</ol>}
            </div>
          </details>
          <button type="button" className="secondary-button new-chat" aria-label="Start a new conversation" disabled={result.kind === 'loading'} onClick={resetConversation}><span aria-hidden="true">＋</span> New question</button>
        </div>}
        <div className={welcome ? 'conversation-main is-welcome' : 'conversation-main'}>
          {welcome && <>
            <section className="welcome-intro">
              <p className="section-kicker">Banking discovery</p>
              <h1>Find the right<br className="desktop-break" /> banking information.</h1>
              <p>Compare products, understand the conditions, and check the source behind each answer.</p>
            </section>
            {!embedded && <div className="welcome-photo" aria-hidden="true"><img src="/banking-discovery.webp" alt="" fetchPriority="high" /></div>}
          </>}
          {!welcome && <div className="message-stream" lang={display === 'hi' ? 'hi' : 'en'}>
            <h1 className="sr-only">AU Compass banking assistant</h1>
            {api === null && <p role="alert" className="message-error">This widget API origin is unavailable.</p>}
            <div ref={resultPanel} className="result-panel" aria-live="polite">
              {result.kind === 'loading' && <p className="message-loading" role="status">{sourceScope === 'fixture' || display !== 'en' ? copy.loading : 'Searching available sources…'}</p>}
              {result.kind === 'error' && <p role="alert" className="message-error">{result.message}</p>}
              {result.kind === 'response' && <>
                <p className="customer-question"><span>Your question</span>{history.at(-1)?.question}</p>
                <Answer key={history.at(-1)?.id} data={result.data} question={history.at(-1)?.question ?? ''} heading={result.data.status === 'answered' ? copy.answer : result.data.status === 'clarification' ? copy.clarify : copy.abstain} evidence={copy.evidence} />
                {result.data.status === 'answered' && result.data.answer_ref && (
                  <div className="follow-up answer-feedback" role="region" aria-label="Answer feedback">
                    {feedback === 'sent' && <p role="status">Feedback recorded. Thank you.</p>}
                    {feedback === 'error' && <p role="status" className="feedback-error">Could not record feedback.</p>}
                    {(feedback === 'idle' || feedback === 'sending') && <>
                      <span>Was this answer helpful?</span>
                      <button type="button" className="secondary-button" disabled={feedback === 'sending'} onClick={() => void sendFeedback('helpful')}>Helpful</button>
                      <button type="button" className="secondary-button" disabled={feedback === 'sending'} onClick={() => setFeedback('choosing')}>Not helpful</button>
                    </>}
                    {feedback === 'choosing' && <>
                      <span>Select a reason:</span>
                      {feedbackReasons.map(item => (
                        <button key={item.value} type="button" className="secondary-button" onClick={() => void sendFeedback('not_helpful', item.value)}>{item.label}</button>
                      ))}
                    </>}
                  </div>
                )}
                {activeProduct && <div className="follow-up"><span>Explore further</span>
                  <button type="button" className="secondary-button" onClick={() => pickQuestion(`What are the eligibility conditions for ${activeProduct}?`)}>Eligibility conditions</button>
                  <button type="button" className="secondary-button" onClick={() => pickQuestion(`What is the monthly minimum balance for ${activeProduct}?`)}>Minimum balance</button>
                </div>}
              </>}
            </div>
          </div>}
          <div className="composer-dock" lang={display === 'hi' ? 'hi' : 'en'}>
            <form className="composer" onSubmit={submit} aria-busy={result.kind === 'loading'}>
              <label htmlFor="question" className="sr-only">{prompt}</label>
              <textarea ref={input} id="question" aria-describedby="question-hint" value={question} maxLength={500} required
                placeholder={prompt} onChange={event => setQuestion(event.target.value)} rows={2} />
              <div className="composer-actions">
                {api !== null && <VoiceInput api={api} language={display} onTranscript={setQuestion} />}
                <button type="submit" className="primary-button ask-button" disabled={!question.trim() || result.kind === 'loading' || api === null}>{copy.ask} <span className="send-icon" aria-hidden="true" /></button>
              </div>
            </form>
            <p id="question-hint">Remove personal or financial identifiers before submitting.</p>
          </div>
          {welcome && sourceScope !== null && <section aria-labelledby="discover-heading" className="discovery">
            <h2 id="discover-heading">Explore a topic</h2>
            <div className="starter-grid">{starters.map(starter => <button key={starter.label} onClick={() => pickQuestion(starter.question)}>
              <span className="starter-symbol" aria-hidden="true">{starter.glyph}</span>
              <span><strong>{starter.label}</strong><small>{starter.question}</small></span>
              <span className="starter-arrow" aria-hidden="true">↗</span>
            </button>)}</div>
          </section>}
        </div>
      </div>
    </main>
  )
}

createRoot(document.getElementById('root')!).render(<StrictMode>{!embedded && parameters.get('admin') === '1' ? <Admin /> : <App />}</StrictMode>)
