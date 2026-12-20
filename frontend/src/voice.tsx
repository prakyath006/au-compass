import { useEffect, useRef, useState } from 'react'

type SpeechLang = 'en-IN' | 'hi-IN'

interface SpeechRecognitionAlternativeLike {
  transcript: string
}

interface SpeechRecognitionResultLike {
  isFinal: boolean
  0: SpeechRecognitionAlternativeLike
}

interface SpeechRecognitionEventLike {
  resultIndex: number
  results: ArrayLike<SpeechRecognitionResultLike>
}

interface SpeechRecognitionErrorEventLike {
  error: string
}

interface SpeechRecognitionLike {
  lang: string
  continuous: boolean
  interimResults: boolean
  maxAlternatives: number
  processLocally?: boolean
  onstart: (() => void) | null
  onresult: ((event: SpeechRecognitionEventLike) => void) | null
  onerror: ((event: SpeechRecognitionErrorEventLike) => void) | null
  onend: (() => void) | null
  start: () => void
  stop: () => void
  abort: () => void
}

interface SpeechRecognitionCtor {
  new (): SpeechRecognitionLike
  available?: (options: { langs: string[]; processLocally?: boolean }) => Promise<string>
}

function getSpeechCtor(): SpeechRecognitionCtor | null {
  const w = window as unknown as {
    SpeechRecognition?: SpeechRecognitionCtor
    webkitSpeechRecognition?: SpeechRecognitionCtor
  }
  return w.SpeechRecognition ?? w.webkitSpeechRecognition ?? null
}

function defaultSpeechLang(language: 'en' | 'hi' | 'hinglish'): SpeechLang {
  return language === 'hi' ? 'hi-IN' : 'en-IN'
}

export function VoiceInput({
  language,
  onTranscript,
}: {
  language: 'en' | 'hi' | 'hinglish'
  onTranscript: (text: string) => void
}) {
  const [speechLang, setSpeechLang] = useState<SpeechLang>(() => defaultSpeechLang(language))
  const [listening, setListening] = useState(false)
  const [needsConsent, setNeedsConsent] = useState(false)
  const [message, setMessage] = useState('')
  const [usingLocal, setUsingLocal] = useState<boolean | null>(null)
  const recognitionRef = useRef<SpeechRecognitionLike | null>(null)

  useEffect(() => {
    if (!listening) setSpeechLang(defaultSpeechLang(language))
  }, [language, listening])

  useEffect(() => () => {
    try { recognitionRef.current?.abort() } catch { /* ignore */ }
  }, [])

  function friendlyError(code: string): string {
    switch (code) {
      case 'not-allowed':
      case 'service-not-allowed':
        return 'Microphone permission denied. Allow access in your browser or type below.'
      case 'audio-capture':
        return 'No microphone detected. Check your device or type your question below.'
      case 'no-speech':
        return 'No speech detected. Tap the microphone and try again, or type below.'
      case 'network':
        return 'Browser speech service is unavailable. Please type your question below.'
      case 'aborted':
        return 'Voice input cancelled. You can try again or type below.'
      case 'language-not-supported':
        return `Selected language (${speechLang}) is unavailable in this browser. Switch language or type below.`
      default:
        return 'Voice input could not complete. Please type your question below.'
    }
  }

  function beginRecognition(ctor: SpeechRecognitionCtor, localOnly: boolean) {
    try {
      const recognition = new ctor()
      recognition.lang = speechLang
      recognition.continuous = false
      recognition.interimResults = true
      recognition.maxAlternatives = 1
      if (localOnly && 'processLocally' in recognition) {
        recognition.processLocally = true
      }
      setUsingLocal(localOnly)
      setNeedsConsent(false)
      setMessage(
        localOnly
          ? `Listening locally (${speechLang})… speak now. Review before pressing Send.`
          : `Listening via browser speech service (${speechLang})… review before pressing Send.`
      )

      recognition.onstart = () => setListening(true)

      recognition.onresult = (event) => {
        let finalText = ''
        let interimText = ''
        for (let i = event.resultIndex; i < event.results.length; i++) {
          const chunk = event.results[i]?.[0]?.transcript ?? ''
          if (event.results[i]?.isFinal) finalText += chunk
          else interimText += chunk
        }
        const combined = finalText.trim() || interimText.trim()
        if (combined) {
          // Populate composer only; never auto-submit.
          onTranscript(combined)
        }
        if (finalText.trim()) {
          setMessage('Transcript ready in the box below. Edit if needed, then press Send.')
        }
      }

      recognition.onerror = (event) => {
        setListening(false)
        setMessage(friendlyError(event.error))
      }

      recognition.onend = () => {
        setListening(false)
        recognitionRef.current = null
      }

      recognitionRef.current = recognition
      recognition.start()
    } catch {
      setListening(false)
      setMessage('Could not start browser speech recognition. Please type your question below.')
    }
  }

  async function onMicClick() {
    if (listening) {
      try { recognitionRef.current?.stop() } catch { /* ignore */ }
      setListening(false)
      setMessage('Voice input stopped. Review your text and press Send.')
      return
    }

    const ctor = getSpeechCtor()
    if (!ctor) {
      setMessage('Voice input is not supported in this browser (try Chrome or Edge). You can type below.')
      return
    }

    // Prefer on-device recognition when browser exposes availability() and confirms local pack.
    if (typeof ctor.available === 'function') {
      try {
        const status = await ctor.available({ langs: [speechLang], processLocally: true })
        if (status === 'available') {
          beginRecognition(ctor, true)
          return
        }
      } catch {
        // Fall through to explicit consent prompt — never silently switch to remote.
      }
    }

    // Remote/browser-managed speech recognition requires explicit user disclosure and consent.
    setNeedsConsent(true)
    setMessage('')
  }

  function acceptRemoteConsent() {
    const ctor = getSpeechCtor()
    if (!ctor) {
      setNeedsConsent(false)
      setMessage('Voice input is not supported in this browser. You can type below.')
      return
    }
    beginRecognition(ctor, false)
  }

  return (
    <div className="voice-control">
      <select
        aria-label="Voice recognition language"
        className="voice-lang-select"
        value={speechLang}
        disabled={listening}
        onChange={event => {
          setSpeechLang(event.target.value as SpeechLang)
          setNeedsConsent(false)
        }}
      >
        <option value="en-IN">en-IN</option>
        <option value="hi-IN">hi-IN</option>
      </select>
      <button
        type="button"
        className={listening ? 'mic-button is-recording' : 'mic-button'}
        aria-label={listening ? 'Stop voice input' : 'Start voice input'}
        aria-pressed={listening}
        title={listening ? 'Stop listening' : 'Speak into browser (never uploaded to AU Compass)'}
        onClick={() => { void onMicClick() }}
      >
        <span className="mic-icon" aria-hidden="true" />
        <span>{listening ? 'Stop' : 'Voice'}</span>
      </button>
      {needsConsent && (
        <div className="voice-consent" role="dialog" aria-label="Voice privacy notice">
          <span>
            On-device recognition is unavailable for {speechLang} in this browser. Your browser&apos;s built-in speech
            service may process audio externally (AU Compass never receives audio). Do not speak PAN, account numbers, PINs, or OTPs.
          </span>
          <button type="button" className="transcribe-chip" onClick={acceptRemoteConsent}>Allow &amp; Listen</button>
          <button type="button" className="chip-button" onClick={() => setNeedsConsent(false)}>Cancel</button>
        </div>
      )}
      {message && (
        <p className="voice-status" aria-live="polite" data-local={usingLocal === null ? undefined : String(usingLocal)}>
          {message}
        </p>
      )}
    </div>
  )
}
