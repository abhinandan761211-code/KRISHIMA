import { useState } from 'react'
import { Link } from 'react-router-dom'
import { api, ApiError, newIdempotencyKey } from '../api/client'
import type { Listing, Order } from '../api/types'
import { Button, Card, EmptyState, ErrorBanner, Field, Input, Loading, PrimaryAction, SectionTitle, Select, Sheet, StatusBadge } from '../components/ui'
import { OrderDetailSheet } from '../components/OrderDetail'
import { formatDate, formatINR, formatKg, formatPricePerKg, titleCase } from '../lib/format'
import { useQuery } from '../lib/useQuery'
import { useI18n } from '../i18n/context'
import { useVocab } from '../i18n/vocab'
import { useNotifications } from '../notifications/context'
import { PurchaseRequestsPanel } from '../components/PurchaseRequests'
import { MyShopPanel } from '../components/Shop'
import { BuyerOfferSheet } from '../components/SellMyCrops'
import { useAuth } from '../auth/useAuth'

export function MarketplacePage() {
  const { t } = useI18n()
  const { user } = useAuth()
  // Phase 24 — a retailer manages the shop and its tools from here.
  const isRetailer = !!user?.roles.includes('retailer')
  // Phase 19 — the marketplace and the buyer's own purchase requests.
  const [tab, setTab] = useState<'market' | 'requests' | 'shop'>('market')
  const [crop, setCrop] = useState('')
  const [district, setDistrict] = useState('')
  const [applied, setApplied] = useState({ crop: '', district: '' })
  const [requesting, setRequesting] = useState<Listing | null>(null)
  const [offering, setOffering] = useState<Listing | null>(null)

  const crops = useQuery(() => api.crops(), [])
  const districts = useQuery(() => api.districts(), [])
  const listings = useQuery(
    () => api.searchListings({ crop: applied.crop, district: applied.district, limit: 50 }),
    [applied.crop, applied.district],
  )

  function apply(e: React.FormEvent) {
    e.preventDefault()
    setApplied({ crop, district })
  }

  const hasFilters = Boolean(applied.crop || applied.district)

  return (
    <div>
      <SectionTitle>{t('market.title')}</SectionTitle>
      <div className="mb-4 flex gap-1 rounded-lg bg-stone-200 p-1" role="tablist">
        {[
          { key: 'market' as const, label: 'Marketplace' },
          { key: 'requests' as const, label: 'My purchase requests' },
          // Only a retailer has a shop, so the tab is theirs alone.
          ...(isRetailer ? [{ key: 'shop' as const, label: 'My shop' }] : []),
        ].map((item) => (
          <button
            key={item.key}
            role="tab"
            aria-selected={tab === item.key}
            onClick={() => setTab(item.key)}
            className={`min-h-11 flex-1 rounded-md px-2 text-sm font-semibold ${
              tab === item.key ? 'bg-white text-leaf-800 shadow-sm' : 'text-stone-700'
            }`}
          >
            {item.label}
          </button>
        ))}
      </div>

      {tab === 'requests' ? (
        <PurchaseRequestsPanel mode="manage" />
      ) : tab === 'shop' ? (
        <div>
          <SectionTitle>My shop</SectionTitle>
          <MyShopPanel />
        </div>
      ) : (
        <>
      <form onSubmit={apply} className="mb-4 grid grid-cols-1 gap-2 sm:grid-cols-[1fr_1fr_auto]">
        <Select aria-label={t('market.allCrops')} value={crop} onChange={(e) => setCrop(e.target.value)}>
          <option value="">{t('market.allCrops')}</option>
          {(crops.data ?? []).map((c) => (
            <option key={c} value={c}>{titleCase(c)}</option>
          ))}
        </Select>
        <Select aria-label={t('market.allDistricts')} value={district} onChange={(e) => setDistrict(e.target.value)}>
          <option value="">{t('market.allDistricts')}</option>
          {(districts.data ?? []).map((d) => (
            <option key={d} value={d}>{titleCase(d)}</option>
          ))}
        </Select>
        <div className="flex gap-2">
          <Button type="submit" className="flex-1">{t('market.search')}</Button>
          {hasFilters && (
            <Button
              type="button"
              variant="secondary"
              onClick={() => {
                setCrop('')
                setDistrict('')
                setApplied({ crop: '', district: '' })
              }}
            >
              {t('market.clear')}
            </Button>
          )}
        </div>
      </form>

      {listings.error && <ErrorBanner message={listings.error.userMessage} onRetry={listings.reload} />}
      {listings.loading && <Loading label={t('market.finding')} />}

      {!listings.loading && !listings.error && listings.data && (
        <>
          <p className="mb-2 text-xs text-stone-600">
            {t('market.count', { n: listings.data.total })}
            {applied.crop && ` · ${titleCase(applied.crop)}`}
            {applied.district && ` · ${titleCase(applied.district)}`}
          </p>
          {listings.data.items.length === 0 ? (
            <EmptyState
              title={t('market.count', { n: 0 })}
              description={
                hasFilters
                  ? t('market.clear')
                  : t('farmer.nothingWaiting')
              }
            />
          ) : (
            <ul className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              {listings.data.items.map((l) => (
                <li key={l.id}>
                  <Card>
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <h3 className="text-base font-bold capitalize text-stone-900">{l.crop}</h3>
                        <p className="text-xs text-stone-600">
                          {t('market.grade')} {l.grade} · {titleCase(l.district)}
                        </p>
                      </div>
                      <div className="shrink-0 text-right">
                        <p className="text-base font-bold text-leaf-800">{formatINR(l.price_per_kg)}</p>
                        <p className="text-[11px] text-stone-600">{t('market.perKg')}</p>
                      </div>
                    </div>
                    <div className="mt-3 grid grid-cols-2 gap-2 text-sm">
                      <div>
                        <p className="text-[11px] uppercase tracking-wide text-stone-500">{t('market.available')}</p>
                        <p className="font-semibold text-stone-800">{formatKg(l.available_kg)}</p>
                        <p className="text-[11px] text-stone-500">of {formatKg(l.quantity_kg)}</p>
                      </div>
                      <div>
                        <p className="text-[11px] uppercase tracking-wide text-stone-500">{t('market.pickupBy')}</p>
                        <p className="font-semibold text-stone-800">{formatDate(l.pickup_date)}</p>
                      </div>
                    </div>
                    <Button
                      className="mt-3 min-h-12 w-full"
                      onClick={() => setRequesting(l)}
                      disabled={Number(l.available_kg) <= 0}
                    >
                      {Number(l.available_kg) <= 0 ? t('market.soldOut') : t('market.request')}
                    </Button>
                    <Button
                      variant="secondary"
                      className="mt-2 min-h-11 w-full"
                      onClick={() => setOffering(l)}
                      disabled={Number(l.available_kg) <= 0}
                      data-testid="make-offer"
                    >
                      Make an offer
                    </Button>
                  </Card>
                </li>
              ))}
            </ul>
          )}
        </>
      )}

      <RequestOrderSheet listing={requesting} onClose={() => setRequesting(null)} onDone={listings.reload} />
      <BuyerOfferSheet
        listing={offering}
        onClose={() => setOffering(null)}
        onAccepted={() => {
          // The farmer accepted and an order exists; the buyer follows it in My orders.
          setOffering(null)
        }}
      />
        </>
      )}
    </div>
  )
}

