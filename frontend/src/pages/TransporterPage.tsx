import { useEffect, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { api, ApiError } from '../api/client'
import type { Order, DeliveryOutcome, ShipmentStatus } from '../api/types'
import { Button, Card, EmptyState, ErrorBanner, Loading, SectionTitle, StatusBadge } from '../components/ui'
import { Timeline } from '../components/OrderDetail'
import { QuoteCard } from '../components/Quote'
import { DeliveryProofForm } from '../components/DeliveryProofForm'
import { DeliveryProofCard } from '../components/DeliveryProof'
import { formatDate, formatDateTimeIST, formatKg, formatPickupWindow } from '../lib/format'
import { useQuery } from '../lib/useQuery'
import { useI18n } from '../i18n/context'
import { useVocab } from '../i18n/vocab'
import { useNotifications } from '../notifications/context'

/** The single legal next step for each shipment state — mirrors the API. */
const NEXT_STEP: Record<string, ShipmentStatus | undefined> = {
  assigned: 'picked_up',
  picked_up: 'in_transit',
  in_transit: 'delivered',
}

/**
 * Transporter dashboard.
 *
 * The first thing on the screen is the shipment that needs an update, with one
 * large button for the **next valid update** and its state in words. Completed
 * and cancelled shipments sink below, so a driver in the field never has to
 * hunt for the button.
 */
export function TransporterPage() {
  const { t } = useI18n()
  const { step: stepLabel } = useVocab()
  const shipments = useQuery(() => api.myShipments(), [])
  const notifications = useNotifications()
  const [searchParams] = useSearchParams()
  const [openId, setOpenId] = useState<number | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState<number | null>(null)
  // Optimistic outcomes for the shipments updated in this session, keyed by
  // shipment id, so the button reflects the change during the request instead of
  // offering the same step again (a second tap would be refused with a 409).
  const [optimistic, setOptimistic] = useState<Record<number, ShipmentStatus>>({})

  // A notification links straight to one shipment.
  const focus = searchParams.get('shipment')

  useEffect(() => {
    if (!shipments.data || !focus) return
    const match = shipments.data.items.find((o) => o.shipment?.id === Number(focus))
    if (match) setOpenId(match.id)
  }, [shipments.data, focus])

  async function advance(order: Order, outcome?: DeliveryOutcome) {
    const shipment = order.shipment
    if (!shipment) return
    const current = optimistic[shipment.id] ?? shipment.status
    const next = NEXT_STEP[current]
    if (!next) return
    if (busy !== null) return // ignore a double tap
    setBusy(shipment.id)
    setError(null)
    // Move the card on immediately; the reload confirms it a moment later.
    setOptimistic((prev) => ({ ...prev, [shipment.id]: next }))
    try {
      await api.updateShipmentStatus(shipment.id, {
        status: next,
        ...(outcome?.note ? { delivery_note: outcome.note } : {}),
        ...(outcome?.proofPath ? { proof_storage_path: outcome.proofPath } : {}),
      })
      void notifications.reload()
    } catch (err) {
      // Roll the optimistic step back so the real state is shown.
      setOptimistic((prev) => {
        const copy = { ...prev }
        delete copy[shipment.id]
        return copy
      })
      if (err instanceof ApiError && err.code === 'conflict') {
        setError(`${t('transport.nextUpdate')}: ${err.detail}`)
      } else {
        setError(err instanceof ApiError ? err.userMessage : t('net.failed'))
      }
    } finally {
      shipments.reload()
      setBusy(null)
    }
  }

  const items: Order[] = shipments.data?.items ?? []
  const effective = (o: Order) =>
    o.shipment ? optimistic[o.shipment.id] ?? o.shipment.status : undefined
  const actionable = items.filter((o) => effective(o) && NEXT_STEP[effective(o)!])
  const done = items.filter((o) => !effective(o) || !NEXT_STEP[effective(o)!])

  return (
    <div>
      <SectionTitle>{t('transport.title')}</SectionTitle>
      {error && <ErrorBanner message={error} onDismiss={() => setError(null)} />}
      {shipments.error && <ErrorBanner message={shipments.error.userMessage} onRetry={shipments.reload} />}
      {shipments.loading && <Loading label={t('common.loading')} />}

      {!shipments.loading && shipments.data && items.length === 0 && (
        <div data-testid="transporter-empty">
          <EmptyState
            title={t('empty.transporterTitle')}
            description={t('empty.transporterBody')}
            action={
              <Button variant="secondary" onClick={() => shipments.reload()} data-testid="first-action-transporter">
                {t('first.transporterAction')}
              </Button>
            }
          />
        </div>
      )}

      {actionable.length > 0 && (
        <section className="mb-5" data-testid="actionable-shipments">
          <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-stone-500">
            {t('transport.nextUpdate')}
          </p>
          <ul className="space-y-3">
            {actionable.map((o) => (
              <li key={o.id}>
                <ShipmentCard
                  order={o}
                  status={effective(o) ?? o.shipment?.status ?? ''}
                  busy={busy === o.shipment?.id}
                  stepLabel={stepLabel}
                  onAdvance={(outcome) => void advance(o, outcome)}
                  open={openId === o.id}
                  onToggle={() => setOpenId(openId === o.id ? null : o.id)}
                  highlight={String(o.shipment?.id) === focus}
                />
              </li>
            ))}
          </ul>
        </section>
      )}

      {done.length > 0 && (
        <section>
          <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-stone-500">
            {t('status.delivered')} / {t('status.cancelled')}
          </p>
          <ul className="space-y-3">
            {done.map((o) => (
              <li key={o.id}>
                <ShipmentCard
                  order={o}
                  status={effective(o) ?? o.shipment?.status ?? ''}
                  busy={false}
                  stepLabel={stepLabel}
                  onAdvance={() => undefined}
                  open={openId === o.id}
                  onToggle={() => setOpenId(openId === o.id ? null : o.id)}
                />
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  )
}

function ShipmentCard({
  order,
  status,
  busy,
  stepLabel,
  onAdvance,
  open,
  onToggle,
  highlight,
}: {
  order: Order
  status: string
  busy: boolean
  stepLabel: (s: string) => string
  onAdvance: (outcome?: DeliveryOutcome) => void
  open: boolean
  onToggle: () => void
  highlight?: boolean
}) {
  const { t } = useI18n()
  const shipment = order.shipment
  if (!shipment) return null
  const next = NEXT_STEP[status]

  return (
    <Card className={highlight ? 'border-leaf-400 ring-2 ring-leaf-200' : ''}>
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <h3 className="text-base font-bold capitalize text-stone-900">{order.crop}</h3>
          <p className="text-xs text-stone-600">
            {t('order.title', { id: order.id })} · {formatKg(order.quantity_kg)} · {order.district}
          </p>
        </div>
        <div className="flex shrink-0 flex-col items-end gap-1">
          <StatusBadge status={status} kind="shipment" />
          <StatusBadge status={order.status} />
        </div>
      </div>

      <dl className="mt-3 grid grid-cols-2 gap-2 text-xs">
        <div>
          <dt className="text-stone-500">{t('order.requested')}</dt>
          <dd className="font-medium text-stone-800">{formatDateTimeIST(shipment.assigned_at)}</dd>
        </div>
        <div>
          <dt className="text-stone-500">{t('order.pickup')}</dt>
          <dd className="font-medium text-stone-800">{formatDate(order.pickup_date ?? null)}</dd>
        </div>
      </dl>

      {next && next === 'delivered' && shipment ? (
        <DeliveryProofForm
          shipmentId={shipment.id}
          busy={busy}
          onDeliver={onAdvance}
        />
      ) : null}

      <div className="mt-3 flex flex-col gap-2 sm:flex-row">
        {next ? (
          <Button
            className="min-h-12 flex-1"
            disabled={busy}
            onClick={() => onAdvance()}
            data-testid="next-shipment-update"
            data-next={next}
          >
            {busy ? t('step.updating') : stepLabel(next)}
          </Button>
        ) : (
          <p className="flex flex-1 items-center justify-center rounded-lg bg-stone-100 px-3 py-3 text-center text-sm text-stone-700">
            {t('transport.noNextUpdate')}
          </p>
        )}
        <Button variant="secondary" className="min-h-12" onClick={onToggle}>
          {open ? t('common.close') : t('order.timeline')}
        </Button>
      </div>

      {open && (
        <div className="mt-3 space-y-3 border-t border-stone-100 pt-3">
          {/* The assigned transporter quotes the trip; the farmer accepts it. */}
          <QuoteCard
            orderId={order.id}
            shipmentId={shipment.id}
            isFarmer={false}
            isTransporter
            onAccepted={() => undefined}
          />
          <ShipmentDetails shipmentId={shipment.id} />
        </div>
      )}
    </Card>
  )
}

function ShipmentDetails({ shipmentId }: { shipmentId: number }) {
  const { t } = useI18n()
  const detail = useQuery(() => api.shipmentDetail(shipmentId), [shipmentId])
  if (detail.loading) return <Loading label={t('common.loading')} />
  if (detail.error) return <ErrorBanner message={detail.error.userMessage} onRetry={detail.reload} />
  if (!detail.data) return null
  const pickup = detail.data.pickup_details
  return (
    <div className="mt-3 border-t border-stone-100 pt-3">
      {pickup ? (
        <div className="mb-3 rounded-lg border border-leaf-200 bg-leaf-50/60 p-3" data-testid="shipment-pickup">
          <p className="text-sm font-bold text-stone-900">{t('pickup.title')}</p>
          <p className="mt-1 text-sm font-semibold text-stone-900" data-testid="shipment-pickup-window">
            {formatPickupWindow(pickup.pickup_from, pickup.pickup_to)}
          </p>
          <p className="mt-1 text-sm text-stone-800">{pickup.address}</p>
          {pickup.contact_note && (
            <p className="mt-1 text-xs text-stone-600">{pickup.contact_note}</p>
          )}
        </div>
      ) : (
        <p className="mb-2 text-xs text-stone-600" data-testid="shipment-pickup-none">
          {t('pickup.none')}
        </p>
      )}
      {detail.data.receipt_confirmed_at && (
        <p className="mb-2 text-xs font-medium text-leaf-800" data-testid="shipment-receipt">
          {t('receipt.byBuyer')} · {formatDateTimeIST(detail.data.receipt_confirmed_at)}
        </p>
      )}
      {detail.data.pickup_date && (
        <p className="mb-2 text-xs text-stone-600">
          {t('order.pickup')}:{' '}
          <span className="font-medium text-stone-800">{formatDate(detail.data.pickup_date)}</span>
          {detail.data.grade && ` · ${t('order.grade')} ${detail.data.grade}`}
        </p>
      )}
      {detail.data.delivery_proof && (
        <DeliveryProofCard proof={detail.data.delivery_proof} />
      )}
      <Timeline events={detail.data.history ?? []} emptyLabel={t('transport.noNextUpdate')} />
    </div>
  )
}
