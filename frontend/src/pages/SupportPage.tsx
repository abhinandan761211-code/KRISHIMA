import { useState } from 'react'
import { api, ApiError } from '../api/client'
import type { ReviewFilter } from '../api/types'
import { Button, Card, EmptyState, ErrorBanner, Loading, SectionTitle } from '../components/ui'
import { formatDateTimeIST, formatINR, formatKg } from '../lib/format'
import { useQuery } from '../lib/useQuery'
import { useI18n } from '../i18n/context'

/**
 * Pilot support desk — operator only.
 *
 * The API decides who may open this page (``SUPPORT_OPERATOR_IDS``); the route guard
 * here only avoids showing a blank screen to someone who is not an operator. Nothing
 * on this page can change an order issue: the desk is **read-only** for issues, and
 * reviewing feedback writes only ``reviewed_at``/``reviewed_by``.
 */
export function SupportPage() {
  const { t } = useI18n()
  const [tab, setTab] = useState<'feedback' | 'issues' | 'payments'>('feedback')
  const counts = useQuery(() => api.supportCounts(), [])

  return (
    <div data-testid="support-page">
      <SectionTitle>{t('support.title')}</SectionTitle>

      <div className="mb-4 grid grid-cols-2 gap-2">
        <Stat label={t('support.countUnreviewed')} value={counts.data?.unreviewed_feedback} testId="support-unreviewed" />
        <Stat label={t('support.countIssues')} value={counts.data?.open_issues} testId="support-open-issues" />
        <Stat label={t('support.countOrders')} value={counts.data?.completed_orders} testId="support-completed" />
        <Stat label={t('support.countFeedback')} value={counts.data?.feedback_total} testId="support-feedback-total" />
      </div>

      <div className="mb-4 flex rounded-lg bg-stone-200 p-1" role="tablist">
        {(['feedback', 'issues', 'payments'] as const).map((key) => (
          <button
            key={key}
            role="tab"
            aria-selected={tab === key}
            onClick={() => setTab(key)}
            className={`min-h-11 flex-1 rounded-md text-sm font-semibold ${
              tab === key ? 'bg-white text-leaf-800 shadow-sm' : 'text-stone-700'
            }`}
          >
            {key === 'feedback'
              ? t('support.tabFeedback')
              : key === 'issues'
                ? t('support.tabIssues')
                : 'Payment review'}
          </button>
        ))}
      </div>

      {tab === 'feedback' && <FeedbackDesk onReviewed={counts.reload} />}
      {tab === 'issues' && <IssueDesk />}
      {tab === 'payments' && <PaymentReviewDesk />}
    </div>
  )
}

function Stat({ label, value, testId }: { label: string; value?: number; testId: string }) {
  return (
    <div className="rounded-xl border border-stone-200 bg-white p-3">
      <p className="text-2xl font-extrabold text-stone-900" data-testid={testId}>
        {value ?? '…'}
      </p>
      <p className="text-xs font-semibold text-stone-700">{label}</p>
    </div>
  )
}

