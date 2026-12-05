import { useState } from 'react'
import { api, ApiError } from '../api/client'
import type { AccountSummary, OrderStatusEntry, ShipmentEvent } from '../api/types'
import { useAuth } from '../auth/useAuth'
import { Button, ErrorBanner, Field, Input, Loading, Sheet, StatusBadge } from './ui'
import { IssuesSection, ReceiptCard } from './OrderIssues'
import { DeliveryProofCard } from './DeliveryProof'
import { QuoteCard } from './Quote'
import { PaymentCard } from './Payment'
import { PickupDetailsCard } from './PickupDetails'
import { formatDate, formatDateTimeIST, formatINR, formatKg, formatPricePerKg, formatPickupWindow } from '../lib/format'
import { useQuery } from '../lib/useQuery'
import { useI18n } from '../i18n/context'
import { useVocab } from '../i18n/vocab'

/**
 * Shared order view used by buyers, retailers and farmers.
 *
 * Every order shows the same clarity block (crop, grade, quantity, locked price,
 * produce subtotal, charge still to be agreed) and a timeline whose times are in
 * India time. The actions match the backend state machine exactly: the farmer gets
 * confirm / assign / cancel only in the states where the API accepts them.
 */
export function OrderDetailSheet({
  orderId,
  onClose,
  onChange,
  inline = false,
}: {
  orderId: number | null
  onClose: () => void
  onChange?: () => void
  /** Render as a page block instead of a full-screen overlay (deep-link route). */
  inline?: boolean
}) {
  const { user } = useAuth()
  const { t } = useI18n()
  const { action: actionLabel } = useVocab()
  const [actionError, setActionError] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [assigning, setAssigning] = useState(false)
  const [transporterId, setTransporterId] = useState('')

  const query = useQuery(
    () => (orderId ? api.orderDetail(orderId) : Promise.resolve(null)),
    [orderId],
  )
  // Optimistic status while a transition is in flight: a farmer on a slow phone
  // otherwise keeps seeing "Waiting for the farmer to confirm" for seconds after
  // their own confirm, because the reload only starts once the PATCH resolves.
  const [optimisticStatus, setOptimisticStatus] = useState<string | null>(null)

  if (!orderId) return null
  const order = query.data
  const isOwnerFarmer = Boolean(user && order && order.farmer_id === user.id)
  const isBuyer = Boolean(user && order && order.buyer_id === user.id)
  // While a transition is in flight, show its outcome from the request we just
  // sent. A farmer on a slow phone saw "Waiting for the farmer to confirm" for
  // seconds after their own confirm, because the reload is only generated once the
  // PATCH resolves. The confirmed status is echoed immediately instead.
  const shownStatus = optimisticStatus ?? order?.status
  // The next action follows the status we are showing, so a pending confirm already
  // reads "assign a transporter" rather than contradicting the badge above it.
  const shownAction =
    optimisticStatus === 'confirmed'
      ? order?.shipment
        ? 'track_delivery'
        : 'assign_transporter'
      : optimisticStatus === 'cancelled'
        ? 'none'
        : (order?.next_action ?? 'none')

  async function run(label: string, fn: () => Promise<unknown>) {
    if (busy) return false // a second tap while one action is in flight is ignored
    setBusy(label)
    setActionError(null)
    if (label === 'confirm') setOptimisticStatus('confirmed')
    if (label === 'cancel') setOptimisticStatus('cancelled')
    try {
      await fn()
      query.reload()
      onChange?.()
      return true
    } catch (err) {
      setOptimisticStatus(null)
      setActionError(err instanceof ApiError ? err.userMessage : t('net.failed'))
      return false
    } finally {
      setBusy(null)
    }
  }

  return (
    <Sheet open onClose={onClose} title={order ? t('order.title', { id: order.id }) : 'Order'} inline={inline}>
      {query.loading && <Loading label={t('order.loading')} />}
      {query.error && <ErrorBanner message={query.error.userMessage} onRetry={query.reload} />}
      {actionError && <ErrorBanner message={actionError} onDismiss={() => setActionError(null)} />}

      {order && (
        <div className="space-y-4">
          <div className="rounded-lg bg-stone-50 p-3">
            <div className="flex items-start justify-between gap-2">
              <div className="min-w-0">
                <p className="text-base font-bold capitalize text-stone-900">{order.crop}</p>
                <p className="text-xs text-stone-600">
                  {t('order.grade')} {order.grade ?? '—'} · {t('order.district')}: {order.district}
                </p>
              </div>
              <StatusBadge status={shownStatus ?? order.status} />
            </div>

            {busy === 'confirm' && (
              <p role="status" className="mt-2 text-xs font-medium text-leaf-800">
                {t('order.confirmBusy')}
              </p>
            )}

            <dl className="mt-3 space-y-1.5 text-sm">
              <Row label={t('order.quantity')} value={formatKg(order.quantity_kg)} />
              {order.available_kg != null && (
                <Row
                  label={t('order.available')}
                  value={
                    order.listing_quantity_kg
                      ? `${formatKg(order.available_kg)} / ${formatKg(order.listing_quantity_kg)}`
                      : formatKg(order.available_kg)
                  }
                />
              )}
              <Row label={t('order.lockedPrice')} value={formatPricePerKg(order.price_per_kg)} />
              {/* Quantity × locked rate: the crop subtotal, with delivery charge still to be agreed. */}
              <div data-testid="order-crop-subtotal" data-amount={order.total_amount}>
                <Row label={t('order.subtotal')} value={formatINR(order.total_amount)} strong />
              </div>
              <Row label={t('order.charges')} value={t('order.chargesAgreed')} muted />
              <Row label={t('order.pickup')} value={formatDate(order.pickup_date ?? null)} />
              {/* The buyer sees the scheduled pickup window; the farmer and the
                  assigned transporter see it in full below. */}
              {isBuyer && order.pickup_details && (
                <Row
                  label={t('pickup.buyerWindow')}
                  value={formatPickupWindow(
                    order.pickup_details.pickup_from,
                    order.pickup_details.pickup_to,
                  )}
                />
              )}
            </dl>
          </div>

          {/* What this role can do next, stated in words rather than implied. */}
          <div
            data-testid="next-action"
            data-action={shownAction}
            className="rounded-lg border border-leaf-200 bg-leaf-50 p-3 text-sm text-leaf-900"
          >
            <p className="text-[11px] font-semibold uppercase tracking-wide text-leaf-700">
              {t('order.nextAction')}
            </p>
            <p className="mt-0.5 font-semibold">{actionLabel(shownAction)}</p>
          </div>

          {order.status === 'cancelled' && order.cancelled_by && (
            <p className="rounded-lg bg-stone-100 p-3 text-sm text-stone-700">
              {t('order.cancelled')} · {order.cancelled_by}
            </p>
          )}

          {/* Pickup details: editable by the farmer until pickup, read-only for
              the buyer and the assigned transporter. */}
          {(isOwnerFarmer || isBuyer || order.shipment) && order.status !== 'requested' && (
            <div id="pickup-details">
              <PickupDetailsCard
                orderId={order.id}
                details={order.pickup_details ?? null}
                orderStatus={order.status}
                shipment={order.shipment ?? null}
                isFarmer={isOwnerFarmer}
                onSaved={() => {
                  query.reload()
                  onChange?.()
                }}
              />
            </div>
          )}

          {/* Trip quote (Phase 11): the transporter quotes, the farmer accepts, and the
              accepted amount becomes the delivery charge shown on the payment card. */}
          {order.shipment && order.status !== 'cancelled' && (
            <div id="quote">
              <QuoteCard
                orderId={order.id}
                shipmentId={order.shipment?.id ?? null}
                isFarmer={isOwnerFarmer}
                isTransporter={false}
                onAccepted={() => {
                  query.reload()
                  onChange?.()
                }}
              />
            </div>
          )}

          {/* Manual payment (Phase 10): the buyer records the reference, the farmer
              confirms receipt. Independent of delivery status. */}
          {(isOwnerFarmer || isBuyer) && order.payment && order.status !== 'requested' && (
            <div id="payment">
              <PaymentCard
                order={order}
                isFarmer={isOwnerFarmer}
                isBuyer={isBuyer}
                onChanged={() => {
                  query.reload()
                  onChange?.()
                }}
              />
            </div>
          )}

          {/* Delivery proof (Phase 11), if the transporter attached any at delivery. */}
          {order.delivery_proof && (
            <div id="proof">
              <DeliveryProofCard proof={order.delivery_proof} />
            </div>
          )}

          {/* Buyer receipt: appears once the transporter delivered. */}
          {order.shipment && (
            <div id="receipt">
              <ReceiptCard
                order={order}
                isBuyer={isBuyer}
                onConfirmed={() => {
                  query.reload()
                  onChange?.()
                }}
              />
            </div>
          )}

          {/* Farmer actions */}
          {isOwnerFarmer && (
            <div className="space-y-2">
              {order.status === 'requested' && (
                <div className="flex gap-2">
                  <Button
                    className="min-h-12 flex-1"
                    disabled={busy !== null}
                    data-testid="confirm-order"
                    onClick={() => void run('confirm', () => api.confirmOrder(order.id))}
                  >
                    {busy === 'confirm' ? t('order.confirmBusy') : t('order.confirm')}
                  </Button>
                  <Button
                    variant="danger"
                    className="min-h-12"
                    disabled={busy !== null}
                    data-testid="decline-order"
                    onClick={() => void run('cancel', () => api.cancelOrder(order.id))}
                  >
                    {t('order.decline')}
                  </Button>
                </div>
              )}

              {order.status === 'confirmed' && (
                <Button
                  variant="secondary"
                  className="min-h-12 w-full"
                  disabled={busy !== null}
                  onClick={() => void run('cancel', () => api.cancelOrder(order.id))}
                >
                  {busy === 'cancel' ? t('order.cancelling') : t('order.cancel')}
                </Button>
              )}

              {order.status === 'confirmed' && !order.shipment && (
                <div className="rounded-lg border border-stone-200 p-3">
                  <p className="mb-2 text-sm font-semibold text-stone-800">{t('order.assign')}</p>
                  {assigning ? (
                    <TransporterPicker
                      busy={busy === 'assign'}
                      value={transporterId}
                      onChange={setTransporterId}
                      onBack={() => setAssigning(false)}
                      onAssign={async () => {
                        const ok = await run('assign', () =>
                          api.assignTransporter(order.id, Number(transporterId)),
                        )
                        if (ok) setAssigning(false)
                      }}
                    />
                  ) : (
                    <Button
                      variant="secondary"
                      className="min-h-12 w-full"
                      data-testid="choose-transporter"
                      onClick={() => setAssigning(true)}
                    >
                      {t('order.assign')}
                    </Button>
                  )}
                </div>
              )}
            </div>
          )}

          {/* Delivery */}
          {order.shipment ? (
            <div>
              <div className="mb-2 flex items-center justify-between gap-2">
                <h4 className="text-sm font-bold text-stone-800">{t('order.deliveryTimeline')}</h4>
                <StatusBadge status={order.shipment.status} kind="shipment" />
              </div>
              <Timeline events={order.shipment_history ?? []} emptyLabel={t('transport.noNextUpdate')} />
            </div>
          ) : (
            order.status === 'confirmed' && (
              <p className="rounded-lg bg-amber-50 p-3 text-sm text-amber-900">
                {t('order.waitingTransporter')}
              </p>
            )
          )}

          <div>
            <h4 className="mb-2 text-sm font-bold text-stone-800">{t('order.timeline')}</h4>
            <Timeline events={order.history ?? []} emptyLabel={t('action.none')} />
          </div>

          {/* Issues: the buyer reports, the farmer replies, the buyer closes. */}
          <div id="issues">
            <IssuesSection
              order={order}
              isBuyer={isBuyer}
              isFarmer={isOwnerFarmer}
              onChanged={() => {
                query.reload()
                onChange?.()
              }}
            />
          </div>
        </div>
      )}
    </Sheet>
  )
}

