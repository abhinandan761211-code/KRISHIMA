import { useState } from 'react'
import { api, ApiError } from '../api/client'
import type { ReportAcceptedType, ReportReasonValue } from '../api/types'
import { Button, ErrorBanner, Field, Sheet } from './ui'
import { formatDateTimeIST } from '../lib/format'
import { useI18n } from '../i18n/context'

const REASONS: { value: ReportReasonValue; label: string }[] = [
  { value: 'spam', label: 'Spam or unwanted commercial content' },
  { value: 'harassment', label: 'Harassment or abuse' },
  { value: 'misleading', label: 'Misleading information' },
  { value: 'other', label: 'Something else' },
]

/**
 * "Report this post" on a reader's post detail.
 *
 * Reporting is safe to repeat: the API allows one open report per reader per post and
 * answers the second attempt with the same report (200 instead of 201), which this
 * sheet shows as "You already reported this post". The confirmation never names anyone
 * else — reporter identities are only visible to moderators.
 */
export function ReportPostButton({ postId, title }: { postId: number; title: string }) {
  const { t } = useI18n()
  const [open, setOpen] = useState(false)
  const [reason, setReason] = useState<ReportReasonValue>('spam')
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [sent, setSent] = useState<ReportAcceptedType | null>(null)

  function close() {
    setOpen(false)
    setError(null)
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    if (busy) return
    setBusy(true)
    setError(null)
    try {
      setSent(await api.reportPost(postId, reason, note.trim() || null))
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : t('net.failed'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <button
        type="button"
        data-testid="report-post-open"
        className="mt-3 min-h-11 w-full rounded-lg border border-stone-300 px-3 text-sm font-medium text-stone-700 hover:bg-stone-50"
        onClick={() => {
          setSent(null)
          setNote('')
          setReason('spam')
          setOpen(true)
        }}
      >
        Report this post
      </button>

      <Sheet open={open} onClose={close} title="Report this post">
        {sent ? (
          <div className="space-y-3" data-testid="report-sent">
            <p className="rounded-lg border border-leaf-200 bg-leaf-50 p-3 text-sm text-leaf-900">
              {sent.already_reported
                ? 'You already reported this post. Our moderators will review it.'
                : 'Thank you. Your report was sent to our moderators for review.'}
            </p>
            <p className="text-xs text-stone-500">
              Reported {formatDateTimeIST(sent.created_at)}
            </p>
            <Button className="min-h-12 w-full" onClick={close}>
              Close
            </Button>
          </div>
        ) : (
          <form onSubmit={submit} className="space-y-3" data-testid="report-form">
            <p className="text-sm text-stone-600">
              You are reporting <span className="font-semibold">{title}</span>. Your name is
              only shown to moderators.
            </p>
            {error && <ErrorBanner message={error} onDismiss={() => setError(null)} />}
            <fieldset className="space-y-2">
              <legend className="text-sm font-medium text-stone-800">Why are you reporting it?</legend>
              {REASONS.map((r) => (
                <label
                  key={r.value}
                  className="flex min-h-11 items-center gap-2 rounded-lg border border-stone-300 px-3 text-sm text-stone-800 has-[:checked]:border-leaf-600 has-[:checked]:bg-leaf-50"
                >
                  <input
                    type="radio"
                    name="reason"
                    value={r.value}
                    checked={reason === r.value}
                    onChange={() => setReason(r.value)}
                    data-testid={`report-reason-${r.value}`}
                  />
                  {r.label}
                </label>
              ))}
            </fieldset>
            <Field label="Anything else? (optional)">
              <textarea
                className="block min-h-24 w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-base text-stone-900 shadow-sm focus:border-leaf-500 focus:outline-none focus:ring-2 focus:ring-leaf-300"
                maxLength={500}
                value={note}
                onChange={(e) => setNote(e.target.value)}
                placeholder="Add a short note for the moderators"
                data-testid="report-note"
              />
            </Field>
            <Button
              type="submit"
              className="min-h-12 w-full"
              disabled={busy}
              data-testid="report-submit"
            >
              {busy ? 'Sending…' : 'Send report'}
            </Button>
          </form>
        )}
      </Sheet>
    </>
  )
}