function FeedbackDesk({ onReviewed }: { onReviewed: () => void }) {
  const { t } = useI18n()
  const [review, setReview] = useState<ReviewFilter>('unreviewed')
  const [busy, setBusy] = useState<number | null>(null)
  const [error, setError] = useState<string | null>(null)
  const list = useQuery(() => api.supportFeedback({ review, limit: 50 }), [review])

  const filters: { value: ReviewFilter; label: string }[] = [
    { value: 'unreviewed', label: t('support.filterUnreviewed') },
    { value: 'reviewed', label: t('support.filterReviewed') },
    { value: 'all', label: t('support.filterAll') },
  ]

  async function markReviewed(id: number) {
    if (busy !== null) return // ignore a double tap
    setBusy(id)
    setError(null)
    try {
      await api.reviewFeedback(id)
      list.reload()
      onReviewed()
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : t('net.failed'))
    } finally {
      setBusy(null)
    }
  }

  return (
    <div>
      <div className="mb-3 flex gap-1 overflow-x-auto pb-1">
        {filters.map((f) => (
          <button
            key={f.value}
            onClick={() => setReview(f.value)}
            aria-pressed={review === f.value}
            data-testid={`review-filter-${f.value}`}
            className={`min-h-10 shrink-0 rounded-full px-3 text-sm font-medium ${
              review === f.value ? 'bg-leaf-600 text-white' : 'bg-white text-stone-700 ring-1 ring-stone-200'
            }`}
          >
            {f.label}
          </button>
        ))}
      </div>

      {error && <ErrorBanner message={error} onDismiss={() => setError(null)} />}
      {list.error && <ErrorBanner message={list.error.userMessage} onRetry={list.reload} />}
      {list.loading && <Loading label={t('common.loading')} />}
      {!list.loading && list.data && list.data.items.length === 0 && (
        <EmptyState title={t('support.tabFeedback')} description={t('support.empty')} />
      )}

      <ul className="space-y-2">
        {(list.data?.items ?? []).map((f) => (
          <li key={f.id}>
            <Card>
              <div
                data-testid="support-feedback"
                data-reviewed={f.reviewed_at ? 'true' : 'false'}
                data-id={f.id}
              >
                <p className="whitespace-pre-wrap text-sm text-stone-800">{f.message}</p>
                <p className="mt-1 text-xs text-stone-500">
                  {t('support.from')}: {f.user_name} · {f.user_email}
                  {f.role ? ` · ${f.role}` : ''}
                </p>
                <p className="mt-0.5 text-xs text-stone-500">
                  {formatDateTimeIST(f.created_at)}
                  {f.screen ? ` · ${f.screen}` : ''}
                  {f.order_id ? ` · ${t('support.order', { id: f.order_id })}` : ` · ${t('support.noOrder')}`}
                </p>
                {f.reviewed_at ? (
                  <p className="mt-2 text-xs font-medium text-leaf-800" data-testid="reviewed-at">
                    {t('support.reviewedShort', { when: formatDateTimeIST(f.reviewed_at) })}
                  </p>
                ) : (
                  <Button
                    className="mt-2 min-h-11 w-full"
                    disabled={busy !== null}
                    onClick={() => void markReviewed(f.id)}
                    data-testid="mark-reviewed"
                  >
                    {busy === f.id ? t('support.reviewing') : t('support.review')}
                  </Button>
                )}
              </div>
            </Card>
          </li>
        ))}
      </ul>
    </div>
  )
}

/**
 * Payment review (read-only).
 *
 * Lists the legacy manual payments recorded **while the delivery charge was still
 * pending** — the total was unknown then, so a person has to reconcile the real amount
 * with the buyer and the farmer. Nothing here can change a payment or an order; the
 * screen only reads `GET /support/payments/reconciliation`, which is operator-only.
 *
 * English labels throughout, like the rest of the operator desk.
 */
function PaymentReviewDesk() {
  const list = useQuery(() => api.supportPaymentReview(), [])

  return (
    <div data-testid="payment-review">
      <p className="mb-3 rounded-lg bg-stone-100 p-2 text-xs text-stone-700">
        Read-only. These payments were recorded before the delivery charge was agreed, so the
        total was never known. Reconcile the real amount with the buyer and farmer directly.
      </p>
      {list.error && <ErrorBanner message={list.error.userMessage} onRetry={list.reload} />}
      {list.loading && <Loading label="Loading payment records…" />}

      {!list.loading && list.data && list.data.items.length === 0 && (
        <div data-testid="payment-review-empty">
          <EmptyState
            title="No payments need review"
            description="Every recorded payment has an agreed delivery charge."
          />
        </div>
      )}

      <ul className="space-y-2">
        {(list.data?.items ?? []).map((row) => (
          <li key={row.order_id}>
            <Card>
              <div
                data-testid="payment-review-row"
                data-order-id={row.order_id}
                data-status={row.status}
              >
                <div className="flex items-start justify-between gap-2">
                  <p className="text-sm font-semibold text-stone-900">
                    Order #{row.order_id}
                  </p>
                  <span className="shrink-0 rounded-full bg-amber-50 px-2 py-0.5 text-[11px] font-semibold text-amber-900 ring-1 ring-inset ring-amber-200">
                    {row.status === 'paid'
                      ? 'Payment confirmed'
                      : row.status === 'payment_sent'
                        ? 'Payment sent'
                        : 'Not paid'}
                  </span>
                </div>

                <dl className="mt-2 space-y-1 text-sm">
                  <div className="flex justify-between gap-3">
                    <dt className="shrink-0 text-stone-600">Crop amount</dt>
                    <dd className="text-right font-medium text-stone-800">{formatINR(row.produce_amount)}</dd>
                  </div>
                  <div className="flex justify-between gap-3">
                    <dt className="shrink-0 text-stone-600">Delivery charge</dt>
                    <dd
                      className="text-right font-medium text-stone-800"
                      data-testid="payment-review-charge"
                    >
                      {row.delivery_charge == null ? (
                        <span className="text-xs italic text-stone-500">To be agreed</span>
                      ) : (
                        formatINR(row.delivery_charge)
                      )}
                    </dd>
                  </div>
                  <div className="flex justify-between gap-3">
                    <dt className="shrink-0 text-stone-600">Total payable</dt>
                    <dd className="text-right font-medium text-stone-800">
                      {row.total_payable == null
                        ? 'Unknown until the charge is agreed'
                        : formatINR(row.total_payable)}
                    </dd>
                  </div>
                  {row.payment_locked && (
                    <div className="flex justify-between gap-3">
                      <dt className="shrink-0 text-stone-600">Amount paid</dt>
                      <dd className="text-right font-medium text-stone-800">{formatINR(row.payment_locked)}</dd>
                    </div>
                  )}
                </dl>

                <p className="mt-2 rounded bg-amber-50 p-2 text-xs text-amber-900">
                  <span className="font-semibold">Reason for review: </span>
                  {row.reason}
                </p>

                {(row.reference || row.submitted_at) && (
                  <p className="mt-1 text-xs text-stone-500">
                    {row.method ? `${row.method} · ` : ''}
                    {row.reference ?? 'no reference recorded'}
                    {row.submitted_at ? ` · recorded ${formatDateTimeIST(row.submitted_at)}` : ''}
                  </p>
                )}
              </div>
            </Card>
          </li>
        ))}
      </ul>
    </div>
  )
}

