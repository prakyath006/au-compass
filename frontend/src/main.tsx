/// <reference types="vite/client" />
import { StrictMode, useEffect, useRef, useState } from 'react'
import type { FormEvent, KeyboardEvent } from 'react'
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
  { value: 'other', label: 'Other reason' },
]

type Language = 'en' | 'hi' | 'hinglish'
const copyByLang: Record<Language, {
  placeholder: string
  ask: string
  answered: string
  clarification: string
  abstained: string
  evidence: string
  stage1: string
  stage2: string
}> = {
  en: {
    placeholder: 'Ask about AU Value Savings Account, AU Fixed Deposits, or AU LIT Credit Card',
    ask: 'Send',
    answered: 'AU Compass',
    clarification: 'Quick clarification',
    abstained: 'Could not confirm from verified sources',
    evidence: 'Sources',
    stage1: 'Understanding your question…',
    stage2: 'Checking verified terms and calculations…',
  },
  hi: {
    placeholder: 'AU Value Savings Account, AU Fixed Deposits या AU LIT Credit Card के बारे में पूछें',
    ask: 'भेजें',
    answered: 'AU Compass',
    clarification: 'थोड़ी और जानकारी',
    abstained: 'सत्यापित स्रोतों में नहीं मिला',
    evidence: 'स्रोत',
    stage1: 'आपका प्रश्न समझा जा रहा है…',
    stage2: 'सत्यापित शर्तें और नियम जांचे जा रहे हैं…',
  },
  hinglish: {
    placeholder: 'AU Value Savings Account, AU Fixed Deposits ya AU LIT Credit Card ke baare mein poochhein',
    ask: 'Bhejein',
    answered: 'AU Compass',
    clarification: 'Chhoti si jaankari aur chahiye',
    abstained: 'Verified sources mein confirm nahi hua',
    evidence: 'Sources',
    stage1: 'Aapka sawaal samajh rahe hain…',
    stage2: 'Verified terms aur rules check kar rahe hain…',
  },
}

const voiceEnabled = import.meta.env.VITE_ENABLE_VOICE_INPUT === 'true'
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

interface Turn {
  id: string
  question: string
  response?: QueryResponse
  error?: string
  feedback: 'idle' | 'choosing' | 'sending' | 'sent' | 'error'
}

interface Thread {
  id: string
  title: string
  updatedAt: number
  sessionId?: string
  turns: Turn[]
}

const STORAGE_KEY = 'au_compass_threads_v1'

function loadThreads(): Thread[] {
  if (embedded) return []
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (!raw) return []
    const parsed = JSON.parse(raw)
    if (!Array.isArray(parsed)) return []
    const threads: Thread[] = parsed.filter(item => item && typeof item.id === 'string' && Array.isArray(item.turns))
    return threads.map(thread => ({ ...thread, turns: thread.turns.filter(turn => turn.response) }))
      .filter(thread => thread.turns.length > 0)
      .slice(0, 15)
  } catch {
    return []
  }
}

function saveThreads(threads: Thread[]) {
  if (embedded) return
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(threads.slice(0, 15)))
  } catch {
    // Ignore storage quota issues gracefully
  }
}

function newThread(): Thread {
  return {
    id: crypto.randomUUID ? crypto.randomUUID() : String(Date.now()),
    title: 'New conversation',
    updatedAt: Date.now(),
    turns: [],
  }
}

