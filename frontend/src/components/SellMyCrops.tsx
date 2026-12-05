import { useRef, useState } from 'react'
import { api, ApiError, uploadToSignedUrl } from '../api/client'
import type {
  Listing,
  ListingCounter,
  ListingOffer,
  ListingPhoto,
} from '../api/types'
import {
  Button,
  Card,
  EmptyState,
  ErrorBanner,
  Field,
  Input,
  Loading,
  Sheet,
} from './ui'
import { formatDate, formatINR, formatKg, formatPricePerKg, titleCase } from '../lib/format'
import { useQuery } from '../lib/useQuery'

/**
 * **Sell My Crops** — the buyer-offer, farmer-counter and listing-photo UI.
 *
 * These screens talk to the listing-offer and listing-photo endpoints added to the
 * backend. The flow mirrors the request-negotiation screens already in the app:
 *
 *   buyer offers  →  farmer counters / declines / accepts (one confirmed order)  →  order
 *
 * Every network error leaves the typed values in place (`busy` guards double taps); an
 * accepted offer returns the linked order id so both accounts can open the same order.
 */

function statusTone(status: string): string {
  switch (status) {
    case 'accepted':
      return 'bg-leaf-100 text-leaf-800 ring-leaf-300'
    case 'pending':
    case 'quoted':
      return 'bg-amber-100 text-amber-900 ring-amber-300'
    case 'countered':
    case 'open':
      return 'bg-blue-100 text-blue-900 ring-blue-300'
    case 'declined':
    case 'withdrawn':
    case 'superseded':
      return 'bg-stone-100 text-stone-700 ring-stone-200'
    default:
      return 'bg-stone-100 text-stone-700 ring-stone-200'
  }
}

function Badge({ label, status }: { label: string; status?: string }) {
  const tone = status ? statusTone(status) : 'bg-stone-100 text-stone-700 ring-stone-200'
  return (
    <span className={`inline-flex items-center rounded-full px-2.5 py-1 text-xs font-semibold ring-1 ring-inset ${tone}`}>
      {label}
    </span>
  )
}

function Row({ label, value, bold }: { label: string; value: string; bold?: boolean }) {
  return (
    <div className="flex justify-between gap-3 py-0.5">
      <span className="text-stone-600">{label}</span>
      <span className={`text-right ${bold ? 'font-bold text-stone-900' : 'font-medium text-stone-800'}`}>
        {value}
      </span>
    </div>
  )
}

// ----------------------------------------------------------------- listing photos

const PHOTO_BUCKET_UNAVAILABLE =
  'Photo storage is not available on this server. Your listing is still saved — add photos later.'

/**
 * Manage a single listing's photos.
 *
 * The photo bytes go straight to private storage via a signed URL; the API only records
 * the finished upload. **A failed upload never clears the listing form** — the surrounding
 * sheet keeps its state, and this panel only surfaces the error with a Retry.
 */
