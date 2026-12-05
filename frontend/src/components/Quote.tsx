import { useState } from 'react'
import { api, ApiError } from '../api/client'
import type { TripQuote } from '../api/types'
import { Button, ErrorBanner, Field, Input } from './ui'
import { formatDateTimeIST, formatINR } from '../lib/format'
import { useQuery } from '../lib/useQuery'
import { useI18n } from '../i18n/context'

const TONE: Record<string, string> = {
  quoted: 'bg-sky-50 text-sky-900 ring-sky-200',
  accepted: 'bg-leaf-50 text-leaf-900 ring-leaf-200',
  declined: 'bg-rose-50 text-rose-900 ring-rose-200',
  superseded: 'bg-stone-100 text-stone-600 ring-stone-200',
}

const LABEL = {
  quoted: 'quote.status.quoted',
  accepted: 'quote.status.accepted',
  declined: 'quote.status.declined',
  superseded: 'quote.status.superseded',
} as const

/**
 * Trip quote (Phase 11).
 *
 * The **assigned transporter** quotes a fixed amount; the **owning farmer** accepts it
 * (which records the delivery charge and, with the crop amount, produces the payable
 * total) or declines it. The buyer only sees the quote and the decision.
 *
 * Accepting is the only one of these that changes money. It takes the order lock on the
 * server, like a payment submission, so the two can never interleave.
 */
export function QuoteCard({
  orderId,
  shipmentId,
  isFarmer,
  isTransporter,
  onAccepted,
}: {
  orderId: number
  shipmentId: number | null
  isFarmer: boolean
  isTransporter: boolean
  onAccepted: () => void
}) {
  const { t } = useI18n()
  const query = useQuery(() => api.orderQuotes(orderId), [orderId])
  const [amount, setAmount] = useState('')
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [editing, setEditing] = useState(false)

  const open: TripQuote | null = query.data?.open_quote ?? null
  const history: TripQuote[] = query.data?.items ?? []
  const latest = open ?? history[history.length - 1] ?? null

  async function run(label: string, fn: () => Promise<unknown>) {
    if (busy) return
    setBusy(label)
    setError(null)
    try {
      await fn()
      setEditing(false)
      setAmount('')
      setNote('')
      query.reload()
      onAccepted()
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : t('net.failed'))
    } finally {
      setBusy(null)
    }
  }

  const help = isTransporter
    ? t('quote.helpTransporter')
    : isFarmer
      ? t('quote.helpFarmer')
      : t('quote.helpBuyer')

  return (
    <section
      className="rounded-lg border border-stone-200 bg-white p-3"
      data-testid="quote-card"
      data-quote-status={latest?.status ?? 'none'}
    >
      <div className="mb-1 flex items-center justify-between gap-2">
        <h4 className="text-sm font-bold text-stone-800">{t('quote.title')}</h4>
        {latest && (
          <span
            className={`shrink-0 rounded-full px-2.5 py-1 text-xs font-semibold ring-1 ring-inset ${TONE[latest.status] ?? TONE.quoted}`}
            data-testid="quote-status"
          >
            {t(LABEL[latest.status])}
          </span>
        )}
      </div>

      {latest ? (
        <div className="space-y-0.5 text-sm" data-testid="quote-amount-row">
          <p className="text-lg font-bold text-stone-900" data-testid="quote-amount">
            {formatINR(latest.amount)}
          </p>
          <p className="text-xs text-stone-500">
            {t('quote.by')} · {formatDateTimeIST(latest.quoted_at)}
          </p>
          {latest.note && <p className="text-xs text-stone-600">{latest.note}</p>}
        </div>
      ) : (
        <p className="text-sm text-stone-600" data-testid="quote-empty">
          {shipmentId ? t('quote.pending') : t('quote.noShipment')}
        </p>
      )}

      <p className="mt-2 rounded bg-stone-50 p-2 text-xs text-stone-700">{help}</p>
      {error && <ErrorBanner message={error} onDismiss={() => setError(null)} />}

      {/* Farmer decides the open quote. */}
      {isFarmer && open && (
        <div className="mt-2 flex gap-2">
          <Button
            variant="secondary"
            className="min-h-11 flex-1"
            disabled={busy !== null}
            data-testid="quote-decline"
            onClick={() => void run('decline', () => api.declineQuote(open.id))}
          >
            {t('quote.decline')}
          </Button>
          <Button
            className="min-h-12 flex-1"
            disabled={busy !== null}
            data-testid="quote-accept"
            onClick={() => void run('accept', () => api.acceptQuote(open.id))}
          >
            {busy === 'accept'
              ? t('common.loading')
              : t('quote.accept', { amount: formatINR(open.amount) })}
          </Button>
        </div>
      )}

      {/* Transporter quotes (or revises) while no quote is open. */}
      {isTransporter && shipmentId && (!open || editing) && (
        <form
          className="mt-3 space-y-2"
          data-testid="quote-form"
          onSubmit={(e) => {
            e.preventDefault()
            if (!amount) return
            void run('submit', () => api.submitQuote(shipmentId, amount, note || null))
          }}
        >
          <Field label={t('quote.amount')}>
            <Input
              type="number"
              inputMode="decimal"
              min="1"
              step="0.01"
              required
              value={amount}
              onChange={(e) => setAmount(e.target.value)}
              data-testid="quote-amount-input"
            />
          </Field>
          <Field label={t('quote.note')}>
            <Input
              maxLength={240}
              value={note}
              onChange={(e) => setNote(e.target.value)}
              placeholder="Nashik → Pune, 1 trip"
              data-testid="quote-note-input"
            />
          </Field>
          <Button
            type="submit"
            className="min-h-12 w-full"
            disabled={busy !== null || !amount}
            data-testid="quote-submit"
          >
            {busy === 'submit' ? t('quote.sending') : t('quote.send')}
          </Button>
        </form>
      )}

      {isTransporter && open && !editing && (
        <Button
          variant="secondary"
          className="mt-2 min-h-11 w-full"
          data-testid="quote-revise"
          onClick={() => {
            setAmount(open.amount)
            setEditing(true)
          }}
        >
          {t('quote.send')}
        </Button>
      )}

      {history.length > 1 && (
        <details className="mt-2 text-xs text-stone-600">
          <summary className="cursor-pointer font-medium">{t('quote.history')}</summary>
          <ol className="mt-1 space-y-1">
            {history.map((q) => (
              <li key={q.id} className="flex justify-between gap-2">
                <span>
                  {formatINR(q.amount)} · {t(LABEL[q.status])}
                </span>
                <span className="text-stone-400">{formatDateTimeIST(q.quoted_at)}</span>
              </li>
            ))}
          </ol>
        </details>
      )}
    </section>
  )
}
