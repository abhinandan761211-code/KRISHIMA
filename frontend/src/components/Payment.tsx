import { useState } from 'react'
import { api, ApiError } from '../api/client'
import type { OrderDetail, Payment, PaymentMethod } from '../api/types'
import { Button, ErrorBanner, Field, Input, Select } from './ui'
import { formatDateTimeIST, formatINR } from '../lib/format'
import { useI18n } from '../i18n/context'

const METHODS: PaymentMethod[] = ['upi', 'bank_transfer', 'cash', 'other']

const TONES: Record<string, string> = {
  unpaid: 'bg-amber-50 text-amber-900 ring-amber-200',
  payment_sent: 'bg-sky-50 text-sky-900 ring-sky-200',
  paid: 'bg-leaf-50 text-leaf-900 ring-leaf-200',
}

// Explicit label maps instead of template-literal keys, so the i18n dictionary stays
// statically typed (a missing string is a build error, not a blank label).
const STATUS_LABEL = {
  unpaid: 'payment.status.unpaid',
  payment_sent: 'payment.status.payment_sent',
  paid: 'payment.status.paid',
} as const

const METHOD_LABEL = {
  upi: 'payment.method.upi',
  bank_transfer: 'payment.method.bank_transfer',
  cash: 'payment.method.cash',
  other: 'payment.method.other',
} as const

/**
 * Manual payment tracking for one crop order (Phase 10).
 *
 * The pilot moves money **outside** the platform, so this card records the agreement:
 * the crop amount (the order's locked total), the farmer's agreed delivery charge and
 * the total. The **buyer** records a payment reference; only the **farmer** confirms the
 * money arrived. Payment status is independent of delivery status — the card never
 * changes an order's status, and the order's status never changes it.
 *
 * Both mutations guard a double tap with `busy`; the API is also idempotent, so a retry
 * over a weak connection resolves to the same row rather than a second one.
 */