export function ListingPhotos({ listingId }: { listingId: number }) {
  const photos = useQuery(() => api.listingPhotos(listingId), [listingId])
  const fileRef = useRef<HTMLInputElement>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function onPick(file: File) {
    setError(null)
    // Cheap client checks before spending a signed URL.
    if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type)) {
      setError('Use a JPEG, PNG or WebP image.')
      return
    }
    setBusy(true)
    try {
      const ticket = await api.listingPhotoUploadUrl(listingId, file.type)
      await uploadToSignedUrl(ticket.upload_url, file)
      await api.attachListingPhoto(listingId, { storage_path: ticket.storage_path })
      photos.reload()
    } catch (err) {
      if (err instanceof ApiError && err.status === 503) {
        setError(PHOTO_BUCKET_UNAVAILABLE)
      } else if (err instanceof ApiError && err.status === 409) {
        setError(err.detail || 'This listing already has the maximum number of photos.')
      } else {
        setError(err instanceof ApiError ? err.message : 'Could not upload the photo.')
      }
    } finally {
      setBusy(false)
      if (fileRef.current) fileRef.current.value = ''
    }
  }

  async function remove(photoId: number) {
    setError(null)
    setBusy(true)
    try {
      await api.deleteListingPhoto(listingId, photoId)
      photos.reload()
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : 'Could not remove the photo.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="mt-3 rounded-lg border border-stone-200 p-3" data-testid="listing-photos">
      <div className="mb-2 flex items-center justify-between gap-2">
        <p className="text-sm font-semibold text-stone-800">Photos</p>
        <span className="text-xs text-stone-500">{photos.data?.length ?? 0}/6</span>
      </div>
      {error && <ErrorBanner message={error} onRetry={() => photos.reload()} />}
      {photos.loading && !photos.data && <Loading label="Loading photos…" />}

      {photos.data && photos.data.length > 0 && (
        <ul className="mb-2 grid grid-cols-3 gap-2">
          {photos.data.map((p: ListingPhoto) => (
            <li key={p.id} className="relative overflow-hidden rounded-md border border-stone-200">
              {p.url ? (
                <img
                  src={p.url}
                  alt="Crop listing"
                  className="h-20 w-full object-cover"
                  data-testid="listing-photo"
                />
              ) : (
                <div className="grid h-20 place-items-center bg-stone-100 text-[11px] text-stone-500">
                  Photo
                </div>
              )}
              <button
                type="button"
                onClick={() => void remove(p.id)}
                disabled={busy}
                aria-label="Remove photo"
                className="absolute right-1 top-1 grid h-6 w-6 place-items-center rounded-full bg-white/90 text-xs font-bold text-red-700 shadow"
              >
                ×
              </button>
            </li>
          ))}
        </ul>
      )}

      <input
        ref={fileRef}
        type="file"
        accept="image/jpeg,image/png,image/webp"
        className="hidden"
        onChange={(e) => {
          const f = e.target.files?.[0]
          if (f) void onPick(f)
        }}
      />
      <Button
        type="button"
        variant="secondary"
        className="w-full"
        disabled={busy || (photos.data?.length ?? 0) >= 6}
        onClick={() => fileRef.current?.click()}
        data-testid="add-photo"
      >
        {busy ? 'Uploading…' : 'Add photo'}
      </Button>
    </div>
  )
}

// ----------------------------------------------------------------- farmer offers

/**
 * **Received offers** on the farmer's own listings — the selling side of Sell My Crops.
 *
 * Each pending offer can be Accept (creates exactly one confirmed order and reserves
 * stock), Counter (a price-only counter), or Decline. A counter parks the offer until the
 * buyer answers; accept is blocked until that is resolved.
 */