function TransporterPicker({
  value,
  onChange,
  onAssign,
  onBack,
  busy,
}: {
  value: string
  onChange: (v: string) => void
  onAssign: () => void
  onBack: () => void
  busy: boolean
}) {
  const { t } = useI18n()
  const [search, setSearch] = useState('')
  const accounts = useQuery(
    () => api.accounts({ role: 'transporter', q: search || undefined }),
    [search],
  )
  const list: AccountSummary[] = accounts.data ?? []

  return (
    <div className="space-y-2">
      <Field label={t('order.assignSearch')}>
        <Input
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Ravi…"
          autoComplete="off"
        />
      </Field>
      {accounts.loading && <p className="text-xs text-stone-500">{t('common.loading')}</p>}
      {!accounts.loading && list.length === 0 && !accounts.error && (
        <p className="text-xs text-stone-500">{t('order.assignEmpty')}</p>
      )}
      {list.length > 0 && (
        <ul className="max-h-44 space-y-1 overflow-y-auto" data-testid="transporter-list">
          {list.map((a) => (
            <li key={a.id}>
              <button
                type="button"
                onClick={() => onChange(String(a.id))}
                aria-pressed={value === String(a.id)}
                className={`flex min-h-11 w-full items-center justify-between rounded-lg border px-3 text-sm ${value === String(a.id)
                  ? 'border-leaf-600 bg-leaf-50 font-semibold text-leaf-900'
                  : 'border-stone-300 bg-white text-stone-700'
                  }`}
              >
                <span className="truncate">{a.name}</span>
                <span className="text-xs text-stone-500">#{a.id}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
      <Field label={t('order.assignOld')}>
        <Input
          type="number"
          inputMode="numeric"
          min="1"
          value={value}
          onChange={(e) => onChange(e.target.value)}
          placeholder="123"
        />
      </Field>
      <div className="flex gap-2">
        <Button variant="secondary" className="flex-1" onClick={onBack}>
          {t('order.cancelBtn')}
        </Button>
        <Button className="flex-1" disabled={busy || !value} onClick={onAssign}>
          {busy ? t('order.assigning') : t('order.assignAction')}
        </Button>
      </div>
    </div>
  )
}

function Row({
  label,
  value,
  strong,
  muted,
}: {
  label: string
  value: string
  strong?: boolean
  muted?: boolean
}) {
  return (
    <div className="flex items-baseline justify-between gap-3">
      <dt className="shrink-0 text-stone-600">{label}</dt>
      <dd
        className={
          strong
            ? 'text-right font-bold text-stone-900'
            : muted
              ? 'text-right text-xs italic text-stone-500'
              : 'text-right font-medium text-stone-800'
        }
      >
        {value}
      </dd>
    </div>
  )
}

/** Event history. Instants are shown in India time; date-only values are untouched. */
export function Timeline({
  events,
  emptyLabel,
}: {
  events: (OrderStatusEntry | ShipmentEvent)[]
  emptyLabel: string
}) {
  const { status, role } = useVocab()
  if (events.length === 0) return <p className="text-sm text-stone-600">{emptyLabel}</p>
  return (
    <ol className="space-y-2">
      {events.map((e, i) => (
        <li key={i} className="flex gap-3">
          <div className="flex flex-col items-center">
            <span
              className={`mt-1.5 h-2.5 w-2.5 shrink-0 rounded-full ${i === events.length - 1 ? 'bg-leaf-600' : 'bg-stone-300'
                }`}
            />
            {i < events.length - 1 && <span className="w-px flex-1 bg-stone-200" />}
          </div>
          <div className="min-w-0 pb-2">
            <p className="text-sm font-medium text-stone-800">
              {e.from_status
                ? `${status(e.from_status)} → ${status(e.to_status)}`
                : status(e.to_status)}
            </p>
            <p className="text-xs text-stone-500">
              {formatDateTimeIST(e.created_at)} · {role(e.actor_role)}
            </p>
          </div>
        </li>
      ))}
    </ol>
  )
}