export function PaymentCard({
  order,
  isFarmer,
  isBuyer,
  onChanged,
}: {
  order: OrderDetail
  isFarmer: boolean
  isBuyer: boolean
  onChanged: () => void
}) {
  const { t } = useI18n()
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [method, setMethod] = useState<PaymentMethod>('upi')
  const [reference, setReference] = useState('')
  const [chargeOpen, setChargeOpen] = useState(false)
  const [charge, setCharge] = useState('')

  const payment = order.payment
  if (!payment) return null

  const status = payment.status
  const payable = order.status === 'confirmed' || order.status === 'completed'
  // Phase 11: a payment reference can only be recorded once the final amount is known
  // (a pending delivery charge means the total is unknown; an agreed ₹0 is known).
  const canPay = isBuyer && payable && payment.amount_known
  const canConfirm = isFarmer && status === 'payment_sent'
  // The agreed amount is frozen once paid; the API refuses a change, so hide the form.
  const canSetCharge = isFarmer && status !== 'paid'

  async function run(label: string, fn: () => Promise<Payment>) {
    if (busy) return // ignore a second tap while a request is in flight
    setBusy(label)
    setError(null)
    try {
      await fn()
      setReference('')
      setChargeOpen(false)
      onChanged()
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : t('net.failed'))
    } finally {
      setBusy(null)
    }
  }

  const help =
    status === 'paid'
      ? t('payment.helpPaid')
      : status === 'payment_sent'
        ? isFarmer
          ? t('payment.helpFarmerSent')
          : t('payment.helpSent')
        : isFarmer
          ? t('payment.helpFarmerUnpaid')
          : t('payment.helpUnpaid')

  return (
    <section
      className="rounded-lg border border-stone-200 bg-white p-3"
      data-testid="payment-card"
      data-payment-status={status}
    >
      <div className="mb-2 flex items-center justify-between gap-2">
        <h4 className="text-sm font-bold text-stone-800">{t('payment.title')}</h4>
        <span
          className={`shrink-0 rounded-full px-2.5 py-1 text-xs font-semibold ring-1 ring-inset ${TONES[status] ?? TONES.unpaid}`}
          data-testid="payment-status"
        >
          {t(STATUS_LABEL[status])}
        </span>
      </div>

      <dl className="space-y-1.5 text-sm">
        <div className="flex items-baseline justify-between gap-3">
          <dt className="text-stone-600">{t('payment.produce')}</dt>
          <dd className="text-right font-medium text-stone-800" data-testid="payment-produce">
            {formatINR(payment.produce_amount)}
          </dd>
        </div>
        <div className="flex items-baseline justify-between gap-3">
          <dt className="text-stone-600">{t('payment.charge')}</dt>
          <dd className="text-right font-medium text-stone-800" data-testid="payment-charge">
            {payment.delivery_charge == null ? (
              <span className="text-xs italic text-stone-500">{t('payment.chargeNotAgreed')}</span>
            ) : (
              formatINR(payment.delivery_charge)
            )}
          </dd>
        </div>
        <div className="flex items-baseline justify-between gap-3 border-t border-stone-200 pt-1.5">
          <dt className="shrink-0 font-semibold text-stone-700">{t('payment.total')}</dt>
          <dd className="text-right font-bold text-stone-900" data-testid="payment-total">
            {payment.total_payable == null ? (
              <span className="text-xs font-normal italic text-stone-500">
                {t('payment.totalPending')}
              </span>
            ) : (
              formatINR(payment.total_payable)
            )}
          </dd>
        </div>
      </dl>

      <p className="mt-2 rounded bg-stone-50 p-2 text-xs text-stone-700">{help}</p>

      {status !== 'unpaid' && (
        <div className="mt-2 space-y-0.5 text-xs text-stone-600" data-testid="payment-reference">
          <p>
            {t(METHOD_LABEL[payment.method as PaymentMethod] ?? METHOD_LABEL.other)}
            {payment.reference ? ` · ${payment.reference}` : ''}
          </p>
          {payment.submitted_at && (
            <p>
              {t('payment.sentAt')}: {formatDateTimeIST(payment.submitted_at)}
            </p>
          )}
          {payment.confirmed_at && (
            <p className="font-medium text-leaf-800">
              {t('payment.confirmedAt')}: {formatDateTimeIST(payment.confirmed_at)}
            </p>
          )}
          {payment.payment_locked && (
            <p data-testid="payment-locked">
              {t('payment.locked')}: {formatINR(payment.payment_locked)}
            </p>
          )}
        </div>
      )}

      {error && <ErrorBanner message={error} onDismiss={() => setError(null)} />}

      {/* Farmer: agree the delivery charge (before the payment is confirmed). */}
      {canSetCharge && (
        <div className="mt-3">
          {chargeOpen ? (
            <div className="space-y-2">
              <Field label={t('payment.charge')} hint={t('payment.chargeHint')}>
                <Input
                  type="number"
                  inputMode="decimal"
                  min="0"
                  step="0.01"
                  value={charge}
                  onChange={(e) => setCharge(e.target.value)}
                  data-testid="payment-charge-input"
                />
              </Field>
              <div className="flex gap-2">
                <Button variant="secondary" className="flex-1" onClick={() => setChargeOpen(false)}>
                  {t('order.cancelBtn')}
                </Button>
                <Button
                  className="flex-1"
                  disabled={busy !== null || charge === ''}
                  data-testid="payment-charge-save"
                  onClick={() => void run('charge', () => api.setDeliveryCharge(order.id, charge))}
                >
                  {busy === 'charge' ? t('common.loading') : t('payment.saveCharge')}
                </Button>
              </div>
            </div>
          ) : (
            <Button
              variant="secondary"
              className="min-h-11 w-full"
              disabled={busy !== null}
              data-testid="payment-charge-open"
              onClick={() => {
                setCharge(payment.delivery_charge ?? '')
                setChargeOpen(true)
              }}
            >
              {payment.delivery_charge == null ? t('payment.setCharge') : t('payment.charge')}
            </Button>
          )}
        </div>
      )}

      {/* Buyer: the amount is unknown until the farmer agrees a charge (or accepts a
          quote). Say so instead of showing a form that the API would refuse. */}
      {isBuyer && payable && status === 'unpaid' && !payment.amount_known && (
        <p
          className="mt-3 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900"
          data-testid="payment-pending-amount"
        >
          <span className="font-semibold">{t('payment.waitingCharge')}</span>{' '}
          {t('payment.amountPending')}
        </p>
      )}

      {/* Buyer: record the transfer. Hidden once sent, unless it was never sent. */}
      {canPay && status === 'unpaid' && (
        <form
          className="mt-3 space-y-2"
          data-testid="payment-form"
          onSubmit={(e) => {
            e.preventDefault()
            if (reference.trim().length < 4) return
            void run('submit', () =>
              api.submitPayment(order.id, {
                method,
                reference: reference.trim(),
                // The total the buyer is looking at; the API refuses a stale one.
                expected_total: payment.total_payable,
              }),
            )
          }}
        >
          <Field label={t('payment.method')}>
            <Select
              value={method}
              onChange={(e) => setMethod(e.target.value as PaymentMethod)}
              data-testid="payment-method"
            >
              {METHODS.map((m) => (
                <option key={m} value={m}>
                  {t(METHOD_LABEL[m])}
                </option>
              ))}
            </Select>
          </Field>
          <Field label={t('payment.reference')} hint={t('payment.referenceHint')}>
            <Input
              required
              minLength={4}
              maxLength={96}
              value={reference}
              onChange={(e) => setReference(e.target.value)}
              placeholder={t('payment.referencePlaceholder')}
              data-testid="payment-reference-input"
            />
          </Field>
          <Button
            type="submit"
            className="min-h-12 w-full"
            disabled={busy !== null || reference.trim().length < 4}
            data-testid="payment-submit"
          >
            {busy === 'submit' ? t('payment.submitting') : t('payment.submit')}
          </Button>
        </form>
      )}

      {/* Farmer: confirm the money arrived. */}
      {canConfirm && (
        <Button
          className="mt-3 min-h-12 w-full"
          disabled={busy !== null}
          data-testid="payment-confirm"
          onClick={() => void run('confirm', () => api.confirmPayment(order.id))}
        >
          {busy === 'confirm' ? t('payment.confirming') : t('payment.confirm')}
        </Button>
      )}

      {canSetCharge && (
        <p className="mt-1 text-[11px] text-stone-500">{t('payment.chargeHint')}</p>
      )}
    </section>
  )
}