export function FarmerOffersPanel({ onOpenOrder }: { onOpenOrder: (orderId: number) => void }) {
  const offers = useQuery(() => api.receivedListingOffers(), [])
  const [countering, setCountering] = useState<ListingOffer | null>(null)
  const [detail, setDetail] = useState<ListingOffer | null>(null)
  const [busy, setBusy] = useState<number | null>(null)
  const [error, setError] = useState<string | null>(null)

  async function act(offerId: number, action: 'accept' | 'decline') {
    setBusy(offerId)
    setError(null)
    try {
      if (action === 'accept') {
        const res = await api.acceptListingOffer(offerId)
        setAcceptedOrders((m) => ({ ...m, [offerId]: res.order_id }))
        offers.reload()
        onOpenOrder(res.order_id)
      } else {
        await api.declineListingOffer(offerId)
        offers.reload()
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : 'Could not update the offer.')
    } finally {
      setBusy(null)
    }
  }

  const items = offers.data?.items ?? []
  // The order id created by an acceptance, remembered so the row can reopen it even after
  // the list reloads (the read model does not carry the order id on a historical offer).
  const [acceptedOrders, setAcceptedOrders] = useState<Record<number, number>>({})

  return (
    <div data-testid="farmer-offers">
      {error && <ErrorBanner message={error} onRetry={() => offers.reload()} />}
      {offers.loading && !offers.data && <Loading label="Loading offers…" />}
      {offers.data && items.length === 0 && (
        <div data-testid="offers-empty">
          <EmptyState
            title="No offers yet"
            description="When a buyer offers for one of your listings, it appears here to accept, counter or decline."
          />
        </div>
      )}

      <ul className="space-y-3">
        {items.map((o: ListingOffer) => {
          const live = o.status === 'pending' || o.status === 'countered'
          return (
            <li key={o.id}>
              <Card data-testid="offer-row" data-offer-id={o.id} data-status={o.status}>
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <p className="text-sm font-bold capitalize text-stone-900">
                      {o.crop ?? 'Crop'} · {formatKg(o.quantity_kg)}
                    </p>
                    <p className="text-xs text-stone-600">
                      #{o.id} · {o.buyer_name ?? 'Buyer'} · {titleCase(o.district ?? '')}
                    </p>
                  </div>
                  <Badge label={o.status} status={o.status} />
                </div>
                <div className="mt-2 space-y-1 text-sm">
                  <Row label="Their offer" value={`${formatPricePerKg(o.price_per_kg)} / kg`} />
                  <Row label="Total" value={formatINR(String(Number(o.quantity_kg) * Number(o.price_per_kg)))} bold />
                  {o.listing_price_per_kg && (
                    <Row label="Your listed price" value={`${formatPricePerKg(o.listing_price_per_kg)} / kg`} />
                  )}
                </div>
                {o.message && <p className="mt-2 rounded bg-stone-50 p-2 text-xs text-stone-700">{o.message}</p>}

                {o.status === 'accepted' && acceptedOrders[o.id] && (
                  <Button
                    className="mt-3 w-full"
                    variant="secondary"
                    onClick={() => onOpenOrder(acceptedOrders[o.id])}
                    data-testid="open-accepted-order"
                  >
                    View linked order
                  </Button>
                )}

                {live && (
                  <div className="mt-3 grid grid-cols-2 gap-2">
                    <Button
                      type="button"
                      className="col-span-2"
                      disabled={busy === o.id || o.status !== 'pending'}
                      onClick={() => void act(o.id, 'accept')}
                      data-testid="accept-offer"
                    >
                      {busy === o.id ? 'Working…' : o.status === 'countered' ? 'Waiting for buyer' : 'Accept offer'}
                    </Button>
                    <Button
                      type="button"
                      variant="secondary"
                      disabled={busy === o.id || o.status !== 'pending'}
                      onClick={() => setCountering(o)}
                      data-testid="counter-offer"
                    >
                      Counter
                    </Button>
                    <Button
                      type="button"
                      variant="danger"
                      disabled={busy === o.id || o.status !== 'pending'}
                      onClick={() => void act(o.id, 'decline')}
                      data-testid="decline-offer"
                    >
                      Decline
                    </Button>
                  </div>
                )}
                {o.status === 'countered' && (
                  <button
                    className="mt-2 w-full text-xs font-semibold text-leaf-700 underline"
                    onClick={() => setDetail(o)}
                  >
                    View your counter
                  </button>
                )}
              </Card>
            </li>
          )
        })}
      </ul>

      <CounterSheet
        offer={countering}
        onClose={() => setCountering(null)}
        onDone={() => {
          setCountering(null)
          offers.reload()
        }}
      />
      <CounterDetailSheet offer={detail} onClose={() => setDetail(null)} />
    </div>
  )
}