function IssueDesk() {
  const { t } = useI18n()
  const [status, setStatus] = useState('')
  const list = useQuery(() => api.supportIssues({ status: status || undefined, limit: 50 }), [status])

  const filters = [
    { value: '', label: t('support.filterAll') },
    { value: 'open', label: t('issue.status.open') },
    { value: 'responded', label: t('issue.status.responded') },
    { value: 'closed', label: t('issue.status.closed') },
  ]

  return (
    <div>
      <p className="mb-3 rounded-lg bg-stone-100 p-2 text-xs text-stone-700">{t('support.issuesHint')}</p>
      <div className="mb-3 flex gap-1 overflow-x-auto pb-1">
        {filters.map((f) => (
          <button
            key={f.value}
            onClick={() => setStatus(f.value)}
            aria-pressed={status === f.value}
            className={`min-h-10 shrink-0 rounded-full px-3 text-sm font-medium ${
              status === f.value ? 'bg-leaf-600 text-white' : 'bg-white text-stone-700 ring-1 ring-stone-200'
            }`}
          >
            {f.label}
          </button>
        ))}
      </div>

      {list.error && <ErrorBanner message={list.error.userMessage} onRetry={list.reload} />}
      {list.loading && <Loading label={t('common.loading')} />}
      {!list.loading && list.data && list.data.items.length === 0 && (
        <EmptyState title={t('support.tabIssues')} description={t('support.empty')} />
      )}

      <ul className="space-y-2">
        {(list.data?.items ?? []).map((i) => (
          <li key={i.id}>
            <Card>
              <div data-testid="support-issue" data-status={i.status} data-category={i.category}>
                <div className="flex items-start justify-between gap-2">
                  <p className="text-sm font-semibold text-stone-900">
                    {i.category}
                    {i.quantity_short_kg ? ` · ${formatKg(i.quantity_short_kg)} short` : ''}
                  </p>
                  <span className="shrink-0 rounded-full bg-stone-100 px-2 py-0.5 text-[11px] font-semibold text-stone-700">
                    {i.status}
                  </span>
                </div>
                <p className="mt-1 whitespace-pre-wrap text-sm text-stone-800">{i.description}</p>
                <p className="mt-1 text-xs text-stone-500">
                  {t('support.order', { id: i.order_id })} · {formatDateTimeIST(i.created_at)}
                </p>
                {i.response && (
                  <p className="mt-2 rounded bg-stone-50 p-2 text-xs text-stone-700">
                    {i.response}
                  </p>
                )}
              </div>
            </Card>
          </li>
        ))}
      </ul>
    </div>
  )
}