function App() {
  const [question, setQuestion] = useState('')
  const [sourceScope, setSourceScope] = useState<'fixture' | 'approved' | null>(null)
  const [language, setLanguage] = useState<Language | 'auto'>('auto')
  const [threads, setThreads] = useState<Thread[]>(() => {
    const existing = loadThreads()
    return existing.length ? existing : []
  })
  const [activeThreadId, setActiveThreadId] = useState<string>(() => {
    const initial = loadThreads()
    return initial.length ? '' : ''
  })
  const [liveTurns, setLiveTurns] = useState<Turn[]>([])
  const [session, setSession] = useState<string | undefined>()
  const [loading, setLoading] = useState(false)
  const [loadingStage, setLoadingStage] = useState<1 | 2>(1)
  const [transientAlert, setTransientAlert] = useState<string | null>(null)
  const [historyOpen, setHistoryOpen] = useState(false)

  const input = useRef<HTMLTextAreaElement>(null)
  const streamEnd = useRef<HTMLDivElement>(null)

  const lastResponse = [...liveTurns].reverse().find(turn => turn.response)?.response
  const display: Language = language === 'auto' ? (lastResponse?.language ?? 'en') : language
  const copy = copyByLang[display]
  const activePrompt = copy.placeholder
  const welcome = liveTurns.length === 0 && !loading && api !== null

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
    if (!loading) {
      setLoadingStage(1)
      return
    }
    const timer = window.setTimeout(() => setLoadingStage(2), 1100)
    return () => window.clearTimeout(timer)
  }, [loading])

  useEffect(() => {
    streamEnd.current?.scrollIntoView({ behavior: 'auto', block: 'end' })
  }, [liveTurns.length, loading])

  function syncThread(updatedTurns: Turn[], nextSession?: string, titleCandidate?: string) {
    if (embedded) return
    const safeTurns = updatedTurns.filter(turn => turn.response)
    if (!safeTurns.length) return
    const id = activeThreadId || (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()))
    if (!activeThreadId) setActiveThreadId(id)
    setThreads(prev => {
      const existing = prev.find(item => item.id === id)
      const firstTitle = existing?.title && existing.title !== 'New conversation'
        ? existing.title
        : (titleCandidate ?? safeTurns[0]?.question ?? 'New conversation').slice(0, 56)
      const updated: Thread = {
        id,
        title: firstTitle,
        updatedAt: Date.now(),
        sessionId: nextSession ?? existing?.sessionId ?? session,
        turns: safeTurns.slice(-20),
      }
      const nextList = [updated, ...prev.filter(item => item.id !== id)]
      saveThreads(nextList)
      return nextList
    })
  }

  async function submitText(rawQuery: string) {
    const query = rawQuery.trim()
    if (loading || !query || api === null) return
    setQuestion('')
    setTransientAlert(null)
    setHistoryOpen(false)
    setLoading(true)

    const turnId = `t-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`
    const pendingTurn: Turn = { id: turnId, question: query, feedback: 'idle' }
    const withPending = [...liveTurns, pendingTurn]
    setLiveTurns(withPending)

    try {
      const response = await fetch(`${api}/api/v1/query`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ query, session_id: session, language }),
        signal: AbortSignal.timeout(15_000),
      })
      const data = await response.json()
      if (!response.ok) {
        if (data?.error?.code === 'sensitive_input') {
          setLiveTurns(liveTurns)
          setTransientAlert('Remove sensitive information and try again.')
        } else {
          setLiveTurns(liveTurns)
          setTransientAlert('AU Compass could not answer right now. Please try again.')
        }
      } else if (['fixture', 'live', 'deterministic-only'].includes(data.mode) && ['answered', 'clarification', 'abstained'].includes(data.status)) {
        setSession(data.session_id)
        const completedTurns = [...liveTurns, { ...pendingTurn, response: data }]
        setLiveTurns(completedTurns)
        syncThread(completedTurns, data.session_id, query)
      } else {
        setLiveTurns(liveTurns)
        setTransientAlert('The banking knowledge service is temporarily unavailable.')
      }
    } catch {
      setLiveTurns(liveTurns)
      setTransientAlert('AU Compass could not reach the knowledge service. Try again.')
    } finally {
      setLoading(false)
    }
  }

  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    void submitText(question)
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault()
      if (question.trim() && !loading && api !== null) {
        void submitText(question)
      }
    }
  }

  async function sendFeedback(turn: Turn, rating: 'helpful' | 'not_helpful', reason: 'none' | FeedbackReason = 'none') {
    if (!turn.response?.answer_ref || api === null) return
    const updateTurn = (state: Turn['feedback']) => {
      const next = liveTurns.map(item => item.id === turn.id ? { ...item, feedback: state } : item)
      setLiveTurns(next)
      syncThread(next)
    }
    updateTurn('sending')
    try {
      const response = await fetch(`${api}/api/v1/feedback`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          session_id: turn.response.session_id,
          answer_ref: turn.response.answer_ref,
          rating,
          reason,
        }),
        signal: AbortSignal.timeout(8_000),
      })
      updateTurn(response.ok ? 'sent' : 'error')
    } catch {
      updateTurn('error')
    }
  }

  function startNewConversation() {
    const fresh = newThread()
    setActiveThreadId(fresh.id)
    setLiveTurns([])
    setSession(undefined)
    setQuestion('')
    setTransientAlert(null)
    setHistoryOpen(false)
    input.current?.focus()
  }

  function openThread(thread: Thread) {
    setActiveThreadId(thread.id)
    setLiveTurns(thread.turns)
    setSession(thread.sessionId)
    setTransientAlert(null)
    setHistoryOpen(false)
  }

  function deleteThread(threadId: string) {
    setThreads(prev => {
      const next = prev.filter(item => item.id !== threadId)
      saveThreads(next)
      return next
    })
    if (activeThreadId === threadId) {
      startNewConversation()
    }
  }

  const starters = sourceScope === 'fixture' ? [
    { glyph: '↔', label: 'Compare accounts', question: 'Compare Juniper Savings and Maple Savings' },
    { glyph: '₹', label: 'Find low balance options', question: 'I have Rs. 1500 monthly. Which account balance can I satisfy?' },
    { glyph: '✓', label: 'Check eligibility', question: 'Am I eligible for Juniper Savings for an urban branch and online application?' },
    { glyph: '≡', label: 'Fees & statements', question: 'What is the monthly minimum balance for Maple Savings?' },
  ] : [
    { glyph: '₹', label: 'AU LIT annual fee', question: 'What is the annual fee for AU LIT credit card?' },
    { glyph: '✓', label: 'AU LIT joining fee', question: 'What is the joining fee for AU LIT credit card?' },
    { glyph: '↔', label: 'Value Savings balance', question: 'What is the minimum monthly balance for AU Value Savings Account?' },
    { glyph: '≡', label: 'Value Savings eligibility', question: 'Am I eligible for AU Value Savings Account?' },
  ]

  const scopeBadge = sourceScope === 'fixture' ? 'Illustrative dataset' : sourceScope === 'approved' ? 'Verified sources' : 'Connecting…'
  const closeWidget = () => window.parent.postMessage('au-compass:close', '*')
  const prefillQuestion = (value: string) => { setQuestion(value); input.current?.focus() }

  if (embedded) {
    return (
      <main className="widget-shell embedded">
        <header className="widget-header">
          <div className="widget-brand">
            <span className="brand-mark" aria-hidden="true"><span /></span>
            <div>
              <strong>AU Compass</strong>
              <span className="widget-subtitle">{scopeBadge}</span>
            </div>
          </div>
          <div className="widget-actions">
            <label className="language-control"><span>Language</span>
              <select aria-label="Language" value={language} onChange={event => setLanguage(event.target.value as Language | 'auto')}>
                <option value="auto">Auto</option><option value="en">EN</option><option value="hi" lang="hi">हि</option><option value="hinglish">Hinglish</option>
              </select>
            </label>
            <button type="button" className="icon-button" aria-label="Start a new conversation" title="New chat" onClick={startNewConversation}>＋</button>
            {window.parent !== window && <button type="button" className="icon-button widget-close" aria-label="Close banking assistant" onClick={closeWidget}>×</button>}
          </div>
        </header>

        <div className="widget-body">
          {api === null && <p role="alert" className="message-error">This widget API origin is unavailable.</p>}
          {welcome ? (
            <section className="widget-welcome">
              <h1>How can I help with your banking today?</h1>
              <p>Ask in English, Hindi, or Hinglish for verified terms, balances, fees, and comparisons.</p>
              {sourceScope !== null && <div className="widget-starters">
                {starters.slice(0, 3).map(s => (
                  <button key={s.label} type="button" onClick={() => prefillQuestion(s.question)}>
                    <strong>{s.label}</strong>
                    <span>{s.question}</span>
                  </button>
                ))}
              </div>}
            </section>
          ) : (
            <div className="message-stream" lang={display === 'hi' ? 'hi' : 'en'}>
              <div className="thread-list">
                {liveTurns.map((turn, idx) => (
                  <article key={turn.id} className="chat-turn">
                    <div className="user-bubble"><p>{turn.question}</p></div>
                    {turn.error && <p role="alert" className="message-error">{turn.error}</p>}
                    {turn.response && (
                      <div className="assistant-bubble">
                        <Answer
                          turnId={turn.id}
                          data={turn.response}
                          question={turn.question}
                          heading={turn.response.status === 'answered' ? copy.answered : turn.response.status === 'clarification' ? copy.clarification : copy.abstained}
                          evidence={copy.evidence}
                        />
                        {idx === liveTurns.length - 1 && (turn.response.suggested_followups?.length ?? 0) > 0 && (
                          <div className="followup-chips">
                            {turn.response.suggested_followups!.map(chip => (
                              <button key={chip} type="button" className="chip-button" onClick={() => void submitText(chip)}>{chip}</button>
                            ))}
                          </div>
                        )}
                      </div>
                    )}
                  </article>
                ))}
                {loading && <div className="assistant-loading" role="status">{loadingStage === 1 ? copy.stage1 : copy.stage2}</div>}
                {transientAlert && <p role="alert" className="message-error">{transientAlert}</p>}
                <div ref={streamEnd} />
              </div>
            </div>
          )}
        </div>

        <div className="composer-dock widget-composer-dock" lang={display === 'hi' ? 'hi' : 'en'}>
          <form className="composer" onSubmit={onSubmit} aria-busy={loading}>
            <label htmlFor="question" className="sr-only">{activePrompt}</label>
            <textarea ref={input} id="question" value={question} maxLength={500} required
              placeholder={activePrompt} onKeyDown={onKeyDown} onChange={event => setQuestion(event.target.value)} rows={1} />
            <div className="composer-actions">
              {api !== null && voiceEnabled && <VoiceInput api={api} language={display} onTranscript={setQuestion} />}
              <button type="submit" className="primary-button ask-button" aria-label={display === 'hi' ? 'कम्पास से पूछें' : display === 'hinglish' ? 'Compass se poochhein' : 'Ask Compass'} disabled={!question.trim() || loading || api === null}>{copy.ask} <span className="send-icon" aria-hidden="true" /></button>
            </div>
          </form>
        </div>
      </main>
    )
  }

  return (
    <main className="app-shell">
      <header className="app-header">
        <div className="header-inner">
          <div className="header-left">
            <button
              type="button"
              className="secondary-button mobile-history-toggle"
              aria-expanded={historyOpen}
              aria-controls="conversation-sidebar"
              onClick={() => setHistoryOpen(prev => !prev)}
            >
              Chats {threads.length > 0 && <span className="history-count">({threads.length})</span>}
            </button>
            <Brand />
          </div>
          <div className="header-actions">
            <span className="scope-tag" title="Source corpus status">{scopeBadge}</span>
            <label className="language-control"><span>Language</span>
              <select aria-label="Language" value={language} onChange={event => setLanguage(event.target.value as Language | 'auto')}>
                <option value="auto">Auto</option><option value="en">English</option><option value="hi" lang="hi">हिन्दी</option><option value="hinglish">Hinglish</option>
              </select>
            </label>
            <button type="button" className="secondary-button header-new-chat" aria-label="Start a new conversation" disabled={loading} onClick={startNewConversation}>＋ New chat</button>
          </div>
        </div>
      </header>

      <div className="workspace-grid">
        <aside id="conversation-sidebar" className={historyOpen ? 'history-sidebar is-open' : 'history-sidebar'} aria-label="Conversation history">
          <div className="sidebar-top">
            <button type="button" className="primary-button sidebar-new-btn" onClick={startNewConversation} disabled={loading}>＋ New conversation</button>
          </div>
          <div className="sidebar-threads">
            <h2>Recent conversations</h2>
            {threads.length === 0 ? (
              <p className="sidebar-empty">Your banking conversations will be saved here for easy continuation.</p>
            ) : (
              <ul className="sidebar-list">
                {threads.map(thread => (
                  <li key={thread.id} className={thread.id === activeThreadId ? 'is-active' : undefined}>
                    <button type="button" className="thread-select" onClick={() => openThread(thread)}>
                      <strong>{thread.title}</strong>
                      <span>{thread.turns.length} {thread.turns.length === 1 ? 'turn' : 'turns'}</span>
                    </button>
                    <button type="button" className="thread-delete" aria-label={`Delete ${thread.title}`} onClick={() => deleteThread(thread.id)}>×</button>
                  </li>
                ))}
              </ul>
            )}
          </div>
          <div className="sidebar-footer">
            <p>{sourceScope === 'fixture' ? 'Answers cite illustrative AU Compass banking sources.' : 'Answers cite verified knowledge sources.'}</p>
          </div>
        </aside>

        <section className={welcome ? 'conversation-pane is-welcome' : 'conversation-pane'}>
          {api === null && <p role="alert" className="message-error">This origin is unavailable.</p>}

          {welcome ? (
            <div className="welcome-stage">
              <div className="welcome-hero">
                <p className="section-kicker">Conversational banking intelligence</p>
                <h1>Clear answers on accounts, eligibility, and fees.</h1>
                <p className="welcome-lead">Ask about published terms for <strong>AU Value Savings Account</strong>, <strong>AU Fixed Deposits</strong>, and <strong>AU LIT Credit Card</strong>. Every answer cites verified sources and abstains when evidence is unavailable.</p>
              </div>
              {transientAlert && <p role="alert" className="message-error">{transientAlert}</p>}
              {sourceScope !== null && <section aria-labelledby="discover-heading" className="discovery">
                <h2 id="discover-heading">Suggested topics</h2>
                <div className="starter-grid">
                  {starters.map(starter => (
                    <button key={starter.label} type="button" onClick={() => prefillQuestion(starter.question)}>
                      <span className="starter-symbol" aria-hidden="true">{starter.glyph}</span>
                      <span><strong>{starter.label}</strong><small>{starter.question}</small></span>
                      <span className="starter-arrow" aria-hidden="true">↗</span>
                    </button>
                  ))}
                </div>
              </section>}
            </div>
          ) : (
            <div className="message-stream" lang={display === 'hi' ? 'hi' : 'en'}>
              <h1 className="sr-only">AU Compass banking assistant</h1>
              <div className="thread-list">
                {liveTurns.map((turn, idx) => (
                  <article key={turn.id} className="chat-turn">
                    <div className="user-bubble">
                      <span className="turn-author">You</span>
                      <p>{turn.question}</p>
                    </div>
                    {turn.error && <p role="alert" className="message-error">{turn.error}</p>}
                    {turn.response && (
                      <div className="assistant-bubble">
                        <Answer
                          turnId={turn.id}
                          data={turn.response}
                          question={turn.question}
                          heading={turn.response.status === 'answered' ? copy.answered : turn.response.status === 'clarification' ? copy.clarification : copy.abstained}
                          evidence={copy.evidence}
                        />
                        {turn.response.status === 'answered' && turn.response.answer_ref && (
                          <div className="follow-up answer-feedback" role="region" aria-label="Answer feedback">
                            {turn.feedback === 'sent' && <p role="status">Feedback recorded. Thank you.</p>}
                            {turn.feedback === 'error' && <p role="status" className="feedback-error">Could not record feedback.</p>}
                            {(turn.feedback === 'idle' || turn.feedback === 'sending') && <>
                              <span>Helpful?</span>
                              <button type="button" className="feedback-btn" disabled={turn.feedback === 'sending'} onClick={() => void sendFeedback(turn, 'helpful')}>Helpful</button>
                              <button type="button" className="feedback-btn" disabled={turn.feedback === 'sending'} onClick={() => {
                                const next = liveTurns.map(item => item.id === turn.id ? { ...item, feedback: 'choosing' as const } : item)
                                setLiveTurns(next)
                              }}>Not helpful</button>
                            </>}
                            {turn.feedback === 'choosing' && <>
                              <span>What was missing?</span>
                              {feedbackReasons.map(item => (
                                <button key={item.value} type="button" className="feedback-btn" onClick={() => void sendFeedback(turn, 'not_helpful', item.value)}>{item.label}</button>
                              ))}
                            </>}
                          </div>
                        )}
                        {idx === liveTurns.length - 1 && (turn.response.suggested_followups?.length ?? 0) > 0 && (
                          <div className="followup-chips" role="group" aria-label="Suggested follow-up questions">
                            {turn.response.suggested_followups!.map(chip => (
                              <button key={chip} type="button" className="chip-button" disabled={loading} onClick={() => void submitText(chip)}>{chip}</button>
                            ))}
                          </div>
                        )}
                      </div>
                    )}
                  </article>
                ))}
                {loading && <div className="assistant-loading" role="status">{loadingStage === 1 ? copy.stage1 : copy.stage2}</div>}
                {transientAlert && <p role="alert" className="message-error">{transientAlert}</p>}
                <div ref={streamEnd} />
              </div>
            </div>
          )}

          <div className="composer-dock" lang={display === 'hi' ? 'hi' : 'en'}>
            <form className="composer" onSubmit={onSubmit} aria-busy={loading}>
              <label htmlFor="question" className="sr-only">{activePrompt}</label>
              <textarea ref={input} id="question" aria-describedby="question-hint" value={question} maxLength={500} required
                placeholder={activePrompt} onKeyDown={onKeyDown} onChange={event => setQuestion(event.target.value)} rows={2} />
              <div className="composer-actions">
                {api !== null && voiceEnabled && <VoiceInput api={api} language={display} onTranscript={setQuestion} />}
                <button type="submit" className="primary-button ask-button" aria-label={display === 'hi' ? 'कम्पास से पूछें' : display === 'hinglish' ? 'Compass se poochhein' : 'Ask Compass'} disabled={!question.trim() || loading || api === null}>{copy.ask} <span className="send-icon" aria-hidden="true" /></button>
              </div>
            </form>
            <p id="question-hint">Please avoid entering account numbers, card PINs, or OTPs.</p>
          </div>
        </section>
      </div>
    </main>
  )
}

createRoot(document.getElementById('root')!).render(<StrictMode>{!embedded && parameters.get('admin') === '1' ? <Admin /> : <App />}</StrictMode>)