function CounterSheet({
  offer,
  onClose,
  onDone,
}: {
  offer: ListingOffer | null
  onClose: () => void
  onDone: () => void
}) {
  const [price, setPrice] = useState('')
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const key = offer?.id ?? 'none'
  const [lastKey, setLastKey] = useState(key)
  if (key !== lastKey) {
    setLastKey(key)
    setPrice(offer ? String(offer.price_per_kg) : '')
    setMessage('')
    setError(null)
    setBusy(false)
  }
  if (!offer) return null

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    setError(null)
    const value = Number(price)
    if (!(value > 0)) {
      setError('Enter a price greater than zero.')
      return
    }
    setBusy(true)
    try {
      await api.counterListingOffer(offer!.id, {
        price_per_kg: price,
        message: message || null,
      })
      onDone()
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : 'Could not send the counter.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Sheet open onClose={onClose} title="Counter this offer">
      <div className="mb-3 rounded-lg bg-stone-50 p-3 text-sm">
        <Row label="Buyer offers" value={`${formatPricePerKg(offer.price_per_kg)} / kg`} />
        <Row label="Quantity" value={formatKg(offer.quantity_kg)} />
        {offer.listing_price_per_kg && (
          <Row label="Your listed price" value={`${formatPricePerKg(offer.listing_price_per_kg)} / kg`} />
        )}
      </div>
      {error && <ErrorBanner message={error} />}
      <form onSubmit={submit} className="space-y-3">
        <Field label="Your price per kg (₹)">
          <Input
            type="number"
            min="0"
            step="0.01"
            inputMode="decimal"
            required
            value={price}
            onChange={(e) => setPrice(e.target.value)}
            data-testid="counter-price"
          />
        </Field>
        <Field label="Message (optional)">
          <Input value={message} onChange={(e) => setMessage(e.target.value)} placeholder="Best price I can do" />
        </Field>
        <p className="text-xs text-stone-600">
          The buyer can agree to your price (a new pending offer) or decline, which puts their original offer back.
        </p>
        <div className="flex gap-2">
          <Button type="button" variant="secondary" className="flex-1" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" className="min-h-12 flex-1" disabled={busy} data-testid="send-counter">
            {busy ? 'Sending…' : 'Send counter'}
          </Button>
        </div>
      </form>
    </Sheet>
  )
}

function CounterDetailSheet({ offer, onClose }: { offer: ListingOffer | null; onClose: () => void }) {
  const counters = useQuery(
    () => (offer ? api.listingOfferCounters(offer.id) : Promise.resolve({ items: [], total: 0 })),
    [offer?.id],
  )
  if (!offer) return null
  const items: ListingCounter[] = counters.data?.items ?? []
  return (
    <Sheet open onClose={onClose} title="Counter history">
      {counters.loading && <Loading label="Loading…" />}
      {items.length === 0 && <p className="text-sm text-stone-600">No counters yet.</p>}
      <ul className="space-y-2">
        {items.map((c: ListingCounter) => (
          <li key={c.id} className="rounded-lg border border-stone-200 p-3 text-sm">
            <div className="flex items-center justify-between gap-2">
              <span className="font-semibold">
                {formatPricePerKg(c.original_price_per_kg)} → {formatPricePerKg(c.proposed_price_per_kg)}
              </span>
              <Badge label={c.status} status={c.status} />
            </div>
            <p className="mt-1 text-xs text-stone-500">
              {formatKg(c.quantity_kg)} · {formatDate(c.created_at)}
            </p>
            {c.message && <p className="mt-1 text-xs text-stone-700">{c.message}</p>}
          </li>
        ))}
      </ul>
      <Button className="mt-3 w-full" onClick={onClose}>
        Close
      </Button>
    </Sheet>
  )
}

// ----------------------------------------------------------------- buyer offer

/**
 * **Buyer offer sheet** — submit an offer on a listing, then see its current status and
 * any farmer counter with Agree / Decline. Agreeing to a counter returns a new pending
 * offer; the buyer then waits for the farmer to accept (which creates the order).
 */
