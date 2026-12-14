import { useEffect, useRef, useState } from 'react'

export function VoiceInput({ api, language, onTranscript }: { api: string; language: 'en' | 'hi' | 'hinglish'; onTranscript: (text: string) => void }) {
  const [message, setMessage] = useState('')
  const [recording, setRecording] = useState(false)
  const [audio, setAudio] = useState<Blob | null>(null)
  const [pending, setPending] = useState(false)
  const active = useRef<MediaRecorder | null>(null)
  const timer = useRef<number | undefined>(undefined)
  const copy = {
    en: ['Start recording', 'Stop recording', 'Request transcription', 'Recording. You can stop at any time.'],
    hi: ['रिकॉर्डिंग शुरू करें', 'रिकॉर्डिंग रोकें', 'लिप्यंतरण का अनुरोध करें', 'रिकॉर्डिंग जारी है। आप कभी भी रोक सकते हैं।'],
    hinglish: ['Recording shuru karein', 'Recording rokein', 'Transcript maangein', 'Recording chal rahi hai. Aap kabhi bhi rok sakte hain.'],
  }[language]

  useEffect(() => () => {
    window.clearTimeout(timer.current)
    active.current?.stream.getTracks().forEach(track => track.stop())
  }, [])

  function stop() {
    if (active.current?.state === 'recording') active.current.stop()
  }

  async function start() {
    setPending(true)
    let stream: MediaStream | undefined
    try {
      if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') throw new Error()
      stream = await navigator.mediaDevices.getUserMedia({ audio: true })
      const type = ['audio/webm;codecs=opus', 'audio/ogg;codecs=opus'].find(value => MediaRecorder.isTypeSupported(value))
      if (!type) throw new Error()
      const recorder = new MediaRecorder(stream, { mimeType: type })
      const chunks: Blob[] = []
      let size = 0
      let exceeded = false
      recorder.ondataavailable = event => {
        size += event.data.size
        if (size > 1_000_000) {
          exceeded = true
          stop()
        } else if (event.data.size) chunks.push(event.data)
      }
      recorder.onstop = () => {
        window.clearTimeout(timer.current)
        recorder.stream.getTracks().forEach(track => track.stop())
        setRecording(false)
        setAudio(exceeded || !size ? null : new Blob(chunks, { type: type.split(';')[0] }))
        setMessage(exceeded ? 'Recording is too large. Use manual input.' : 'Recording stopped. It has not been sent.')
      }
      active.current = recorder
      setAudio(null)
      recorder.start(250)
      setRecording(true)
      setMessage(copy[3])
      timer.current = window.setTimeout(stop, 15_000)
    } catch {
      stream?.getTracks().forEach(track => track.stop())
      setMessage('Microphone unavailable or permission denied. Use manual input.')
    } finally {
      setPending(false)
    }
  }

  async function transcribe() {
    if (!audio) return
    setPending(true)
    try {
      const response = await fetch(`${api}/api/v1/voice`, { method: 'POST', body: audio, signal: AbortSignal.timeout(8000) })
      const result = await response.json()
      if (response.ok && result.status === 'transcribed' && typeof result.text === 'string') {
        onTranscript(result.text)
        setMessage('Review the transcribed question before sending.')
      } else setMessage(result.status === 'transcription_unavailable'
        ? 'Transcription is unavailable. Use manual input.' : 'The recording could not be processed. Use manual input.')
    } catch {
      setMessage('Voice service unavailable. Use manual input.')
    } finally {
      setAudio(null)
      setPending(false)
    }
  }

  return <div className="voice-control">
    <button type="button" disabled={pending} className="secondary-button" onClick={recording ? stop : start}>
      {!recording && <span className="mic-icon" aria-hidden="true" />}{recording ? copy[1] : copy[0]}
    </button>
    {audio && <button type="button" disabled={pending} onClick={transcribe} className="secondary-button">{copy[2]}</button>}
    {message && <p aria-live="polite">{message}</p>}
  </div>
}
