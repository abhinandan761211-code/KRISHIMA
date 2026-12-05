import { useRef, useState } from 'react'
import { api, ApiError } from '../api/client'
import type { DeliveryOutcome, ProofUploadTicketType } from '../api/types'
import { Button, ErrorBanner, Field, Input } from './ui'
import { useI18n } from '../i18n/context'

/**
 * "Mark delivered" with optional proof (Phase 11).
 *
 * The transporter may attach a short note and/or one photo. The photo is uploaded
 * **before** delivery is recorded: the API issues a signed URL for a server-chosen path
 * in a private bucket, the browser PUTs the JPEG/PNG/WebP there directly, and the
 * delivery request then carries only that path. The API re-checks the stored object
 * (size and real image header), so a client cannot point the proof at some other file.
 *
 * Both attachments are optional; a plain tap still delivers. A failed upload never
 * blocks the delivery — the driver can deliver without the photo.
 */
export function DeliveryProofForm({
  shipmentId,
  busy,
  onDeliver,
}: {
  shipmentId: number
  busy: boolean
  onDeliver: (outcome?: DeliveryOutcome) => void
}) {
  const { t } = useI18n()
  const [note, setNote] = useState('')
  const [ticket, setTicket] = useState<ProofUploadTicketType | null>(null)
  const [uploading, setUploading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const fileRef = useRef<HTMLInputElement>(null)

  async function choosePhoto(file: File) {
    if (uploading) return
    setError(null)
    if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type)) {
      setError(t('proof.uploadFailed'))
      return
    }
    setUploading(true)
    try {
      const issued = await api.proofUploadUrl(shipmentId, file.type)
      const put = await fetch(issued.upload_url, {
        method: 'PUT',
        headers: { 'Content-Type': file.type },
        body: file,
      })
      if (!put.ok) throw new Error(`upload ${put.status}`)
      setTicket(issued)
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : t('proof.uploadFailed'))
      setTicket(null)
    } finally {
      setUploading(false)
    }
  }

  return (
    <div className="mt-3 rounded-lg border border-stone-200 bg-stone-50 p-3" data-testid="delivery-proof-form">
      <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-stone-500">
        {t('proof.title')} <span className="font-normal normal-case">({t('common.optional')})</span>
      </p>
      {error && <ErrorBanner message={error} onDismiss={() => setError(null)} />}
      <Field label={t('proof.note')}>
        <Input
          value={note}
          onChange={(e) => setNote(e.target.value)}
          maxLength={500}
          placeholder={t('proof.notePlaceholder')}
          data-testid="proof-note-input"
        />
      </Field>

      <div className="mt-2 flex items-center gap-2">
        <input
          ref={fileRef}
          type="file"
          accept="image/jpeg,image/png,image/webp"
          capture="environment"
          className="hidden"
          data-testid="proof-photo-input"
          onChange={(e) => {
            const file = e.target.files?.[0]
            if (file) void choosePhoto(file)
          }}
        />
        <Button
          type="button"
          variant="secondary"
          className="min-h-11 flex-1"
          disabled={uploading || busy}
          data-testid="proof-add-photo"
          onClick={() => fileRef.current?.click()}
        >
          {uploading ? t('proof.uploading') : ticket ? t('proof.photoChosen') : t('proof.addPhoto')}
        </Button>
      </div>

      <Button
        className="mt-2 min-h-12 w-full"
        disabled={busy || uploading}
        data-testid="deliver-with-proof"
        onClick={() =>
          onDeliver({ note: note.trim() || null, proofPath: ticket?.storage_path ?? null })
        }
      >
        {busy ? t('step.updating') : t('step.delivered')}
      </Button>
    </div>
  )
}