export function BuyerOfferSheet({
  listing,
  onClose,
  onAccepted,
}: {
  listing: Listing | null
  onClose: () => void
  /** Called when the farmer has accepted and an order now exists (open it). */
  onAccepted?: (orderId: number) => void
}) {
  const mine = useQuery(
    () => (listing ? api.listingOffersForListing(listing.id) : Promise.resolve({ items: [], total: 0 })),
    [listing?.id],
  )
  const [quantity, setQuantity] = useState('')
  const [unit, setUnit] = useState<'kg' | 'quintal'>('kg')
  const [price, setPrice] = useState('')
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const key = listing?.id ?? 'none'
  const [lastKey, setLastKey] = useState(key)
  if (key !== lastKey) {
    setLastKey(key)
    setQuantity('')
    setUnit('kg')
    setPrice(listing ? listing.price_per_kg : '')
    setMessage('')
    setError(null)
    setBusy(false)
  }

  if (!listing) return null

  const openOffer: ListingOffer | undefined = mine.data?.items.find(
    (o) => o.status === 'pending' || o.status === 'countered',
  )
  const latest = mine.data?.items[0]

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    setError(null)
    const qtyKg = Number(quantity) * (unit === 'quintal' ? 100 : 1)
    if (!(qtyKg > 0)) {
      setError('Enter a quantity greater than zero.')
      return
    }
    if (!(Number(price) > 0)) {
      setError('Enter a price greater than zero.')
      return
    }
    setBusy(true)
    try {
      await api.sendListingOffer(listing!.id, {
        quantity,
        unit,
        price_per_kg: price,
        message: message || null,
      })
      mine.reload()
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : 'Could not send the offer.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Sheet open onClose={onClose} title={`Offer for ${titleCase(listing.crop)}`}>
      <div className="mb-3 rounded-lg bg-stone-50 p-3 text-sm">
        <Row label="Grade" value={listing.grade} />
        <Row label="Listed price" value={`${formatPricePerKg(listing.price_per_kg)} / kg`} />
        <Row label="Available" value={`${formatKg(listing.available_kg)} / ${formatKg(listing.quantity_kg)}`} />
        <Row label="Pickup by" value={formatDate(listing.pickup_date)} />
      </div>

      {error && <ErrorBanner message={error} />}
      {mine.error && <ErrorBanner message={mine.error.message} onRetry={mine.reload} />}

      {/* Current status: an open offer, a farmer counter to answer, or nothing yet. */}
      {openOffer && (
        <OfferStatusCard
          offer={openOffer}
          onChanged={() => mine.reload()}
          onOpenOrder={onAccepted}
          setError={setError}
        />
      )}

      {!openOffer && latest && (
        <div className="mb-3 rounded-lg border border-stone-200 p-3 text-sm">
          <div className="flex items-center justify-between gap-2">
            <span className="font-semibold">Your latest offer</span>
            <Badge label={latest.status} status={latest.status} />
          </div>
          <p className="mt-1 text-xs text-stone-600">
            {formatKg(latest.quantity_kg)} at {formatPricePerKg(latest.price_per_kg)} / kg
          </p>
        </div>
      )}

      {!openOffer && (
        <form onSubmit={submit} className="space-y-3" data-testid="buyer-offer-form">
          <div className="grid grid-cols-[1fr_8rem] gap-2">
            <Field label="Quantity">
              <Input
                type="number"
                min="0"
                step="0.001"
                inputMode="decimal"
                required
                value={quantity}
                onChange={(e) => setQuantity(e.target.value)}
                placeholder={unit === 'quintal' ? 'e.g. 2' : 'e.g. 200'}
                data-testid="offer-quantity"
              />
            </Field>
            <Field label="Unit">
              <select
                className="min-h-11 w-full rounded-lg border border-stone-300 bg-white px-3 text-sm"
                value={unit}
                onChange={(e) => setUnit(e.target.value as 'kg' | 'quintal')}
              >
                <option value="kg">kg</option>
                <option value="quintal">quintal</option>
              </select>
            </Field>
          </div>
          <Field label="Your price per kg (₹)">
            <Input
              type="number"
              min="0"
              step="0.01"
              inputMode="decimal"
              required
              value={price}
              onChange={(e) => setPrice(e.target.value)}
              data-testid="offer-price"
            />
          </Field>
          <Field label="Message (optional)">
            <Input value={message} onChange={(e) => setMessage(e.target.value)} placeholder="Can collect this week" />
          </Field>
          <div className="flex gap-2">
            <Button type="button" variant="secondary" className="flex-1" onClick={onClose}>
              Close
            </Button>
            <Button type="submit" className="min-h-12 flex-1" disabled={busy} data-testid="send-offer">
              {busy ? 'Sending…' : 'Send offer'}
            </Button>
          </div>
        </form>
      )}
    </Sheet>
  )
}

