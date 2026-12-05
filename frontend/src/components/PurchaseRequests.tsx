import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api, ApiError } from '../api/client'
import type { CounterOffer, Listing, Offer, PurchaseRequest, PurchaseRequestUpdatePayload } from '../api/types'
import { Button, Card, EmptyState, ErrorBanner, Field, Input, Loading, Select, Sheet } from './ui'
import { formatDate, formatEnteredQuantity, formatINR, formatKg, titleCase, todayPlusDays } from '../lib/format'
import { useQuery } from '../lib/useQuery'

/**
 * Purchase requests (Phase 19) and Find Buyers. All text is English.
 *
 * * **Buyer / Retailer** (`mode="manage"`): post, edit and close **their own** requests,
 *   with their full history including closed and expired ones.
 * * **Farmer** (`mode="browse"`): the **Find Buyers** list — open requests only. Closed
 *   requests, and ones whose required-by day has passed in India, are excluded by the API.
 *
 * Crop and district options come from the same catalogues the marketplace uses, and
 * quantities accept kg or quintals (stored in kg by the API).
 */

const UNIT_HINT = '1 quintal = 100 kg'

export function PurchaseRequestsPanel({ mode }: { mode: 'manage' | 'browse' }) {
  const crops = useQuery(() => api.crops(), [])
  const districts = useQuery(() => api.districts(), [])
  const [crop, setCrop] = useState('')
  const [district, setDistrict] = useState('')
  const [editing, setEditing] = useState<PurchaseRequest | 'new' | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  // Which request the farmer is composing an offer for.
  const [offering, setOffering] = useState<PurchaseRequest | null>(null)

  const list = useQuery(
    () =>
      mode === 'manage'
        ? api.myPurchaseRequests({ crop, district, limit: 100, include_closed: true })
        : api.browsePurchaseRequests({ crop, district, limit: 100 }),
    [mode, crop, district],
  )
  // Counters move in both directions (buyer proposes, farmer answers). There is no live feed,
  // so coming back to the tab re-reads the request and its offers rather than showing stale
  // "waiting" states. `list.reload()` is stable and list identity is all that matters here.
  const reloadOnFocus = () => {
    if (document.visibilityState === 'visible') list.reload()
  }
  useEffect(() => {
    window.addEventListener('focus', reloadOnFocus)
    document.addEventListener('visibilitychange', reloadOnFocus)
    return () => {
      window.removeEventListener('focus', reloadOnFocus)
      document.removeEventListener('visibilitychange', reloadOnFocus)
    }
    // `reload` is a stable callback from useQuery; re-subscribing per render would be churn.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const items = list.data?.items ?? []

  async function close(req: PurchaseRequest) {
    if (!window.confirm(`Close this request for ${formatKg(req.quantity_kg)} of ${req.crop}?`)) return
    try {
      await api.closePurchaseRequest(req.id)
      setNotice('Request closed. Farmers can no longer see it.')
      list.reload()
    } catch (err) {
      setNotice(err instanceof ApiError ? err.userMessage : 'Could not close the request.')
    }
  }

  return (
    <div data-testid={mode === 'manage' ? 'my-requests' : 'find-buyers'}>
      <div className="mb-3 flex items-center justify-between gap-2">
        <h3 className="text-base font-bold text-stone-900">
          {mode === 'manage' ? 'My purchase requests' : 'Find buyers'}
        </h3>
        {mode === 'manage' && (
          <Button className="min-h-11" data-testid="post-request" onClick={() => setEditing('new')}>
            Post request
          </Button>
        )}
      </div>
      {mode === 'browse' && (
        <p className="-mt-2 mb-3 text-xs text-stone-600">
          Open requests only. Closed requests, and ones past their required-by date, are hidden.
        </p>
      )}

      <div className="mb-3 grid grid-cols-1 gap-2">
        <Select aria-label="Crop" value={crop} onChange={(e) => setCrop(e.target.value)} data-testid="request-crop-filter">
          <option value="">All crops</option>
          {(crops.data ?? []).map((c) => (
            <option key={c} value={c}>{titleCase(c)}</option>
          ))}
        </Select>
        <Select
          aria-label="District"
          value={district}
          onChange={(e) => setDistrict(e.target.value)}
          data-testid="request-district-filter"
        >
          <option value="">All districts</option>
          {(districts.data ?? []).map((d) => (
            <option key={d} value={d}>{titleCase(d)}</option>
          ))}
        </Select>
      </div>

      {notice && (
        <div role="status" className="mb-3 rounded-lg border border-leaf-200 bg-leaf-50 p-3 text-sm text-leaf-900">
          {notice}
        </div>
      )}
      {list.error && <ErrorBanner message={list.error.userMessage} onRetry={list.reload} />}
      {list.loading && !list.data && <Loading label="Loading requests…" />}

      {!list.loading && list.data && items.length === 0 && (
        <div data-testid="requests-empty">
          <EmptyState
            title={mode === 'manage' ? 'No requests yet' : 'No open requests right now'}
            description={
              mode === 'manage'
                ? 'Post what you want to buy and farmers will see it.'
                : 'Try clearing the filters, or check back soon.'
            }
            action={
              mode === 'manage' ? (
                <Button data-testid="post-first-request" onClick={() => setEditing('new')}>
                  Post request
                </Button>
              ) : undefined
            }
          />
        </div>
      )}

      <ul className="space-y-2">
        {items.map((req) => (
          <li key={req.id}>
            <Card>
              <div
                data-testid="request-row"
                data-request-id={req.id}
                data-status={req.status}
                data-expired={req.expired ? 'yes' : 'no'}
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <p className="truncate text-sm font-bold text-stone-900">
                      {/* Capitalise the crop only — never the unit ("2,000 kg", not "Kg"). */}
                      <span className="capitalize">{req.crop}</span> · {formatKg(req.quantity_kg)}
                    </p>
                    <p className="text-xs text-stone-600">
                      {titleCase(req.district)} · needed by {formatDate(req.required_by)}
                    </p>
                    <p className="text-[11px] text-stone-500">
                      {mode === 'manage'
                        ? `Entered as ${formatEnteredQuantity(req.input_quantity, req.input_unit)}`
                        : `From ${req.requester_name ?? 'a buyer'}`}
                    </p>
                    {/* Server-computed remaining: requested minus confirmed/completed orders. */}
                    {req.remaining_kg != null && (
                      <p className="mt-0.5 text-[11px] font-semibold text-leaf-800" data-testid="request-remaining">
                        {Number(req.remaining_kg) > 0
                          ? `Still needed: ${formatKg(req.remaining_kg)}`
                          : 'Fully filled'}
                      </p>
                    )}
                  </div>
                  <div className="shrink-0 text-right">
                    <p className="text-[11px] uppercase tracking-wide text-stone-500">Max</p>
                    <p className="text-sm font-bold text-leaf-800" data-testid="request-max-price">
                      {formatINR(req.max_price_per_kg)}/kg
                    </p>
                  </div>
                </div>

                {mode === 'manage' && (
                  <div className="mt-1 flex items-center gap-2 text-[11px]">
                    <span
                      className={`rounded-full px-2 py-0.5 font-semibold ring-1 ring-inset ${req.status === 'open'
                          ? 'bg-leaf-50 text-leaf-900 ring-leaf-200'
                          : 'bg-stone-100 text-stone-700 ring-stone-200'
                        }`}
                      data-testid="request-status"
                    >
                      {req.status === 'open' ? 'Open' : 'Closed'}
                    </span>
                    {req.expired && req.status === 'open' && (
                      <span className="font-medium text-amber-800" data-testid="request-expired">
                        Past its required-by date — hidden from farmers
                      </span>
                    )}
                  </div>
                )}

                {req.notes && <p className="mt-1 text-xs text-stone-600">{req.notes}</p>}

                {mode === 'browse' ? (
                  <FarmerOfferBlock
                    request={req}
                    onOffer={() => setOffering(req)}
                    onChanged={() => {
                      list.reload()
                    }}
                  />
                ) : (
                  <BuyerOffersBlock request={req} onChanged={() => list.reload()} />
                )}

                {mode === 'manage' && req.status === 'open' && (
                  <div className="mt-2 flex gap-2">
                    <Button
                      variant="secondary"
                      className="min-h-10 flex-1 px-3 text-xs"
                      data-testid="edit-request"
                      onClick={() => setEditing(req)}
                    >
                      Edit
                    </Button>
                    <Button
                      variant="ghost"
                      className="min-h-10 flex-1 px-3 text-xs"
                      data-testid="close-request"
                      onClick={() => void close(req)}
                    >
                      Close
                    </Button>
                  </div>
                )}
              </div>
            </Card>
          </li>
        ))}
      </ul>

      <RequestForm
        key={editing === 'new' ? 'new' : (editing?.id ?? 'closed')}
        request={editing === 'new' ? null : editing}
        open={editing !== null}
        onClose={() => setEditing(null)}
        onSaved={(msg) => {
          setEditing(null)
          setNotice(msg)
          list.reload()
        }}
      />

      <OfferForm
        request={offering}
        onClose={() => setOffering(null)}
        onSaved={(msg) => {
          setOffering(null)
          setNotice(msg)
          list.reload()
        }}
      />

      {mode === 'browse' && <MyOffersSection />}
    </div>
  )
}

/**
 * The farmer's own offers.
 *
 * Shown under **Find buyers** because an offer outlives the request it was sent to: once a
 * request is fully filled it drops out of the open list above, so this is where the farmer
 * can still see that offer and its outcome (for example, **Accepted**).
 *
 * A countered offer shows the buyer's **original** rate and the **proposed** one, with
 * **Agree** and **Decline** — the only actions here; everything else is decided by the buyer.
 * After agreeing, the buyer's revised offer shows **Waiting for Buyer to accept**.
 */
function MyOffersSection() {
  const offers = useQuery(() => api.myOffers(), [])
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState<number | null>(null)
  const items = offers.data?.items ?? []

  async function respond(counter: CounterOffer, agree: boolean) {
    setError(null)
    setBusy(counter.id)
    try {
      if (agree) await api.agreeCounter(counter.id)
      else await api.declineCounter(counter.id)
      offers.reload()
    } catch (err) {
      // 409/404 carry the server's reason (already answered, offer gone, request closed).
      setError(err instanceof ApiError ? err.userMessage : 'Could not answer the counter-offer.')
      // Our copy is stale either way; reload so the list and the message agree.
      offers.reload()
    } finally {
      setBusy(null)
    }
  }

  return (
    <section className="mt-6 border-t border-stone-200 pt-4" data-testid="my-offers">
      <div className="mb-1 flex items-baseline justify-between gap-2">
        <h3 className="text-base font-bold text-stone-900">My offers</h3>
        {offers.data && (
          <span className="text-xs text-stone-600" data-testid="my-offers-total">
            {offers.data.total} {offers.data.total === 1 ? 'offer' : 'offers'}
          </span>
        )}
      </div>
      <p className="mb-3 text-xs text-stone-600">
        Offers you have sent to buyers, including past ones. Answer a buyer's counter-offer
        here.
      </p>

      {error && (
        <div
          role="alert"
          className="mb-2 rounded bg-red-50 p-2 text-[11px] text-red-900"
          data-testid="my-offers-error"
        >
          {error}
        </div>
      )}
      {offers.error && (
        <ErrorBanner
          message={offers.error.userMessage}
          onRetry={offers.reload}
          retryLabel="Try again"
        />
      )}
      {offers.loading && !offers.data && <Loading label="Loading your offers\u2026" />}

      {!offers.loading && offers.data && items.length === 0 && (
        <div data-testid="my-offers-empty">
          <EmptyState
            title="No offers yet"
            description="Send an offer on a buyer's request above and it will appear here."
          />
        </div>
      )}

      <ul className="space-y-2">
        {items.map((offer) => (
          <li key={offer.id}>
            <FarmerOfferCard
              offer={offer}
              onRespond={(counter, agree) => void respond(counter, agree)}
              busyCounterId={busy}
            />
          </li>
        ))}
      </ul>
    </section>
  )
}

/** One offer in the farmer's list, with its counter-offer exchange. */
function FarmerOfferCard({
  offer,
  onRespond,
  busyCounterId,
}: {
  offer: Offer
  onRespond: (counter: CounterOffer, agree: boolean) => void
  busyCounterId: number | null
}) {
  const counters = useQuery(() => api.offerCounters(offer.id), [offer.id, offer.status])
  const items: CounterOffer[] = counters.data?.items ?? []
  const open = items.find((c) => c.status === 'open') ?? null
  const past = items.filter((c) => c.status !== 'open')

  return (
    <div
      className="rounded-lg bg-stone-50 p-2"
      data-testid="my-offer-history-row"
      data-offer-id={offer.id}
      data-status={offer.status}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="text-xs font-semibold text-stone-900">
            <span className="capitalize">{offer.crop ?? 'Request'}</span> · Request{' '}
            <span data-testid="my-offer-request-ref">#{offer.request_id}</span>
          </p>
          <p className="text-[11px] text-stone-600" data-testid="my-offer-amount">
            {formatKg(offer.quantity_kg)} at {formatINR(offer.price_per_kg)}/kg
          </p>
          <p className="text-[11px] text-stone-500">
            Sent {formatDate(offer.created_at.slice(0, 10))}
          </p>
          {offer.status === 'superseded' && (
            <p className="text-[11px] font-medium text-stone-600" data-testid="my-offer-superseded-note">
              Replaced by the agreed rate — original {formatINR(offer.price_per_kg)}/kg
            </p>
          )}
          {offer.status === 'pending' && offer.countered_from != null && (
            <p className="text-[11px] font-semibold text-amber-800" data-testid="my-offer-waiting-buyer">
              Waiting for Buyer to accept
            </p>
          )}
        </div>
        <div className="shrink-0">
          <OfferStatusChip status={offer.status} />
        </div>
      </div>

      {open && (
        <div className="mt-1 rounded-md border border-amber-200 bg-amber-50 p-2" data-testid="farmer-counter-open">
          <p className="text-[11px] font-semibold text-amber-900">
            Buyer countered with {formatINR(open.proposed_price_per_kg)}/kg
          </p>
          <p className="text-[11px] text-stone-700" data-testid="farmer-counter-rates">
            Your rate: <strong data-testid="counter-original-rate">{formatINR(open.original_price_per_kg)}/kg</strong>
            {' → '}
            Proposed: <strong data-testid="counter-proposed-rate">{formatINR(open.proposed_price_per_kg)}/kg</strong>
            {' · '}
            {formatKg(open.quantity_kg)}
          </p>
          {open.message && <p className="text-[11px] text-stone-600">{open.message}</p>}
          <div className="mt-1 flex gap-2">
            <Button
              className="min-h-9 flex-1 px-2 text-[11px]"
              data-testid="counter-agree"
              disabled={busyCounterId === open.id}
              onClick={() => onRespond(open, true)}
            >
              {busyCounterId === open.id ? 'Working…' : 'Agree'}
            </Button>
            <Button
              variant="ghost"
              className="min-h-9 flex-1 px-2 text-[11px]"
              data-testid="counter-decline"
              disabled={busyCounterId === open.id}
              onClick={() => onRespond(open, false)}
            >
              Decline
            </Button>
          </div>
        </div>
      )}

      {past.length > 0 && (
        <ul className="mt-1 space-y-1" data-testid="farmer-counter-history">
          {past.map((c) => (
            <li
              key={c.id}
              className="flex items-start justify-between gap-2 border-t border-stone-200 pt-1"
              data-testid="farmer-counter-history-row"
              data-status={c.status}
            >
              <p className="text-[11px] text-stone-600" data-testid="farmer-counter-history-terms">
                Countered {formatINR(c.original_price_per_kg)}/kg →{' '}
                {formatINR(c.proposed_price_per_kg)}/kg
              </p>
              <CounterStatusChip status={c.status} />
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

function RequestForm({
  request,
  open,
  onClose,
  onSaved,
}: {
  request: PurchaseRequest | null
  open: boolean
  onClose: () => void
  onSaved: (message: string) => void
}) {
  const crops = useQuery(() => api.crops(), [])
  const districts = useQuery(() => api.districts(), [])

  const [crop, setCrop] = useState(request?.crop ?? 'onion')
  const [quantity, setQuantity] = useState(request ? String(Number(request.input_quantity)) : '')
  const [unit, setUnit] = useState<'kg' | 'quintal'>((request?.input_unit as 'kg' | 'quintal') ?? 'quintal')
  const [district, setDistrict] = useState(request?.district ?? 'nashik')
  const [price, setPrice] = useState(request ? request.max_price_per_kg : '')
  const [requiredBy, setRequiredBy] = useState(request?.required_by ?? todayPlusDays(7))
  const [notes, setNotes] = useState(request?.notes ?? '')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const enteredKg = Number(quantity || 0) * (unit === 'quintal' ? 100 : 1)

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    if (busy) return
    setBusy(true)
    setError(null)
    try {
      const body = {
        crop,
        quantity,
        unit,
        district,
        max_price_per_kg: price,
        required_by: requiredBy,
        notes: notes.trim() || null,
      }
      if (request) {
        await api.updatePurchaseRequest(request.id, body as PurchaseRequestUpdatePayload)
        onSaved('Request updated.')
      } else {
        await api.createPurchaseRequest(body)
        onSaved('Request posted. Farmers can see it now.')
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : 'Could not save the request. Try again.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Sheet open={open} onClose={onClose} title={request ? 'Edit request' : 'Post a purchase request'}>
      <form onSubmit={submit} className="space-y-3" data-testid="request-form">
        {error && <ErrorBanner message={error} onDismiss={() => setError(null)} />}

        <div className="grid grid-cols-2 gap-2">
          <Field label="Crop">
            <Select value={crop} onChange={(e) => setCrop(e.target.value)} data-testid="form-crop">
              {(crops.data ?? [crop]).map((c) => (
                <option key={c} value={c}>{titleCase(c)}</option>
              ))}
            </Select>
          </Field>
          <Field label="District">
            <Select value={district} onChange={(e) => setDistrict(e.target.value)} data-testid="form-district">
              {(districts.data ?? [district]).map((d) => (
                <option key={d} value={d}>{titleCase(d)}</option>
              ))}
            </Select>
          </Field>
        </div>

        <div className="grid grid-cols-[1fr_7rem] gap-2">
          <Field label="Quantity needed">
            <Input
              required
              type="number"
              inputMode="decimal"
              min="0.001"
              step="0.001"
              value={quantity}
              onChange={(e) => setQuantity(e.target.value)}
              placeholder={unit === 'quintal' ? 'e.g. 20' : 'e.g. 2000'}
              data-testid="form-quantity"
            />
          </Field>
          <Field label="Unit" hint={UNIT_HINT}>
            <Select value={unit} onChange={(e) => setUnit(e.target.value as 'kg' | 'quintal')} data-testid="form-unit">
              <option value="quintal">quintal</option>
              <option value="kg">kg</option>
            </Select>
          </Field>
        </div>
        {enteredKg > 0 && (
          <p className="-mt-2 text-xs text-stone-500" data-testid="form-converted">
            Stored as {formatKg(enteredKg)}
            {unit === 'quintal' ? ` — ${quantity} quintal × 100` : ''}
          </p>
        )}

        <div className="grid grid-cols-2 gap-2">
          <Field label="Max price (₹ / kg)">
            <Input
              required
              type="number"
              inputMode="decimal"
              min="0.01"
              step="0.01"
              value={price}
              onChange={(e) => setPrice(e.target.value)}
              placeholder="18.50"
              data-testid="form-price"
            />
          </Field>
          <Field label="Needed by">
            <Input
              required
              type="date"
              min={todayPlusDays(1)}
              value={requiredBy}
              onChange={(e) => setRequiredBy(e.target.value)}
              data-testid="form-required-by"
            />
          </Field>
        </div>

        <Field label="Notes (optional)">
          <Input
            maxLength={500}
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
            placeholder="Grade A, picked up from the mandi"
            data-testid="form-notes"
          />
        </Field>

        <Button type="submit" className="min-h-12 w-full" disabled={busy} data-testid="form-save">
          {busy ? 'Saving…' : request ? 'Save changes' : 'Post request'}
        </Button>
      </form>
    </Sheet>
  )
}

/** Status chip for a counter-offer, beside the offer's own chip. */
function CounterStatusChip({ status }: { status: string }) {
  const tone =
    status === 'open'
      ? 'bg-amber-50 text-amber-900 ring-amber-200'
      : status === 'agreed'
        ? 'bg-leaf-50 text-leaf-900 ring-leaf-200'
        : status === 'declined'
          ? 'bg-red-50 text-red-800 ring-red-200'
          : 'bg-stone-100 text-stone-700 ring-stone-200'
  const label =
    status === 'open'
      ? 'Waiting for Farmer response'
      : status === 'agreed'
        ? 'Agreed'
        : status === 'declined'
          ? 'Declined'
          : 'Withdrawn'
  return (
    <span
      className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ring-1 ring-inset ${tone}`}
      data-testid="counter-status-chip"
      data-status={status}
    >
      {label}
    </span>
  )
}

/**
 * Offer status chip, shared by both sides.
 */
function OfferStatusChip({ status }: { status: string }) {
  const tone =
    status === 'pending'
      ? 'bg-amber-50 text-amber-900 ring-amber-200'
      : status === 'accepted'
        ? 'bg-leaf-50 text-leaf-900 ring-leaf-200'
        : status === 'declined'
          ? 'bg-red-50 text-red-800 ring-red-200'
          : status === 'countered'
            ? 'bg-amber-50 text-amber-900 ring-amber-200'
            : 'bg-stone-100 text-stone-700 ring-stone-200'
  // Every status in the API is named explicitly. The old fall-through said "Pending" for
  // anything unrecognised, which quietly mislabelled a countered or superseded offer.
  const label =
    status === 'accepted'
      ? 'Accepted'
      : status === 'declined'
        ? 'Declined'
        : status === 'withdrawn'
          ? 'Withdrawn'
          : status === 'superseded'
            ? 'Superseded'
            : status === 'countered'
              ? 'Countered'
              : 'Pending'
  return (
    <span
      className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ring-1 ring-inset ${tone}`}
      data-testid="offer-status-chip"
      data-status={status}
    >
      {label}
    </span>
  )
}

/**
 * Farmer's own offer on one request: the pending proposal they can withdraw, or the
 * outcome of their last attempt, plus **Send offer**. A pending offer blocks a second one,
 * so the form is not offered again until it is withdrawn or declined.
 */
function FarmerOfferBlock({
  request,
  onOffer,
  onChanged,
}: {
  request: PurchaseRequest
  onOffer: () => void
  onChanged: () => void
}) {
  const offers = useQuery(() => api.requestOffers(request.id), [request.id])
  const [error, setError] = useState<string | null>(null)
  const mine = offers.data?.items?.[0] ?? null
  const pending = mine?.status === 'pending'

  async function withdraw(offer: Offer) {
    setError(null)
    try {
      await api.withdrawOffer(offer.id)
      offers.reload()
      onChanged()
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : 'Could not withdraw the offer.')
    }
  }

  return (
    <div className="mt-2 border-t border-stone-100 pt-2" data-testid="my-offer">
      {mine ? (
        <div className="rounded-lg bg-stone-50 p-2" data-testid="my-offer-row" data-status={mine.status}>
          <div className="flex items-start justify-between gap-2">
            <div className="min-w-0">
              <p className="text-xs font-semibold text-stone-900" data-testid="my-offer-terms">
                Your offer: {formatKg(mine.quantity_kg)} at {formatINR(mine.price_per_kg)}/kg
              </p>
              <p className="text-[11px] text-stone-600">Pickup {titleCase(mine.district)}</p>
            </div>
            <OfferStatusChip status={mine.status} />
          </div>
          {pending && (
            <Button
              variant="ghost"
              className="mt-2 min-h-10 w-full px-3 text-xs"
              data-testid="withdraw-offer"
              onClick={() => void withdraw(mine)}
            >
              Withdraw offer
            </Button>
          )}
        </div>
      ) : (
        <p className="text-[11px] text-stone-500">You have not sent an offer on this request.</p>
      )}

      {!pending && (
        <Button
          variant="secondary"
          className="mt-2 min-h-11 w-full text-xs"
          data-testid="send-offer"
          onClick={onOffer}
        >
          {mine ? 'Send a new offer' : 'Send offer'}
        </Button>
      )}
      {error && (
        <p role="alert" className="mt-2 rounded bg-red-50 p-2 text-[11px] text-red-900">
          {error}
        </p>
      )}
    </div>
  )
}

/**
 * Buyer's price-only counter on one offer.
 *
 * A counter keeps the offer's quantity (shown read-only) and only changes the INR/kg, which
 * must stay inside the request's current maximum. One counter may be open per offer: while it
 * is open the offer shows **Waiting for Farmer response** and cannot be accepted, and the
 * buyer can **Withdraw** it. Every earlier counter (agreed, declined or withdrawn) stays in
 * the list beneath, so the whole exchange reads as history.
 */
function OfferCounterBlock({
  offer,
  maxPricePerKg,
  onWithdraw,
  onDone,
  onError,
}: {
  offer: Offer
  maxPricePerKg: string
  onWithdraw: (counter: CounterOffer) => void
  onDone: () => Promise<void>
  onError: (message: string) => void
}) {
  const counters = useQuery(() => api.offerCounters(offer.id), [offer.id, offer.status])
  const items: CounterOffer[] = counters.data?.items ?? []
  const open = items.find((c) => c.status === 'open') ?? null
  const past = items.filter((c) => c.status !== 'open')
  const [composing, setComposing] = useState(false)
  const [price, setPrice] = useState('')
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)

  // Older offers are history: only a live proposal can be countered.
  const eligible = offer.status === 'pending' || offer.status === 'countered'
  if (!eligible && items.length === 0) return null

  const proposed = Number(price || 0)
  const overBudget = price !== '' && proposed > Number(maxPricePerKg)
  const sameAsOffer = price !== '' && proposed === Number(offer.price_per_kg)

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    if (busy) return
    setBusy(true)
    try {
      await api.counterOffer(offer.id, { price_per_kg: price, message: message.trim() || null })
      setPrice('')
      setMessage('')
      setComposing(false)
      await onDone()
    } catch (err) {
      onError(err instanceof ApiError ? err.userMessage : 'Could not send the counter-offer.')
      // A conflict means our copy is stale; reload so the reason and the list agree.
      if (err instanceof ApiError && err.code === 'conflict') await onDone()
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="mt-1 rounded-lg border border-stone-200 bg-white p-2" data-testid="counter-block">
      {open && (
        <div data-testid="counter-open">
          <div className="flex items-start justify-between gap-2">
            <div className="min-w-0">
              <p className="text-[11px] font-semibold text-stone-900" data-testid="counter-terms">
                You countered {formatINR(open.original_price_per_kg)}/kg with{' '}
                {formatINR(open.proposed_price_per_kg)}/kg for {formatKg(open.quantity_kg)}
              </p>
              {open.message && <p className="text-[11px] text-stone-500">{open.message}</p>}
            </div>
            <CounterStatusChip status={open.status} />
          </div>
          <Button
            variant="ghost"
            className="mt-1 min-h-9 w-full px-2 text-[11px]"
            data-testid="counter-withdraw"
            onClick={() => onWithdraw(open)}
          >
            Withdraw counter-offer
          </Button>
        </div>
      )}

      {!open && eligible && !composing && (
        <Button
          variant="secondary"
          className="min-h-9 w-full px-2 text-[11px]"
          data-testid="counter-start"
          onClick={() => setComposing(true)}
        >
          Counter offer
        </Button>
      )}

      {!open && eligible && composing && (
        <form onSubmit={submit} className="space-y-2" data-testid="counter-form">
          <p className="text-[11px] text-stone-600">
            Current rate from the farmer: <strong>{formatINR(offer.price_per_kg)}/kg</strong>
            {' · '}
            Quantity: <strong data-testid="counter-quantity">{formatKg(offer.quantity_kg)}</strong>
            {' '}(fixed — a counter changes the price only)
          </p>
          <label className="block text-[11px] font-semibold text-stone-800">
            Your price (₹ / kg)
            <Input
              required
              type="number"
              inputMode="decimal"
              min="0.01"
              step="0.01"
              value={price}
              onChange={(e) => setPrice(e.target.value)}
              placeholder="17.50"
              className="mt-1"
              data-testid="counter-price"
            />
            <span className="mt-0.5 block font-normal text-stone-500">
              At most {formatINR(maxPricePerKg)}/kg — the request's maximum
            </span>
          </label>
          {overBudget && (
            <p role="alert" className="rounded bg-red-50 p-2 text-[11px] text-red-900" data-testid="counter-budget-error">
              Your price is above the request's maximum of {formatINR(maxPricePerKg)}/kg.
            </p>
          )}
          {sameAsOffer && (
            <p role="alert" className="rounded bg-red-50 p-2 text-[11px] text-red-900" data-testid="counter-same-error">
              Enter a different price from the farmer's {formatINR(offer.price_per_kg)}/kg.
            </p>
          )}
          <Input
            value={message}
            onChange={(e) => setMessage(e.target.value)}
            maxLength={500}
            placeholder="Optional message to the farmer"
            data-testid="counter-message"
          />
          <div className="flex gap-2">
            <Button
              variant="secondary"
              type="button"
              className="min-h-9 flex-1 px-2 text-[11px]"
              onClick={() => setComposing(false)}
            >
              Cancel
            </Button>
            <Button
              type="submit"
              className="min-h-9 flex-1 px-2 text-[11px]"
              disabled={busy || overBudget || sameAsOffer}
              data-testid="counter-send"
            >
              {busy ? 'Sending…' : 'Send counter'}
            </Button>
          </div>
        </form>
      )}

      {past.length > 0 && (
        <ul className="mt-1 space-y-1" data-testid="counter-history">
          {past.map((c) => (
            <li
              key={c.id}
              className="flex items-start justify-between gap-2 border-t border-stone-100 pt-1"
              data-testid="counter-history-row"
              data-status={c.status}
            >
              <p className="text-[11px] text-stone-600" data-testid="counter-history-terms">
                Countered {formatINR(c.original_price_per_kg)}/kg →{' '}
                {formatINR(c.proposed_price_per_kg)}/kg
              </p>
              <CounterStatusChip status={c.status} />
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

/**
 * Buyer's offers on their own request.
 *
 * **Accept** turns a pending offer into a confirmed order (stock is reserved) and **Decline**
 * rejects it. Accepting asks for confirmation first, showing the quantity, the agreed rate
 * per kg and the crop subtotal, and states that the delivery charge is still to be agreed.
 * On success (first acceptance or a retry) the app opens the confirmed order.
 */
function BuyerOffersBlock({ request, onChanged }: { request: PurchaseRequest; onChanged: () => void }) {
  const offers = useQuery(() => api.requestOffers(request.id), [request.id])
  // A conflict (409) is shown above the request's offers and survives the refresh that
  // follows it, so a re-render or a manual refresh does not lose the server's reason.
  const [error, setError] = useState<string | null>(null)
  const items = offers.data?.items ?? []

  async function decline(offer: Offer) {
    setError(null)
    try {
      await api.declineOffer(offer.id)
      offers.reload()
      onChanged()
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : 'Could not decline the offer.')
    }
  }

  async function accepted() {
    offers.reload()
    onChanged()
  }

  // -- counter-offers (Phase 23) --
  // A counter is price-only, so it never changes the quantity. Each offer keeps its own
  // counter list (and open counter), so a failure/reload never loses the other offers' state.

  async function withdrawCounter(counter: CounterOffer) {
    setError(null)
    try {
      await api.withdrawCounter(counter.id)
      await reloadAll()
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : 'Could not withdraw the counter-offer.')
      await reloadAll()
    }
  }

  async function reloadAll() {
    offers.reload()
    onChanged()
  }

  /**
   * After a counter is sent or withdrawn, both the offer rows and the counters change. The
   * counters query inside each row is keyed on the offer's status, so reloading the offers is
   * what flips a row from `pending` to `countered` and triggers that refetch.
   */
  async function reloadCounters() {
    offers.reload()
    onChanged()
  }

  return (
    <div className="mt-2 border-t border-stone-100 pt-2" data-testid="request-offers">
      <p className="text-[11px] font-semibold uppercase tracking-wide text-stone-500">
        Offers {offers.data ? `(${offers.data.total})` : ''}
      </p>
      {error && (
        <div
          role="alert"
          className="mt-1 flex items-start gap-2 rounded bg-red-50 p-2 text-[11px] text-red-900"
          data-testid="accept-error"
        >
          <p className="flex-1">{error}</p>
          <button
            type="button"
            className="grid min-h-6 min-w-6 shrink-0 place-items-center rounded font-semibold text-red-700 hover:text-red-900"
            aria-label="Dismiss error"
            data-testid="accept-error-dismiss"
            onClick={() => setError(null)}
          >
            ✕
          </button>
        </div>
      )}
      {offers.error && <ErrorBanner message={offers.error.userMessage} onRetry={offers.reload} />}
      {!offers.loading && offers.data && items.length === 0 && (
        <p className="mt-1 text-[11px] text-stone-500" data-testid="offers-empty">
          No offers yet.
        </p>
      )}
      <ul className="mt-1 space-y-1">
        {items.map((offer) => (
          <li key={offer.id}>
            <div className="rounded-lg bg-stone-50 p-2" data-testid="offer-row" data-status={offer.status} data-offer-id={offer.id}>
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <p className="text-xs font-semibold text-stone-900" data-testid="offer-terms">
                    {offer.farmer_name ?? 'A farmer'} · {formatKg(offer.quantity_kg)} at{' '}
                    {formatINR(offer.price_per_kg)}/kg
                  </p>
                  <p className="text-[11px] text-stone-600">
                    Pickup {titleCase(offer.district)}
                    {offer.pickup_date ? ` · ready ${formatDate(offer.pickup_date)}` : ''}
                  </p>
                  {offer.message && <p className="text-[11px] text-stone-500">{offer.message}</p>}
                </div>
                <OfferStatusChip status={offer.status} />
              </div>
              <OfferCounterBlock
                offer={offer}
                maxPricePerKg={request.max_price_per_kg}
                onWithdraw={(counter) => void withdrawCounter(counter)}
                onDone={reloadCounters}
                onError={setError}
              />
              {offer.status === 'pending' && (
                <div className="mt-1 flex gap-1">
                  <AcceptOfferButton offer={offer} onAccepted={() => void accepted()} onError={setError} />
                  <Button
                    variant="ghost"
                    className="min-h-9 flex-1 px-2 text-[11px]"
                    data-testid="decline-offer"
                    onClick={() => void decline(offer)}
                  >
                    Decline
                  </Button>
                </div>
              )}
            </div>
          </li>
        ))}
      </ul>
    </div>
  )
}

/**
 * Accept, with a confirmation step.
 *
 * The confirmation shows what the buyer is agreeing to: quantity, rate per kg and the crop
 * subtotal (quantity × rate). The **delivery charge is explicitly shown as pending**, because
 * it is agreed separately after the order exists.
 *
 * While the request is in flight the button is disabled, so a double tap cannot send two
 * acceptances. The server is idempotent anyway — a retry returns the same order — and both
 * `201` and `200` carry the order id, so both open the confirmed order.
 *
 * A `409` comes from the server when the request or listing changed underneath the buyer
 * (closed, out of stock, over the remaining quantity or the budget). Its reason is handed to
 * the request block, which shows it and refreshes the request and its offers.
 */
function AcceptOfferButton({
  offer,
  onAccepted,
  onError,
}: {
  offer: Offer
  onAccepted: () => void
  onError: (message: string) => void
}) {
  const [confirming, setConfirming] = useState(false)
  const [busy, setBusy] = useState(false)
  const navigate = useNavigate()

  const qty = Number(offer.quantity_kg)
  const rate = Number(offer.price_per_kg)
  const subtotal = qty * rate

  async function accept() {
    if (busy) return
    setBusy(true)
    try {
      const result = await api.acceptOffer(offer.id)
      setConfirming(false)
      onAccepted()
      // Both a first acceptance (201) and a retry (200) return the same order.
      navigate(`/orders/${result.order.id}`)
    } catch (err) {
      if (err instanceof ApiError) {
        // 409 carries the server's reason (stock, budget, remaining, closed).
        onError(err.detail)
      } else {
        onError('Could not accept the offer.')
      }
      setConfirming(false)
      // The request or the offers changed underneath us; refresh both.
      onAccepted()
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <Button
        className="min-h-9 flex-1 px-2 text-[11px]"
        data-testid="accept-offer"
        disabled={busy}
        onClick={() => {
          setConfirming(true)
        }}
      >
        Accept
      </Button>

      <Sheet open={confirming} onClose={() => setConfirming(false)} title="Accept this offer?">
        <div className="space-y-3" data-testid="accept-confirm">
          <p className="text-sm text-stone-700">
            {offer.farmer_name ?? 'The farmer'} will supply{' '}
            <strong>{formatKg(offer.quantity_kg)}</strong> of {offer.crop ?? 'this crop'}, ready from{' '}
            {titleCase(offer.district)}.
          </p>

          <dl className="space-y-1 rounded-lg bg-stone-50 p-3 text-sm">
            <div className="flex justify-between">
              <dt className="text-stone-600">Quantity</dt>
              <dd className="font-semibold text-stone-900" data-testid="accept-qty">
                {formatKg(offer.quantity_kg)}
              </dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-stone-600">Agreed rate</dt>
              <dd className="font-semibold text-stone-900" data-testid="accept-rate">
                {formatINR(offer.price_per_kg)}/kg
              </dd>
            </div>
            <div className="flex justify-between border-t border-stone-200 pt-1">
              <dt className="font-semibold text-stone-800">Crop subtotal</dt>
              <dd className="font-bold text-leaf-800" data-testid="accept-subtotal">
                {formatINR(subtotal.toFixed(2))}
              </dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-stone-600">Delivery charge</dt>
              <dd className="font-medium text-amber-800" data-testid="accept-delivery">
                To be agreed
              </dd>
            </div>
          </dl>

          <p className="text-xs text-stone-600">
            Accepting confirms the order and reserves the stock. The delivery charge is agreed
            separately.
          </p>

          <div className="flex gap-2">
            <Button
              variant="secondary"
              className="min-h-12 flex-1"
              onClick={() => setConfirming(false)}
              disabled={busy}
            >
              Cancel
            </Button>
            <Button
              className="min-h-12 flex-1"
              data-testid="accept-confirm-yes"
              disabled={busy}
              onClick={() => void accept()}
            >
              {busy ? 'Accepting…' : 'Accept offer'}
            </Button>
          </div>
        </div>
      </Sheet>
    </>
  )
}

/** Compose an offer from one of the farmer's own listings for the requested crop. */
function OfferForm({
  request,
  onClose,
  onSaved,
}: {
  request: PurchaseRequest | null
  onClose: () => void
  onSaved: (message: string) => void
}) {
  const listings = useQuery(() => (request ? api.myListings({ limit: 100 }) : Promise.resolve(null)), [request?.id])

  // Only active listings of the requested crop with stock left can be offered from.
  const usable = (listings.data?.items ?? []).filter(
    (l: Listing) => l.status === 'active' && l.crop === request?.crop && Number(l.available_kg) > 0,
  )

  const [listingId, setListingId] = useState('')
  // Everything the farmer still needs (requested minus already confirmed), falling back to the
  // original quantity only when the server did not send one. Zero is a valid value.
  const requestRemainingKg = request
    ? Number(request.remaining_kg != null && request.remaining_kg !== '' ? request.remaining_kg : request.quantity_kg)
    : 0
  const [quantity, setQuantity] = useState(request ? String(requestRemainingKg) : '')
  const [unit, setUnit] = useState<'kg' | 'quintal'>('kg')
  const [price, setPrice] = useState(request?.max_price_per_kg ?? '')
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const chosen = usable.find((l: Listing) => String(l.id) === listingId) ?? usable[0] ?? null
  const effectiveId = listingId || (chosen ? String(chosen.id) : '')
  const enteredKg = Number(quantity || 0) * (unit === 'quintal' ? 100 : 1)

  // The offer may not exceed what the buyer still needs, nor the chosen listing's current stock.
  const maxQty = Math.max(
    0,
    Math.min(requestRemainingKg, Number(chosen?.available_kg ?? 0)),
  )

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    if (!request || busy) return
    if (!effectiveId) {
      setError('You have no active listing of this crop to offer from.')
      return
    }
    if (maxQty <= 0) {
      setError(
        "This request is already fully filled, or the chosen listing has no stock left to offer."
      )
      return
    }
    if (enteredKg > maxQty) {
      setError(`You can offer at most ${formatKg(maxQty)} on this request.`)
      return
    }
    setBusy(true)
    setError(null)
    try {
      await api.sendOffer(request.id, {
        listing_id: Number(effectiveId),
        quantity,
        unit,
        price_per_kg: price,
        message: message.trim() || null,
      })
      onSaved('Offer sent.')
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : 'Could not send the offer.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Sheet open={request !== null} onClose={onClose} title={request ? `Send offer · ${request.crop}` : 'Send offer'}>
      <form onSubmit={submit} className="space-y-3" data-testid="offer-form">
        {error && <ErrorBanner message={error} onDismiss={() => setError(null)} />}

        {request && (
          <div className="rounded-lg bg-stone-50 p-2 text-xs text-stone-700" data-testid="offer-limits">
            Buyer still needs <strong>{formatKg(requestRemainingKg)}</strong> at no more than{' '}
            <strong>{formatINR(request.max_price_per_kg)}/kg</strong>.
            {chosen && <> Your listing has <strong>{formatKg(chosen.available_kg)}</strong> available.</>}
          </div>
        )}

        {listings.loading && <Loading label="Loading your listings…" />}
        {!listings.loading && usable.length === 0 && (
          <p className="rounded-lg bg-amber-50 p-3 text-sm text-amber-900" data-testid="offer-no-listings">
            You have no active listing of this crop with stock left. Publish one to offer.
          </p>
        )}

        {usable.length > 0 && (
          <Field label="Offer from listing">
            <Select
              value={effectiveId}
              onChange={(e) => setListingId(e.target.value)}
              data-testid="offer-listing"
            >
              {usable.map((l: Listing) => (
                <option key={l.id} value={l.id}>
                  #{l.id} · grade {l.grade} · {titleCase(l.district)} · {formatKg(l.available_kg)} available
                </option>
              ))}
            </Select>
          </Field>
        )}

        {chosen && (
          <p className="-mt-2 text-xs text-stone-600" data-testid="offer-pickup">
            Pickup district: <strong>{titleCase(chosen.district)}</strong>
          </p>
        )}

        <div className="grid grid-cols-[1fr_7rem] gap-2">
          <Field label="Quantity" hint={`At most ${formatKg(maxQty)}`}>
            <Input
              required
              type="number"
              inputMode="decimal"
              min="0.001"
              step="0.001"
              value={quantity}
              onChange={(e) => setQuantity(e.target.value)}
              data-testid="offer-quantity"
            />
          </Field>
          <Field label="Unit">
            <Select value={unit} onChange={(e) => setUnit(e.target.value as 'kg' | 'quintal')} data-testid="offer-unit">
              <option value="kg">kg</option>
              <option value="quintal">quintal</option>
            </Select>
          </Field>
        </div>
        {enteredKg > 0 && (
          <p className="-mt-2 text-xs text-stone-500">
            Offering {formatKg(enteredKg)}
            {unit === 'quintal' ? ` — ${quantity} quintal × 100` : ''}
          </p>
        )}

        <Field label="Your price (₹ / kg)">
          <Input
            required
            type="number"
            inputMode="decimal"
            min="0.01"
            step="0.01"
            value={price}
            onChange={(e) => setPrice(e.target.value)}
            placeholder={request ? request.max_price_per_kg : '18.00'}
            data-testid="offer-price"
          />
        </Field>

        <Field label="Message (optional)">
          <Input
            maxLength={500}
            value={message}
            onChange={(e) => setMessage(e.target.value)}
            placeholder="Grade A, ready for pickup"
            data-testid="offer-message"
          />
        </Field>

        <Button
          type="submit"
          className="min-h-12 w-full"
          disabled={busy || usable.length === 0 || maxQty <= 0}
          data-testid="offer-save"
        >
          {busy ? 'Sending…' : 'Send offer'}
        </Button>
      </form>
    </Sheet>
  )
}
