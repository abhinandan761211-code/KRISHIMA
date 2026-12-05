import { useState } from 'react'
import { api, ApiError } from '../api/client'
import type { ReportReviewType } from '../api/types'
import { Button, Card, EmptyState, ErrorBanner, Loading, SectionTitle } from '../components/ui'
import { formatDateTimeIST, titleCase } from '../lib/format'
import { useQuery } from '../lib/useQuery'

/**
 * Moderation desk (Phase 12) — configured moderators only.
 *
 * The API is the authority (every route checks `MODERATOR_USER_IDS` and answers 403
 * otherwise); this page additionally says so plainly to anyone else who lands here.
 *
 * A report can be **dismissed** (post untouched) or the post can be **hidden** (it leaves
 * the Learn feed, search and reader detail, and its video stops issuing playback URLs).
 * A hidden post can be **restored**. Every decision records the moderator, the reason and
 * the time on the server, and the author is notified.
 *
 * All text is English.
 */

const REASON_LABEL: Record<string, string> = {
  spam: 'Spam or unwanted commercial content',
  harassment: 'Harassment or abuse',
  misleading: 'Misleading information',
  other: 'Something else',
}

const STATUS_FILTERS = [
  { value: 'open', label: 'Open' },
  { value: 'actioned', label: 'Actioned' },
  { value: 'dismissed', label: 'Dismissed' },
]

export function ModerationPage() {
  const [status, setStatus] = useState('open')
  const reports = useQuery(() => api.moderationReports({ status: status || undefined, limit: 50 }), [status])

  return (
    <div data-testid="moderation-page">
      <SectionTitle>Moderation</SectionTitle>

      <div className="mb-3 flex gap-1 overflow-x-auto pb-1">
        {STATUS_FILTERS.map((f) => (
          <button
            key={f.value}
            onClick={() => setStatus(f.value)}
            aria-pressed={status === f.value}
            data-testid={`moderation-filter-${f.value}`}
            className={`min-h-10 shrink-0 rounded-full px-3 text-sm font-medium ${
              status === f.value ? 'bg-leaf-600 text-white' : 'bg-white text-stone-700 ring-1 ring-stone-200'
            }`}
          >
            {f.label}
          </button>
        ))}
      </div>

      {reports.error && (
        <ErrorBanner
          message={
            reports.error.status === 403
              ? 'Moderation is restricted to authorised moderators.'
              : reports.error.userMessage
          }
          onRetry={reports.reload}
        />
      )}
      {reports.loading && <Loading label="Loading reports…" />}
      {!reports.loading && reports.data && reports.data.items.length === 0 && (
        <div data-testid="moderation-empty">
          <EmptyState
            title={status === 'open' ? 'No open reports' : 'Nothing here'}
            description="When a reader reports a post it appears here for review."
          />
        </div>
      )}

      <ul className="space-y-3">
        {(reports.data?.items ?? []).map((r) => (
          <li key={r.id}>
            <ReportCard report={r} onChanged={reports.reload} />
          </li>
        ))}
      </ul>
    </div>
  )
}

function ReportCard({ report, onChanged }: { report: ReportReviewType; onChanged: () => void }) {
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [reason, setReason] = useState('')

  async function run(label: string, fn: () => Promise<unknown>) {
    if (busy) return
    setBusy(label)
    setError(null)
    try {
      await fn()
      onChanged()
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : 'Something went wrong. Try again.')
    } finally {
      setBusy(null)
    }
  }

  const post = report.post
  const hidden = post.moderation_status === 'hidden'
  const open = report.status === 'open'

  return (
    <Card>
      <div data-testid="moderation-report" data-report-id={report.id} data-post-id={post.id} data-status={report.status}>
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <p className="text-sm font-semibold text-stone-900">{post.title}</p>
            <p className="text-xs text-stone-600">
              Post #{post.id} · {titleCase(post.kind)} · {titleCase(post.status)} ·{' '}
              {hidden ? 'Hidden' : 'Visible'}
            </p>
          </div>
          <span className="shrink-0 rounded-full bg-stone-100 px-2 py-0.5 text-[11px] font-semibold text-stone-700">
            {titleCase(report.status)}
          </span>
        </div>

        <p className="mt-2 rounded bg-amber-50 p-2 text-sm text-amber-900">
          <span className="font-semibold">{REASON_LABEL[report.reason] ?? report.reason}</span>
          {report.note && <span className="mt-1 block text-xs text-amber-800">“{report.note}”</span>}
        </p>
        <p className="mt-1 text-xs text-stone-500">
          Reported by {report.reporter_name} ({report.reporter_email}) ·{' '}
          {formatDateTimeIST(report.created_at)}
          {report.open_reports_on_post > 1 ? ` · ${report.open_reports_on_post} open reports on this post` : ''}
        </p>
        {report.reviewed_at && (
          <p className="mt-0.5 text-xs text-stone-500">Reviewed {formatDateTimeIST(report.reviewed_at)}</p>
        )}

        {/* Preview of the reported content. */}
        <details className="mt-2 text-sm text-stone-700">
          <summary className="cursor-pointer text-xs font-medium text-stone-600">Preview post</summary>
          <p className="mt-1 whitespace-pre-wrap text-sm">{post.caption ?? post.body}</p>
        </details>

        {error && <ErrorBanner message={error} onDismiss={() => setError(null)} />}

        <div className="mt-3 space-y-2">
          <input
            className="block min-h-10 w-full rounded-lg border border-stone-300 px-3 text-sm"
            placeholder="Reason (shown to the author)"
            maxLength={240}
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            data-testid="moderation-reason"
          />
          <div className="grid grid-cols-2 gap-2">
            {open && (
              <Button
                variant="secondary"
                className="min-h-11"
                disabled={busy !== null}
                data-testid="moderation-dismiss"
                onClick={() => void run('dismiss', () => api.dismissReport(report.id))}
              >
                {busy === 'dismiss' ? 'Working…' : 'Dismiss report'}
              </Button>
            )}
            {hidden ? (
              <Button
                className={`min-h-11 ${open ? '' : 'col-span-2'}`}
                disabled={busy !== null}
                data-testid="moderation-restore"
                onClick={() => void run('restore', () => api.restorePost(post.id, reason || null))}
              >
                {busy === 'restore' ? 'Restoring…' : 'Restore post'}
              </Button>
            ) : (
              <Button
                variant="danger"
                className="min-h-11"
                disabled={busy !== null}
                data-testid="moderation-hide"
                onClick={() => void run('hide', () => api.hidePost(post.id, reason || null))}
              >
                {busy === 'hide' ? 'Hiding…' : 'Hide post'}
              </Button>
            )}
          </div>
        </div>
      </div>
    </Card>
  )
}