/**
 * Request sheet with weak-network behaviour.
 *
 * * The **idempotency key is created once when the sheet opens** and kept for every
 *   retry of that sheet, so a timeout followed by Retry cannot create a second
 *   order — the API returns the first one. It is reset only for a new listing.
 * * Form values are never cleared on failure; the error banner carries a Retry that
 *   resubmits the *same* values with the *same* key.
 * * The submit button is disabled while a request is in flight, and `busy` guards
 *   double taps even if a synthetic double-tap slips through.
 */
function RequestOrderSheet({
  listing,
  onClose,
  onDone,
}: {
  listing: Listing | null
  onClose: () => void
  onDone: () => void
}) {
  const { t } = useI18n()
  const { reload: reloadNotifications } = useNotifications()
  const [quantity, setQuantity] = useState('')
  const [unit, setUnit] = useState<'kg' | 'quintal'>('kg')
  const [error, setError] = useState<string | null>(null)
  const [networkError, setNetworkError] = useState(false)
  const [busy, setBusy] = useState(false)
  const [key, setKey] = useState('')
  const [sentOrder, setSentOrder] = useState<Order | null>(null)

  // Reset the form (and mint a fresh key) whenever a different listing is opened.
  const listingKey = listing?.id ?? 'none'
  const [lastKey, setLastKey] = useState(listingKey)
  if (listingKey !== lastKey) {
    setLastKey(listingKey)
    setQuantity('')
    setUnit('kg')
    setError(null)
    setNetworkError(false)
    setBusy(false)
    setSentOrder(null)
    setKey(listing ? newIdempotencyKey() : '')
  }

  if (!listing) return null

  const qtyKg = Number(quantity) * (unit === 'quintal' ? 100 : 1)
  const price = Number(listing.price_per_kg)
  const subtotal = qtyKg > 0 ? qtyKg * price : 0
  const available = Number(listing.available_kg)

  async function submit(e?: React.FormEvent) {
    e?.preventDefault()
    if (busy) return // ignore a double tap while the first attempt is in flight
    setError(null)
    setNetworkError(false)
    if (!(qtyKg > 0)) {
      setError(t('valid.quantityPositive'))
      return
    }
    if (qtyKg > available) {
      setError(t('valid.quantityTooLarge', { kg: formatKg(listing!.available_kg) }))
      return
    }
    setBusy(true)
    try {
      const order = await api.requestOrderIdempotent(
        { listing_id: listing!.id, quantity, unit },
        key,
      )
      setSentOrder(order)
      onDone()
      reloadNotifications()
    } catch (err) {
      // Values stay exactly as typed; only the message changes.
      if (err instanceof ApiError && err.isTransportFailure) {
        setNetworkError(true)
        setError(t('net.failed'))
      } else if (err instanceof ApiError && err.code === 'conflict') {
        setError(t('valid.listingClosed'))
      } else if (err instanceof ApiError && err.status === 422) {
        setError(
          err.detail.toLowerCase().includes('available')
            ? t('valid.quantityTooLarge', { kg: formatKg(listing!.available_kg) })
            : t('valid.outOfStock'),
        )
      } else {
        setError(err instanceof ApiError ? err.userMessage : t('net.failed'))
      }
    } finally {
      setBusy(false)
    }
  }

  if (sentOrder) {
    return (
      <Sheet open onClose={onClose} title={t('request.sent')}>
        <div className="space-y-3" data-testid="request-sent">
          <p className="rounded-lg border border-leaf-200 bg-leaf-50 p-3 text-sm text-leaf-900" data-testid="request-sent-text">
            {t('request.sent')}
          </p>
          <div className="rounded-lg bg-stone-50 p-3 text-sm">
            <div className="flex justify-between gap-2">
              <span className="text-stone-600">{t('request.totalQty')}</span>
              <span className="font-semibold">{formatKg(sentOrder.quantity_kg)}</span>
            </div>
            <div className="flex justify-between gap-2">
              <span className="text-stone-600">{t('request.estimate')}</span>
              <span className="font-semibold">{formatINR(sentOrder.total_amount)}</span>
            </div>
            <p className="mt-1 text-xs text-stone-500">#{sentOrder.id} · {t('status.requested')}</p>
          </div>
          <div className="flex gap-2">
            <Link to="/orders" className="flex-1">
              <Button variant="secondary" className="w-full">{t('nav.myOrders')}</Button>
            </Link>
            <Button className="flex-1" onClick={onClose}>{t('order.cancelBtn')}</Button>
          </div>
        </div>
      </Sheet>
    )
  }

  return (
    <Sheet open onClose={onClose} title={t('request.title', { crop: titleCase(listing.crop) })}>
      <div className="mb-4 rounded-lg bg-stone-50 p-3 text-sm">
        <div className="flex justify-between gap-2">
          <span className="text-stone-600">{t('market.grade')}</span>
          <span className="font-semibold">{listing.grade}</span>
        </div>
        <div className="flex justify-between gap-2">
          <span className="text-stone-600">{t('order.lockedPrice')}</span>
          <span className="font-semibold">{formatPricePerKg(listing.price_per_kg)}</span>
        </div>
        <div className="flex justify-between gap-2">
          <span className="text-stone-600">{t('order.available')}</span>
          <span className="font-semibold">
            {formatKg(listing.available_kg)} / {formatKg(listing.quantity_kg)}
          </span>
        </div>
        <div className="flex justify-between gap-2">
          <span className="text-stone-600">{t('order.pickup')}</span>
          <span className="font-semibold">{formatDate(listing.pickup_date)}</span>
        </div>
      </div>

      {error && (
        <ErrorBanner
          message={error}
          onRetry={networkError ? () => void submit() : undefined}
          retryLabel={t('request.retry')}
        />
      )}
      {networkError && (
        <p className="-mt-2 mb-3 text-xs text-stone-600" data-testid="kept-note">
          {t('net.kept')} {t('net.duplicateGuard')}
        </p>
      )}

      <form onSubmit={submit} className="space-y-4">
        <div className="grid grid-cols-[1fr_8rem] gap-2">
          <Field label={t('request.quantity')}>
            <Input
              type="number"
              inputMode="decimal"
              min="0"
              step="0.001"
              required
              value={quantity}
              onChange={(e) => setQuantity(e.target.value)}
              placeholder={unit === 'quintal' ? 'e.g. 2' : 'e.g. 200'}
              data-testid="request-quantity"
            />
          </Field>
          <Field label={t('request.unit')} hint={t('request.unitHint')}>
            <Select value={unit} onChange={(e) => setUnit(e.target.value as 'kg' | 'quintal')}>
              <option value="kg">kg</option>
              <option value="quintal">quintal</option>
            </Select>
          </Field>
        </div>
        {qtyKg > 0 && (
          <div className="rounded-lg border border-leaf-200 bg-leaf-50 p-3 text-sm">
            <div className="flex justify-between gap-2">
              <span className="text-leaf-800">{t('request.totalQty')}</span>
              <span className="font-semibold text-leaf-900">{formatKg(qtyKg)}</span>
            </div>
            <div className="flex justify-between gap-2">
              <span className="text-leaf-800">{t('request.estimate')}</span>
              <span className="font-semibold text-leaf-900">{formatINR(subtotal)}</span>
            </div>
            <div className="flex justify-between gap-2">
              <span className="text-leaf-800">{t('order.charges')}</span>
              <span className="text-xs italic text-leaf-800">{t('order.chargesAgreed')}</span>
            </div>
            {qtyKg > available && (
              <p className="mt-1 text-xs font-medium text-red-700">
                {t('request.tooMuch', { kg: formatKg(listing.available_kg) })}
              </p>
            )}
          </div>
        )}
        <p className="text-xs text-stone-600">{t('request.priceNote')}</p>
        <div className="flex gap-2">
          <Button type="button" variant="secondary" className="flex-1" onClick={onClose}>
            {t('common.cancel')}
          </Button>
          <Button
            type="submit"
            className="min-h-12 flex-1"
            disabled={busy || qtyKg <= 0}
            data-testid="send-request"
          >
            {busy ? t('request.sending') : t('request.send')}
          </Button>
        </div>
      </form>
    </Sheet>
  )
}

