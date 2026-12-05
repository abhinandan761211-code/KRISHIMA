import { useState } from 'react'
import { api, ApiError } from '../api/client'
import type { Feedback } from '../api/types'
import { Button, ErrorBanner, Field, Loading, Select, Sheet } from './ui'
import { formatDateTimeIST } from '../lib/format'
import { useQuery } from '../lib/useQuery'
import { useI18n } from '../i18n/context'
import { useAuth } from '../auth/useAuth'

/**
 * "Give feedback" — reachable from the app menu on every screen.
 *
 * The form pre-fills the current route as the screen and offers the caller's **own**
 * orders as an optional link (the API refuses anyone else's order id). The text is
 * kept if sending fails, so a weak connection never loses what the user typed.
 */
export function FeedbackSheet({
  open,
  onClose,
  currentPath,
}: {
  open: boolean
  onClose: () => void
  currentPath: string
}) {
  const { t } = useI18n()
  const { user } = useAuth()
  const [message, setMessage] = useState('')
  const [orderId, setOrderId] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [sent, setSent] = useState<Feedback | null>(null)

  // `GET /orders/mine` is buyer/retailer only (403 for everyone else), so only those
  // accounts ask for the picker. Asking anyway would put a 403 in the console on every
  // feedback open for farmers, transporters and the rest.
  const canLinkOrder = !!user && (user.roles.includes('buyer') || user.roles.includes('retailer'))

  // Only load the caller's orders once the sheet is opened.
  const orders = useQuery(
    () => (open && canLinkOrder ? api.myOrders({}) : Promise.resolve(null)),
    [open, canLinkOrder],
  )

  function close() {
    onClose()
    // Reset after closing so a later open starts clean, but only once it is sent.
    if (sent) {
      setMessage('')
      setOrderId('')
      setSent(null)
    }
    setError(null)
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    if (busy) return
    if (message.trim().length < 5) {
      setError(t('feedback.tooShort'))
      return
    }
    setBusy(true)
    setError(null)
    try {
      const entry = await api.sendFeedback({
        message: message.trim(),
        screen: currentPath,
        order_id: orderId ? Number(orderId) : null,
      })
      setSent(entry)
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : t('feedback.kept'))
    } finally {
      setBusy(false)
    }
  }

  if (!open) return null

  if (sent) {
    return (
      <Sheet open onClose={close} title={t('feedback.title')}>
        <div className="space-y-3" data-testid="feedback-sent">
          <p className="rounded-lg border border-leaf-200 bg-leaf-50 p-3 text-sm text-leaf-900">
            {t('feedback.sent')}
          </p>
          <Button className="min-h-12 w-full" onClick={close}>
            {t('common.close')}
          </Button>
        </div>
      </Sheet>
    )
  }

  return (
    <Sheet open onClose={close} title={t('feedback.title')}>
      <form onSubmit={submit} className="space-y-3" data-testid="feedback-form">
        <p className="text-sm text-stone-600">{t('feedback.intro')}</p>
        {error && <ErrorBanner message={error} onDismiss={() => setError(null)} />}

        <Field label={t('feedback.message')}>
          <textarea
            className="block min-h-28 w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-base text-stone-900 shadow-sm focus:border-leaf-500 focus:outline-none focus:ring-2 focus:ring-leaf-300"
            required
            value={message}
            onChange={(e) => setMessage(e.target.value)}
            placeholder={t('feedback.messagePlaceholder')}
            data-testid="feedback-message"
          />
        </Field>

        <Field label={t('feedback.screen')}>
          <p className="rounded-lg bg-stone-100 px-3 py-2 text-sm text-stone-700" data-testid="feedback-screen">
            {currentPath}
          </p>
        </Field>

        {canLinkOrder && (
          <Field label={t('feedback.order')} hint={t('feedback.orderHint')}>
            <Select value={orderId} onChange={(e) => setOrderId(e.target.value)} data-testid="feedback-order">
              <option value="">{t('feedback.orderNone')}</option>
              {(orders.data?.items ?? []).map((o) => (
                <option key={o.id} value={String(o.id)}>
                  {t('support.order', { id: o.id })} · {o.crop} · {o.status}
                </option>
              ))}
            </Select>
          </Field>
        )}

        {canLinkOrder && orders.loading && <Loading label={t('common.loading')} />}

        <Button type="submit" className="min-h-12 w-full" disabled={busy} data-testid="feedback-send">
          {busy ? t('feedback.sending') : t('feedback.send')}
        </Button>
      </form>
    </Sheet>
  )
}

/** The caller's own feedback, oldest review state visible. */
export function MyFeedbackPage() {
  const { t } = useI18n()
  const feedback = useQuery(() => api.myFeedback({}), [])

  return (
    <div>
      <h2 className="mb-3 text-lg font-bold text-stone-900">{t('feedback.mineTitle')}</h2>
      {feedback.error && <ErrorBanner message={feedback.error.userMessage} onRetry={feedback.reload} />}
      {feedback.loading && <Loading label={t('common.loading')} />}
      {!feedback.loading && feedback.data && feedback.data.items.length === 0 && (
        <p className="text-sm text-stone-600">{t('feedback.mineEmpty')}</p>
      )}
      <ul className="space-y-2">
        {(feedback.data?.items ?? []).map((f) => (
          <li key={f.id} className="rounded-xl border border-stone-200 bg-white p-3" data-testid="my-feedback">
            <p className="whitespace-pre-wrap text-sm text-stone-800">{f.message}</p>
            <p className="mt-1 text-xs text-stone-500">
              {formatDateTimeIST(f.created_at)}
              {f.screen ? ` · ${f.screen}` : ''}
              {f.order_id ? ` · ${t('support.order', { id: f.order_id })}` : ''}
            </p>
            <p className="mt-1 text-xs font-medium text-stone-600">
              {f.reviewed_at ? t('feedback.reviewed') : t('feedback.pending')}
            </p>
          </li>
        ))}
      </ul>
    </div>
  )
}
