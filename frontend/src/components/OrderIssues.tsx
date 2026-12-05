import { useState } from 'react'
import { api, ApiError } from '../api/client'
import type { Issue, OrderDetail, Receipt } from '../api/types'
import { Button, ErrorBanner, Field, Input, Select } from './ui'
import { formatDateTimeIST, formatKg } from '../lib/format'
import { useI18n } from '../i18n/context'
import { useVocab } from '../i18n/vocab'

/**
 * Buyer's receipt confirmation (Phase 8A).
 *
 * Shown only after the transporter marked the shipment delivered. The API is
 * idempotent (one receipt per order), and the button guards a double tap locally, so
 * a slow phone cannot produce two confirmations. The transporter's delivery event is
 * rendered separately in the delivery timeline.
 */
export function ReceiptCard({
  order,
  isBuyer,
  onConfirmed,
}: {
  order: OrderDetail
  isBuyer: boolean
  onConfirmed: () => void
}) {
  const { t } = useI18n()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [done, setDone] = useState<Receipt | null>(order.receipt ?? null)

  const receipt = done ?? order.receipt ?? null
  const delivered = order.shipment?.status === 'delivered'

  if (receipt) {
    return (
      <div className="rounded-lg border border-leaf-200 bg-leaf-50 p-3 text-sm" data-testid="receipt-confirmed">
        <p className="font-semibold text-leaf-900">
          {isBuyer ? t('receipt.done') : t('receipt.byBuyer')}
        </p>
        <p className="mt-0.5 text-xs text-stone-600">
          {t('receipt.at')}: {formatDateTimeIST(receipt.confirmed_at)}
        </p>
      </div>
    )
  }

  if (!delivered) {
    return (
      <p className="rounded-lg bg-stone-100 p-3 text-sm text-stone-700" data-testid="receipt-waiting">
        {t('receipt.waitForDelivery')}
      </p>
    )
  }

  if (!isBuyer) {
    return (
      <p className="rounded-lg bg-stone-100 p-3 text-sm text-stone-700" data-testid="receipt-await-buyer">
        {t('receipt.waitForDelivery')}
      </p>
    )
  }

  async function confirm() {
    if (busy) return // a second tap while the first is in flight is ignored
    setBusy(true)
    setError(null)
    try {
      const saved = await api.confirmReceipt(order.id)
      setDone(saved)
      onConfirmed()
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : t('net.failed'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="rounded-lg border border-leaf-300 bg-white p-3" data-testid="receipt-card">
      {error && <ErrorBanner message={error} onDismiss={() => setError(null)} />}
      <Button
        className="min-h-12 w-full"
        disabled={busy}
        onClick={() => void confirm()}
        data-testid="confirm-receipt"
      >
        {busy ? t('receipt.confirming') : t('receipt.cta')}
      </Button>
      <p className="mt-2 text-xs text-stone-500">{t('receipt.hint')}</p>
    </div>
  )
}

const CATEGORIES_BACKEND = ['delay', 'short_quantity', 'quality', 'other'] as const

/**
 * Order issues (Phase 8A).
 *
 * The buyer reports one live issue at a time, the farmer replies once, and the buyer
 * closes it when satisfied. Every action is order-scoped by the API; this component
 * only renders what the viewer's role may do.
 */
export function IssuesSection({
  order,
  isBuyer,
  isFarmer,
  onChanged,
}: {
  order: OrderDetail
  isBuyer: boolean
  isFarmer: boolean
  onChanged: () => void
}) {
  const { t } = useI18n()
  const issues = order.issues ?? []
  const live = issues.find((i) => i.status !== 'closed')
  const canReport = isBuyer && (order.status === 'confirmed' || order.status === 'completed')

  return (
    <section data-testid="issues-section">
      <h4 className="mb-2 text-sm font-bold text-stone-800">{t('issue.section')}</h4>

      {issues.length === 0 && <p className="text-sm text-stone-600">{t('issue.none')}</p>}

      <ul className="space-y-2">
        {issues.map((issue) => (
          <li key={issue.id}>
            <IssueThread
              issue={issue}
              isBuyer={isBuyer}
              isFarmer={isFarmer}
              onChanged={onChanged}
            />
          </li>
        ))}
      </ul>

      {canReport && !live && (
        <div className="mt-3">
          <ReportIssueForm order={order} onReported={onChanged} />
        </div>
      )}
      {canReport && live && (
        <p className="mt-2 rounded-lg bg-amber-50 p-2 text-xs text-amber-900">{t('issue.openExists')}</p>
      )}
      {isBuyer && !canReport && (
        <p className="mt-2 text-xs text-stone-500">{t('issue.onlyAfterConfirm')}</p>
      )}
    </section>
  )
}

function statusTone(status: string): string {
  if (status === 'closed') return 'bg-leaf-100 text-leaf-800 ring-leaf-300'
  if (status === 'responded') return 'bg-blue-100 text-blue-900 ring-blue-300'
  return 'bg-amber-100 text-amber-900 ring-amber-300'
}

function IssueThread({
  issue,
  isBuyer,
  isFarmer,
  onChanged,
}: {
  issue: Issue
  isBuyer: boolean
  isFarmer: boolean
  onChanged: () => void
}) {
  const { t } = useI18n()
  const { issueCategory, issueStatus } = useVocab()
  const [reply, setReply] = useState('')
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  async function run(label: string, fn: () => Promise<unknown>) {
    if (busy) return
    setBusy(label)
    setError(null)
    try {
      await fn()
      onChanged()
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : t('net.failed'))
    } finally {
      setBusy(null)
    }
  }

  return (
    <div
      className="rounded-lg border border-stone-200 bg-white p-3"
      data-testid="issue-thread"
      data-status={issue.status}
      data-category={issue.category}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="text-sm font-semibold text-stone-900">
            {issueCategory(issue.category)}
            {issue.quantity_short_kg && (
              <span className="font-normal text-stone-600"> · {formatKg(issue.quantity_short_kg)} short</span>
            )}
          </p>
          <p className="mt-0.5 text-xs text-stone-500">
            {isBuyer ? t('issue.reportedBy') : t('issue.reported')} · {formatDateTimeIST(issue.created_at)}
          </p>
        </div>
        <span
          className={`shrink-0 rounded-full px-2 py-0.5 text-[11px] font-semibold ring-1 ring-inset ${statusTone(issue.status)}`}
        >
          {issueStatus(issue.status)}
        </span>
      </div>

      <p className="mt-2 whitespace-pre-wrap text-sm text-stone-800">{issue.description}</p>

      {issue.response && (
        <div className="mt-2 rounded-lg bg-stone-50 p-2">
          <p className="text-[11px] font-semibold uppercase tracking-wide text-stone-500">
            {t('issue.response')}
          </p>
          <p className="mt-0.5 whitespace-pre-wrap text-sm text-stone-800" data-testid="issue-response">
            {issue.response}
          </p>
          {issue.responded_at && (
            <p className="mt-0.5 text-[11px] text-stone-500">{formatDateTimeIST(issue.responded_at)}</p>
          )}
        </div>
      )}

      {error && <div className="mt-2"><ErrorBanner message={error} onDismiss={() => setError(null)} /></div>}

      {isFarmer && issue.status === 'open' && (
        <form
          className="mt-2 space-y-2"
          onSubmit={(e) => {
            e.preventDefault()
            if (reply.trim().length < 2) return
            void run('respond', () => api.respondToIssue(issue.id, reply.trim()))
          }}
        >
          <Field label={t('issue.respond')}>
            <Input
              value={reply}
              onChange={(e) => setReply(e.target.value)}
              placeholder={t('issue.respondPlaceholder')}
              data-testid="issue-reply-input"
            />
          </Field>
          <Button
            type="submit"
            className="min-h-11 w-full"
            disabled={busy !== null || reply.trim().length < 2}
            data-testid="issue-reply-send"
          >
            {busy === 'respond' ? t('issue.responding') : t('issue.respondAction')}
          </Button>
        </form>
      )}

      {isFarmer && issue.status === 'responded' && (
        <p className="mt-2 text-xs text-stone-500">{t('issue.awaitClose')}</p>
      )}

      {isBuyer && issue.status === 'open' && (
        <p className="mt-2 text-xs text-stone-500">{t('issue.awaitResponse')}</p>
      )}

      {isBuyer && issue.status === 'responded' && (
        <div className="mt-2">
          <Button
            variant="secondary"
            className="min-h-11 w-full"
            disabled={busy !== null}
            onClick={() => void run('close', () => api.closeIssue(issue.id))}
            data-testid="issue-close"
          >
            {busy === 'close' ? t('issue.closing') : t('issue.close')}
          </Button>
          <p className="mt-1 text-[11px] text-stone-500">{t('issue.closeHint')}</p>
        </div>
      )}

      {issue.status === 'closed' && issue.closed_at && (
        <p className="mt-2 text-[11px] text-stone-500">
          {t('issue.closed')} · {formatDateTimeIST(issue.closed_at)}
        </p>
      )}
    </div>
  )
}

function ReportIssueForm({ order, onReported }: { order: OrderDetail; onReported: () => void }) {
  const { t } = useI18n()
  const { issueCategory } = useVocab()
  const [category, setCategory] = useState<(typeof CATEGORIES_BACKEND)[number]>('delay')
  const [description, setDescription] = useState('')
  const [shortKg, setShortKg] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const ordered = Number(order.quantity_kg)

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    if (busy) return // ignore a double tap
    setError(null)
    if (description.trim().length < 5) {
      setError(t('issue.descriptionShort'))
      return
    }
    let shortfall: string | null = null
    if (category === 'short_quantity') {
      const n = Number(shortKg)
      if (!(n > 0)) {
        setError(t('issue.shortRequired'))
        return
      }
      if (n >= ordered) {
        setError(t('issue.shortTooLarge', { kg: formatKg(order.quantity_kg) }))
        return
      }
      shortfall = shortKg
    }
    setBusy(true)
    try {
      await api.reportIssue(order.id, {
        category,
        description: description.trim(),
        quantity_short_kg: shortfall,
      })
      setDescription('')
      setShortKg('')
      setCategory('delay')
      onReported()
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : t('net.failed'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <form onSubmit={submit} className="space-y-2 rounded-lg border border-amber-200 bg-amber-50/50 p-3" data-testid="report-issue-form">
      <p className="text-sm font-bold text-stone-900">{t('issue.title')}</p>
      {error && <ErrorBanner message={error} onDismiss={() => setError(null)} />}
      <Field label={t('issue.category')}>
        <Select
          value={category}
          onChange={(e) => setCategory(e.target.value as (typeof CATEGORIES_BACKEND)[number])}
          data-testid="issue-category"
        >
          {CATEGORIES_BACKEND.map((c) => (
            <option key={c} value={c}>
              {issueCategory(c)}
            </option>
          ))}
        </Select>
      </Field>
      {category === 'short_quantity' && (
        <Field label={t('issue.shortKg')} hint={t('issue.shortHint')}>
          <Input
            type="number"
            inputMode="decimal"
            min="0"
            step="0.001"
            value={shortKg}
            onChange={(e) => setShortKg(e.target.value)}
            placeholder="10"
            data-testid="issue-short-kg"
          />
        </Field>
      )}
      <Field label={t('issue.description')}>
        <textarea
          className="block min-h-20 w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-base text-stone-900 shadow-sm focus:border-leaf-500 focus:outline-none focus:ring-2 focus:ring-leaf-300"
          required
          value={description}
          onChange={(e) => setDescription(e.target.value)}
          placeholder={t('issue.descriptionPlaceholder')}
          data-testid="issue-description"
        />
      </Field>
      <Button type="submit" className="min-h-12 w-full" disabled={busy} data-testid="issue-send">
        {busy ? t('issue.sending') : t('issue.send')}
      </Button>
    </form>
  )
}
