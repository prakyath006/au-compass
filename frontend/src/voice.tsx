import { useEffect, useRef, useState } from 'react'

async function pcmWave(clip: Blob) {
  const sampleRate = 16000
  const decoder = new OfflineAudioContext(1, 1, sampleRate)
  const decoded = await decoder.decodeAudioData(await clip.arrayBuffer())
  if (!decoded.length || decoded.duration > 20) throw new Error('Invalid audio duration')
  const mixer = new OfflineAudioContext(1, decoded.length, sampleRate)
  const track = mixer.createBufferSource()
  track.buffer = decoded
  track.connect(mixer.destination)
  track.start()
  const samples = (await mixer.startRendering()).getChannelData(0)
  const wave = new ArrayBuffer(44 + samples.length * 2)
  const header = new DataView(wave)
  new Uint8Array(wave).set(new TextEncoder().encode('RIFF    WAVEfmt '))
  new Uint8Array(wave).set(new TextEncoder().encode('data'), 36)
  header.setUint32(4, wave.byteLength - 8, true)
  header.setUint32(16, 16, true)
  header.setUint16(20, 1, true)
  header.setUint16(22, 1, true)
  header.setUint32(24, sampleRate, true)
  header.setUint32(28, sampleRate * 2, true)
  header.setUint16(32, 2, true)
  header.setUint16(34, 16, true)
  header.setUint32(40, samples.length * 2, true)
  for (let i = 0; i < samples.length; i++) {
    header.setInt16(44 + i * 2, Math.round(Math.max(-1, Math.min(1, samples[i])) * 32767), true)
  }
  return new Blob([wave], { type: 'audio/wav' })
}

export function VoiceInput({ api, language, onTranscript }: { api: string; language: 'en' | 'hi' | 'hinglish'; onTranscript: (text: string) => void }) {
  const [message, setMessage] = useState('')
  const [recording, setRecording] = useState(false)
  const [audio, setAudio] = useState<Blob | null>(null)
  const [pending, setPending] = useState(false)
  const active = useRef<MediaRecorder | null>(null)
  const timer = useRef<number | undefined>(undefined)
  const copy = {
    en: ['Voice input', 'Stop', 'Transcribe', 'Listening… tap Stop when done.'],
    hi: ['आवाज़ से पूछें', 'रोकें', 'लिप्यंतरण करें', 'सुन रहा है… पूरा होने पर रोकें।'],
    hinglish: ['Voice input', 'Rokein', 'Transcribe karein', 'Sun raha hoon… complete hone par rokein.'],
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
        setMessage(exceeded ? 'Recording was too long. Please type your question.' : 'Clip ready. Tap Transcribe to convert to text.')
      }
      active.current = recorder
      setAudio(null)
      recorder.start(250)
      setRecording(true)
      setMessage(copy[3])
      timer.current = window.setTimeout(stop, 15_000)
    } catch {
      stream?.getTracks().forEach(track => track.stop())
      setMessage('Microphone unavailable or permission denied. You can type below.')
    } finally {
      setPending(false)
    }
  }

  async function transcribe() {
    if (!audio) return
    setPending(true)
    setMessage('Transcribing audio…')
    try {
      const response = await fetch(`${api}/api/v1/voice`, { method: 'POST', body: await pcmWave(audio), signal: AbortSignal.timeout(15_000) })
      const result = await response.json()
      if (response.ok && result.status === 'transcribed' && typeof result.text === 'string') {
        onTranscript(result.text)
        setMessage('Transcribed. Review and send when ready.')
      } else setMessage(result.status === 'transcription_unavailable' || result.status === 'audio_too_long'
        ? 'Voice transcription could not process that clip. Please type instead.'
        : 'Could not transcribe clearly. Please try again or type.')
    } catch {
      setMessage('Voice input is not enabled in this demo. Please type your question.')
    } finally {
      setAudio(null)
      setPending(false)
    }
  }

  return <div className="voice-control">
    <button
      type="button"
      disabled={pending}
      className={recording ? 'mic-button is-recording' : 'mic-button'}
      aria-label={recording ? 'Stop recording' : 'Start recording'}
      title={recording ? copy[1] : copy[0]}
      onClick={recording ? stop : start}
    >
      <span className="mic-icon" aria-hidden="true" />
      <span>{recording ? copy[1] : copy[0]}</span>
    </button>
    {audio && <button type="button" disabled={pending} onClick={transcribe} className="transcribe-chip">{copy[2]}</button>}
    {message && <p className="voice-status" aria-live="polite">{message}</p>}
  </div>
}