// ---------------------------------------------------------------- my orders

const ORDER_FILTERS = [
  { value: '', key: 'common.all' },
  { value: 'requested', key: 'status.requested' },
  { value: 'confirmed', key: 'status.confirmed' },
  { value: 'completed', key: 'status.completed' },
  { value: 'cancelled', key: 'status.cancelled' },
] as const

/** Buyer / retailer dashboard: active orders first, then the rest. */
export function MyOrdersPage() {
  const { t } = useI18n()
  const { action: actionLabel } = useVocab()
  const [status, setStatus] = useState<string>('')
  const orders = useQuery(() => api.myOrders({ status: status || undefined }), [status])
  const [detailId, setDetailId] = useState<number | null>(null)

  const items: Order[] = orders.data?.items ?? []
  // Live issues per order, shipped with the list, so a problem is visible from the
  // list without opening every order.
  const issueCounts = orders.data?.issue_counts ?? {}
  const active = items.filter((o) => o.status === 'requested' || o.status === 'confirmed')
  const others = items.filter((o) => o.status !== 'requested' && o.status !== 'confirmed')

  return (
    <div>
      <SectionTitle>{t('buyer.ordersTitle')}</SectionTitle>

      <Link to="/market" className="mb-1 block" data-testid="first-action-buyer">
        <PrimaryAction data-testid="buyer-primary">{t('first.buyerAction')}</PrimaryAction>
      </Link>
      <p className="mb-4 text-xs text-stone-600">{t('first.buyerHint')}</p>

      {orders.error && <ErrorBanner message={orders.error.userMessage} onRetry={orders.reload} />}

      {active.length > 0 && (
        <section className="mb-5" data-testid="active-orders">
          <div className="mb-2 flex items-center justify-between gap-2">
            <h3 className="text-sm font-bold text-stone-900">{t('buyer.activeOrders')}</h3>
            <span className="rounded-full bg-amber-100 px-2 py-0.5 text-xs font-bold text-amber-900">
              {active.length}
            </span>
          </div>
          <ul className="space-y-3">
            {active.map((o) => (
              <li key={o.id}>
                <OrderRow
                  order={o}
                  onOpen={() => setDetailId(o.id)}
                  note={actionLabel(o.next_action)}
                  openIssues={issueCounts[o.id]}
                />
              </li>
            ))}
          </ul>
        </section>
      )}

      <div className="mb-4 flex gap-1 overflow-x-auto pb-1">
        {ORDER_FILTERS.map((f) => (
          <button
            key={f.value}
            onClick={() => setStatus(f.value)}
            aria-pressed={status === f.value}
            className={`min-h-10 shrink-0 rounded-full px-3 text-sm font-medium ${status === f.value ? 'bg-leaf-600 text-white' : 'bg-white text-stone-700 ring-1 ring-stone-200'
              }`}
          >
            {t(f.key)}
          </button>
        ))}
      </div>

      {orders.loading && <Loading label={t('common.loading')} />}
      {!orders.loading && orders.data && items.length === 0 && (
        <div data-testid="buyer-empty">
          <EmptyState
            title={status ? t('buyer.activeHint') : t('empty.buyerTitle')}
            description={status ? t('buyer.primary') : t('empty.buyerBody')}
            action={
              <Link to="/market">
                <Button data-testid="first-action-buyer">{t('first.buyerAction')}</Button>
              </Link>
            }
          />
        </div>
      )}
      {others.length > 0 && (
        <ul className="space-y-3">
          {others.map((o) => (
            <li key={o.id}>
              <OrderRow order={o} onOpen={() => setDetailId(o.id)} note={actionLabel(o.next_action)} openIssues={issueCounts[o.id]} />
            </li>
          ))}
        </ul>
      )}

      <OrderDetailSheet orderId={detailId} onClose={() => setDetailId(null)} onChange={orders.reload} />
    </div>
  )
}