function OfferStatusCard({
  offer,
  onChanged,
  onOpenOrder,
  setError,
}: {
  offer: ListingOffer
  onChanged: () => void
  onOpenOrder?: (orderId: number) => void
  setError: (s: string | null) => void
}) {
  const counters = useQuery(() => api.listingOfferCounters(offer.id), [offer.id])
  const [busy, setBusy] = useState(false)
  const openCounter = (counters.data?.items ?? []).find((c) => c.status === 'open')

  async function respond(action: 'agree' | 'decline') {
    if (!openCounter) return
    setBusy(true)
    setError(null)
    try {
      await api[action === 'agree' ? 'agreeListingCounter' : 'declineListingCounter'](openCounter.id)
      counters.reload()
      onChanged()
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : 'Could not respond to the counter.')
    } finally {
      setBusy(false)
    }
  }

  async function withdraw() {
    setBusy(true)
    setError(null)
    try {
      await api.withdrawListingOffer(offer.id)
      onChanged()
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : 'Could not withdraw the offer.')
    } finally {
      setBusy(false)
    }
  }

  if (offer.status === 'accepted') {
    return (
      <div className="mb-3 rounded-lg border border-leaf-200 bg-leaf-50 p-3 text-sm text-leaf-900" data-testid="offer-accepted">
        <p className="font-semibold">Offer accepted — an order was created.</p>
        {onOpenOrder && (
          <Button className="mt-2 w-full" onClick={() => onOpenOrder(offer.id)}>
            View order
          </Button>
        )}
      </div>
    )
  }

  return (
    <div className="mb-3 rounded-lg border border-stone-200 p-3 text-sm" data-testid="offer-status" data-status={offer.status}>
      <div className="flex items-center justify-between gap-2">
        <span className="font-semibold">
          {offer.status === 'countered' ? 'Farmer countered your offer' : 'Your offer is pending'}
        </span>
        <Badge label={offer.status} status={offer.status} />
      </div>
      <p className="mt-1 text-xs text-stone-600">
        {formatKg(offer.quantity_kg)} at {formatPricePerKg(offer.price_per_kg)} / kg
      </p>

      {counters.loading && <Loading label="Loading counter…" />}

      {openCounter && (
        <div className="mt-2 rounded-lg border border-blue-200 bg-blue-50 p-3">
          <p className="text-xs font-semibold uppercase tracking-wide text-blue-800">Farmer's counter</p>
          <p className="mt-1 text-sm text-blue-900">
            {formatPricePerKg(openCounter.proposed_price_per_kg)} / kg{' '}
            <span className="text-xs">(was {formatPricePerKg(openCounter.original_price_per_kg)})</span>
          </p>
          {openCounter.message && <p className="mt-1 text-xs text-blue-800">{openCounter.message}</p>}
          <div className="mt-2 flex gap-2">
            <Button className="flex-1" disabled={busy} onClick={() => void respond('agree')} data-testid="agree-counter">
              Agree
            </Button>
            <Button
              variant="secondary"
              className="flex-1"
              disabled={busy}
              onClick={() => void respond('decline')}
              data-testid="decline-counter"
            >
              Decline
            </Button>
          </div>
        </div>
      )}

      {offer.status === 'pending' && !openCounter && (
        <Button variant="secondary" className="mt-2 w-full" disabled={busy} onClick={() => void withdraw()}>
          Withdraw offer
        </Button>
      )}
    </div>
  )
}
