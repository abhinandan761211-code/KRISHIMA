import { useEffect, useRef, useState } from 'react'
import { api, ApiError } from '../api/client'
import type { VoiceDraftResponse } from '../api/types'
import { Button, ErrorBanner, Loading } from './ui'

/** 60 s / 10 MB, mirroring the server limits. */
const MAX_SECONDS = 60
const MAX_BYTES = 10 * 1024 * 1024

type RecorderState = 'idle' | 'recording' | 'recorded' | 'sending'

/**
 * "Record voice" for the listing form.
 *
 * Record -> stop -> replay -> (re-record) -> use. The clip is only sent when the
 * Farmer presses "Use this recording", so a bad take costs nothing.
 *
 * Manual entry stays available throughout: every failure here (no mic, permission
 * denied, unsupported codec, too long/large, provider error) shows a message and
 * leaves the form editable rather than blocking the listing.
 */
export function VoiceRecorder({
  onSuggestions,
  onClose,
}: {
  onSuggestions: (draft: VoiceDraftResponse) => void
  onClose: () => void
}) {
  const [state, setState] = useState<RecorderState>('idle')
  const [seconds, setSeconds] = useState(0)
  const [error, setError] = useState<string | null>(null)
  const [audioUrl, setAudioUrl] = useState<string | null>(null)
  const [mime, setMime] = useState<string>('audio/webm')
  // Browser cannot record at all (no MediaRecorder) — hides the record button.
  const [unsupported, setUnsupported] = useState(false)
  // The browser has a recorder, but the microphone could not be opened
  // (permission denied, missing device, insecure context).
  const [micBlocked, setMicBlocked] = useState(false)

  const recorderRef = useRef<MediaRecorder | null>(null)
  const chunksRef = useRef<Blob[]>([])
  const blobRef = useRef<Blob | null>(null)
  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const timerRef = useRef<number | null>(null)
  const streamRef = useRef<MediaStream | null>(null)

  const supported =
    typeof navigator !== 'undefined' &&
    Boolean(navigator.mediaDevices?.getUserMedia) &&
    typeof window !== 'undefined' &&
    'MediaRecorder' in window

  /** Preferred container per platform; iOS Safari only records mp4/aac. */
  function pickMime(): string {
    const candidates = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg']
    for (const m of candidates) {
      if (typeof MediaRecorder !== 'undefined' && MediaRecorder.isTypeSupported?.(m)) return m
    }
    return ''
  }

  function cleanup() {
    if (timerRef.current) window.clearInterval(timerRef.current)
    timerRef.current = null
    streamRef.current?.getTracks().forEach((t) => t.stop())
    streamRef.current = null
  }

  useEffect(() => cleanup, [])

  useEffect(() => {
    return () => {
      if (audioUrl) URL.revokeObjectURL(audioUrl)
    }
  }, [audioUrl])

  async function startRecording() {
    setError(null)
    // A new attempt always re-offers the record button if the device works, so a
    // transient failure never permanently hides it.
    setMicBlocked(false)
    if (!supported) {
      setUnsupported(true)
      setError(
        'This browser cannot record audio. You can upload a recording file or fill the form manually.',
      )
      return
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
      streamRef.current = stream
      const chosen = pickMime()
      const recorder = chosen ? new MediaRecorder(stream, { mimeType: chosen }) : new MediaRecorder(stream)
      recorderRef.current = recorder
      chunksRef.current = []
      setMime(recorder.mimeType || 'audio/webm')

      recorder.ondataavailable = (e) => {
        if (e.data.size > 0) chunksRef.current.push(e.data)
      }
      recorder.onstop = () => {
        cleanup()
        const blob = new Blob(chunksRef.current, { type: recorder.mimeType || 'audio/webm' })
        if (blob.size === 0) {
          setError('Nothing was recorded. Please try again.')
          setState('idle')
          return
        }
        if (blob.size > MAX_BYTES) {
          setError(
            `That recording is ${(blob.size / (1024 * 1024)).toFixed(1)} MB. The limit is 10 MB — please record a shorter clip.`,
          )
          setState('idle')
          return
        }
        blobRef.current = blob
        if (audioUrl) URL.revokeObjectURL(audioUrl)
        setAudioUrl(URL.createObjectURL(blob))
        setState('recorded')
      }

      recorder.start()
      setState('recording')
      setSeconds(0)
      timerRef.current = window.setInterval(() => {
        setSeconds((s) => {
          if (s + 1 >= MAX_SECONDS) {
            recorder.stop()
            return MAX_SECONDS
          }
          return s + 1
        })
      }, 1000)
    } catch (err) {
      cleanup()
      setState('idle')
      setMicBlocked(true)
      const name = err instanceof DOMException ? err.name : ''
      if (name === 'NotAllowedError' || name === 'SecurityError' || name === 'PermissionDeniedError') {
        setError(
          "Microphone access was denied. Allow the microphone in your browser settings, upload an audio clip, or type the listing manually.",
        )
      } else if (name === 'NotFoundError' || name === 'DevicesNotFoundError') {
        setError('No microphone was found. Upload an audio clip, or fill the form manually.')
      } else if (name === 'NotReadableError' || name === 'TrackStartError') {
        setError(
          'The microphone is busy in another app. Close it and try again, upload an audio clip, or fill the form manually.',
        )
      } else if (name === 'OverconstrainedError' || name === 'ConstraintNotSatisfiedError') {
        setError(
          'No usable microphone is available. Connect one, upload an audio clip, or fill the form manually.',
        )
      } else if (name === 'InvalidStateError') {
        // The page is served over plain HTTP on a non-local origin: the browser
        // withholds getUserMedia entirely.
        setError(
          'This page cannot use the microphone. Open KRISHIMA over HTTPS, upload an audio clip, or type the listing manually.',
        )
      } else {
        setError(
          'Could not start recording. Upload an audio clip, or fill the form manually.',
        )
      }
    }
  }

  function stopRecording() {
    if (recorderRef.current && recorderRef.current.state !== 'inactive') {
      recorderRef.current.stop()
    }
  }

  /** Accept a pre-recorded clip (mic blocked, or a browser without MediaRecorder). */
  function acceptFile(file: File | null) {
    setError(null)
    if (!file) return
    const type = (file.type || '').toLowerCase()
    const looksAudio =
      type.startsWith('audio/') || /\.(webm|ogg|oga|mp3|m4a|mp4|wav|aac)$/i.test(file.name)
    if (!looksAudio) {
      setError('Please choose an audio file (webm, mp3, m4a, wav or ogg).')
      return
    }
    if (file.size > MAX_BYTES) {
      setError(
        `That file is ${(file.size / (1024 * 1024)).toFixed(1)} MB. The limit is 10 MB — please choose a shorter clip.`,
      )
      return
    }
    if (file.size === 0) {
      setError('That file is empty. Please choose another recording.')
      return
    }
    cleanup()
    blobRef.current = file
    setMime(file.type || 'audio/webm')
    if (audioUrl) URL.revokeObjectURL(audioUrl)
    setAudioUrl(URL.createObjectURL(file))
    setState('recorded')
  }

  /** Re-open the mic after an earlier failure, before a fresh attempt. */
  function retryMicrophone() {
    setMicBlocked(false)
    setError(null)
    void startRecording()
  }

  function discard() {
    cleanup()
    if (audioUrl) URL.revokeObjectURL(audioUrl)
    setAudioUrl(null)
    blobRef.current = null
    setSeconds(0)
    setState('idle')
  }

  async function send() {
    if (!blobRef.current) return
    setError(null)
    setState('sending')
    try {
      const ext = mime.includes('mp4') ? 'm4a' : mime.includes('ogg') ? 'ogg' : 'webm'
      const draft = await api.voiceListingDraft(blobRef.current, `voice.${ext}`)
      onSuggestions(draft)
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.status === 413) {
          setError('The recording is too long or too large. Please record a shorter clip.')
        } else if (err.status === 415) {
          setError('That audio format is not supported. Please re-record, or fill the form manually.')
        } else if (err.status === 503) {
          setError(
            'Voice transcription is not available right now. You can still fill the form manually.',
          )
        } else if (err.status === 504 || err.status === 502) {
          setError(`${err.detail} You can still fill the form manually.`)
        } else {
          setError(err.userMessage)
        }
      } else {
        setError('Could not transcribe the recording. You can still fill the form manually.')
      }
      setState('recorded')
    }
  }

  return (
    <div className="rounded-lg border border-stone-200 p-3">
      <div className="flex items-center justify-between">
        <p className="text-sm font-semibold text-stone-800">Voice draft (Hindi / Hinglish)</p>
        <button className="text-xs text-stone-500 underline" onClick={onClose}>
          Close
        </button>
      </div>
      <p className="mt-0.5 text-xs text-stone-500">
        Say the crop, quantity, price and district — for example:{' '}
        <em>“बीस क्विंटल प्याज, नासिक, अठारह रुपये किलो”</em>
      </p>

      {error && (
        <div className="mt-2">
          <ErrorBanner message={error} onDismiss={() => setError(null)} />
        </div>
      )}

      {!supported && (
        <p className="mt-2 rounded bg-amber-50 p-2 text-xs text-amber-800">
          Recording is not supported in this browser. Use a supported browser, or type the
          listing manually.
        </p>
      )}

      {state === 'recording' && (
        <div className="mt-3 flex items-center gap-3">
          <span className="flex h-3 w-3 animate-pulse rounded-full bg-red-500" aria-hidden />
          <span className="text-sm font-medium text-stone-700">
            Recording… {seconds}s / {MAX_SECONDS}s
          </span>
          <Button className="ml-auto" variant="danger" onClick={stopRecording}>
            Stop
          </Button>
        </div>
      )}

      {state === 'recorded' && audioUrl && (
        <div className="mt-3 space-y-2">
          <p className="text-xs font-medium text-stone-600">Review your recording</p>
          <audio src={audioUrl} controls className="w-full" data-testid="voice-preview" />
          <div className="flex gap-2">
            <Button variant="secondary" className="flex-1" onClick={discard}>
              Re-record
            </Button>
            <Button className="flex-1" onClick={() => void send()}>
              Use this recording
            </Button>
          </div>
        </div>
      )}

      {state === 'sending' && <Loading label="Transcribing your recording…" />}

      {state === 'idle' && (
        <div className="mt-3 space-y-2">
          {supported && !unsupported && !micBlocked && (
            <Button className="w-full" onClick={() => void startRecording()}>
              🎙 Record voice
            </Button>
          )}
          {supported && !unsupported && micBlocked && (
            <Button className="w-full" onClick={retryMicrophone}>
              Try the microphone again
            </Button>
          )}
          <Button
            variant="secondary"
            className="w-full"
            onClick={() => fileInputRef.current?.click()}
          >
            Upload an audio clip instead
          </Button>
          <input
            ref={fileInputRef}
            type="file"
            accept="audio/*,.webm,.ogg,.mp3,.m4a,.wav,.mp4"
            aria-label="Audio file"
            data-testid="voice-file-input"
            className="sr-only"
            onChange={(e) => {
              acceptFile(e.target.files?.[0] ?? null)
              e.target.value = ''
            }}
          />
        </div>
      )}
    </div>
  )
}