function OrderRow({
  order,
  note,
  onOpen,
  openIssues,
}: {
  order: Order
  note?: string
  onOpen: () => void
  openIssues?: number
}) {
  const { t } = useI18n()
  return (
    <button onClick={onOpen} className="w-full text-left" data-testid="order-row" data-order-id={order.id}>
      <Card className="hover:border-leaf-300">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <p className="text-sm font-bold text-stone-900">
              <span className="capitalize">{order.crop}</span> · {formatKg(order.quantity_kg)}
            </p>
            <p className="text-xs text-stone-600">
              #{order.id} · {t('order.grade')} {order.grade ?? '—'} · {formatPricePerKg(order.price_per_kg)}
            </p>
          </div>
          <div className="flex shrink-0 flex-col items-end gap-1">
            <StatusBadge status={order.shipment?.status ?? order.status} kind={order.shipment ? 'shipment' : 'order'} />
            {order.shipment && order.shipment.status === 'cancelled' && <StatusBadge status={order.status} />}
            {openIssues ? (
              <span
                className="rounded-full bg-amber-100 px-2 py-0.5 text-[11px] font-bold text-amber-900 ring-1 ring-inset ring-amber-300"
                data-testid="issue-badge"
              >
                {t('issue.badge', { n: openIssues })}
              </span>
            ) : null}
          </div>
        </div>
        <div className="mt-2 flex items-center justify-between gap-2 text-sm">
          <span className="text-stone-600">{t('order.subtotal')}</span>
          <span className="font-semibold text-stone-900">{formatINR(order.total_amount)}</span>
        </div>
        {note && (
          <p className="mt-1.5 text-xs font-semibold text-leaf-700" data-testid="order-next-action">
            {note}
            {note !== t('action.none') ? ' →' : ''}
          </p>
        )}
      </Card>
    </button>
  )
}

export { OrderRow }
