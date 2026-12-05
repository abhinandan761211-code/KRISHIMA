import { useState } from 'react'
import { api, ApiError } from '../api/client'
import type { StorageType, Warehouse, WarehouseBooking, WarehouseDetailType } from '../api/types'
import {
  Button,
  Card,
  EmptyState,
  ErrorBanner,
  Field,
  Input,
  Loading,
  QueryBody,
  SectionTitle,
  Select,
  Sheet,
  StatusBadge,
} from '../components/ui'
import {
  addDaysISO,
  formatDate,
  formatINR,
  formatKg,
  formatNights,
  formatRatePerKgDay,
  todayISO,
  titleCase,
} from '../lib/format'
import { useQuery } from '../lib/useQuery'

type Tab = 'search' | 'bookings'

export function StoragePage() {
  const [tab, setTab] = useState<Tab>('search')
  return (
    <div>
      <SectionTitle>Storage</SectionTitle>
      <div className="mb-4 grid grid-cols-2 gap-1 rounded-lg bg-stone-200 p-1">
        {(['search', 'bookings'] as Tab[]).map((t) => (
          <button
            key={t}
            onClick={() => setTab(t)}
            aria-pressed={tab === t}
            className={`min-h-10 rounded-md text-sm font-semibold ${
              tab === t ? 'bg-white text-leaf-800 shadow-sm' : 'text-stone-600'
            }`}
          >
            {t === 'search' ? 'Find warehouse' : 'My bookings'}
          </button>
        ))}
      </div>
      {tab === 'search' ? <WarehouseSearch /> : <MyBookings />}
    </div>
  )
}

function WarehouseSearch() {
  const [district, setDistrict] = useState('')
  const [type, setType] = useState<'' | StorageType>('')
  const [applied, setApplied] = useState({ district: '', type: '' as '' | StorageType })
  const [selected, setSelected] = useState<Warehouse | null>(null)

  const districts = useQuery(() => api.districts(), [])
  const warehouses = useQuery(
    () =>
      api.searchWarehouses({
        district: applied.district || undefined,
        storage_type: applied.type || undefined,
      }),
    [applied.district, applied.type],
  )

  return (
    <div>
      <form
        onSubmit={(e) => {
          e.preventDefault()
          setApplied({ district, type })
        }}
        className="mb-4 grid grid-cols-1 gap-2 sm:grid-cols-[1fr_1fr_auto]"
      >
        <Select aria-label="District" value={district} onChange={(e) => setDistrict(e.target.value)}>
          <option value="">All districts</option>
          {(districts.data ?? []).map((d) => (
            <option key={d} value={d}>{titleCase(d)}</option>
          ))}
        </Select>
        <Select
          aria-label="Storage type"
          value={type}
          onChange={(e) => setType(e.target.value as '' | StorageType)}
        >
          <option value="">Any storage</option>
          <option value="dry">Dry</option>
          <option value="cold">Cold</option>
        </Select>
        <Button type="submit">Search</Button>
      </form>

      <QueryBody query={warehouses} loadingLabel="Finding warehouses…">
        {(data) =>
          data.items.length === 0 ? (
            <EmptyState
              title="No warehouses match"
              description="Try another district or storage type, or clear the filters."
            />
          ) : (
      <ul className="space-y-3">
        {data.items.map((w) => (
          <li key={w.id}>
            <Card>
              <div className="flex items-start justify-between gap-2">
                <div>
                  <h3 className="text-base font-bold text-stone-900">{w.name}</h3>
                  <p className="text-xs text-stone-500">
                    {titleCase(w.district)} · {w.storage_type === 'cold' ? '❄ Cold' : '☀ Dry'} storage
                  </p>
                </div>
                <div className="text-right">
                  <p className="text-sm font-bold text-leaf-800">{formatINR(w.rate_per_kg_per_day)}</p>
                  <p className="text-[11px] text-stone-500">per kg / day</p>
                </div>
              </div>
              <div className="mt-2 flex items-center justify-between text-sm">
                <span className="text-stone-500">Capacity</span>
                <span className="font-semibold text-stone-800">{formatKg(w.capacity_kg)}</span>
              </div>
              <Button className="mt-3 w-full" onClick={() => setSelected(w)}>
                Check availability & book
              </Button>
            </Card>
          </li>
        ))}
      </ul>
          )
        }
      </QueryBody>

      <BookingSheet warehouse={selected} onClose={() => setSelected(null)} />
    </div>
  )
}

function BookingSheet({ warehouse, onClose }: { warehouse: Warehouse | null; onClose: () => void }) {
  const today = todayISO()
  const [start, setStart] = useState(addDaysISO(today, 1))
  const [end, setEnd] = useState(addDaysISO(today, 8))
  const [qty, setQty] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState<WarehouseBooking | null>(null)

  if (!warehouse) return null

  const nights = Math.max(0, Math.round((Date.parse(end) - Date.parse(start)) / 86_400_000))
  const quantity = Number(qty || 0)
  const total = nights * quantity * Number(warehouse.rate_per_kg_per_day)

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    setError(null)
    if (nights <= 0) {
      setError('The end date must be after the start date (the start date is inclusive).')
      return
    }
    setBusy(true)
    try {
      const booking = await api.requestBooking({
        warehouse_id: warehouse!.id,
        quantity_kg: qty,
        start_date: start,
        end_date: end,
      })
      setDone(booking)
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : 'Could not request storage.')
    } finally {
      setBusy(false)
    }
  }

  if (done) {
    return (
      <Sheet open onClose={onClose} title="Storage requested">
        <div className="space-y-3">
          <p className="text-sm text-stone-600">
            Booking <span className="font-semibold">#{done.id}</span> with {done.warehouse_name} was sent
            to the operator. It is reserved once they confirm.
          </p>
          <dl className="rounded-lg bg-stone-50 p-3 text-sm">
            <div className="flex justify-between"><dt className="text-stone-500">Dates</dt>
              <dd className="font-medium">{formatDate(done.start_date)} → {formatDate(done.end_date)}</dd></div>
            <div className="flex justify-between"><dt className="text-stone-500">Nights</dt>
              <dd className="font-medium">{formatNights(done.days)}</dd></div>
            <div className="flex justify-between"><dt className="text-stone-500">Quantity</dt>
              <dd className="font-medium">{formatKg(done.quantity_kg)}</dd></div>
            <div className="flex justify-between"><dt className="text-stone-500">Total</dt>
              <dd className="font-bold">{formatINR(done.total_amount)}</dd></div>
          </dl>
          <Button className="w-full" onClick={onClose}>Done</Button>
        </div>
      </Sheet>
    )
  }

  return (
    <Sheet open onClose={onClose} title={warehouse.name}>
      <AvailabilityTable warehouseId={warehouse.id} start={start} end={end} />
      {error && <ErrorBanner message={error} />}
      <form onSubmit={submit} className="mt-4 space-y-4">
        <div className="grid grid-cols-2 gap-2">
          <Field label="Start (inclusive)">
            <Input type="date" required min={today} value={start} onChange={(e) => setStart(e.target.value)} />
          </Field>
          <Field label="End (exclusive)">
            <Input type="date" required min={addDaysISO(start, 1)} value={end} onChange={(e) => setEnd(e.target.value)} />
          </Field>
        </div>
        <Field label="Quantity (kg)" hint={`Warehouse capacity ${formatKg(warehouse.capacity_kg)}`}>
          <Input
            type="number"
            min="0"
            step="0.001"
            inputMode="decimal"
            required
            value={qty}
            onChange={(e) => setQty(e.target.value)}
            placeholder="300"
          />
        </Field>
        <div className="rounded-lg border border-leaf-200 bg-leaf-50 p-3 text-sm">
          <div className="flex justify-between">
            <span className="text-leaf-800">Rate</span>
            <span className="font-semibold text-leaf-900">{formatRatePerKgDay(warehouse.rate_per_kg_per_day)}</span>
          </div>
          <div className="flex justify-between">
            <span className="text-leaf-800">Nights</span>
            <span className="font-semibold text-leaf-900">{formatNights(nights)}</span>
          </div>
          <div className="flex justify-between border-t border-leaf-200 pt-1">
            <span className="text-leaf-800">Estimated total</span>
            <span className="font-bold text-leaf-900">{formatINR(total)}</span>
          </div>
        </div>
        <div className="flex gap-2">
          <Button type="button" variant="secondary" className="flex-1" onClick={onClose}>Cancel</Button>
          <Button type="submit" className="flex-1" disabled={busy || quantity <= 0 || nights <= 0}>
            {busy ? 'Requesting…' : 'Request storage'}
          </Button>
        </div>
      </form>
    </Sheet>
  )
}

/** Concurrent-occupancy summary for the chosen dates. */
function AvailabilityTable({ warehouseId, start, end }: { warehouseId: number; start: string; end: string }) {
  const q = useQuery(
    () => api.warehouseDetail(warehouseId, { start_date: start, end_date: end }),
    [warehouseId, start, end],
  )
  if (q.loading) return <Loading label="Checking availability…" />
  if (q.error) return <ErrorBanner message={q.error.userMessage} onRetry={q.reload} />
  const detail: WarehouseDetailType = q.data!
  const avail = detail.availability
  if (!avail) return null

  return (
    <div className="rounded-lg border border-stone-200 p-3">
      <div className="flex items-center justify-between text-sm">
        <span className="font-semibold text-stone-800">Availability</span>
        <span className="text-xs text-stone-500">
          lowest free {formatKg(avail.peak_free_kg)} of {formatKg(avail.capacity_kg)}
        </span>
      </div>
      <ul className="mt-2 divide-y divide-stone-100 text-xs">
        {avail.days.slice(0, 8).map((d) => (
          <li key={d.day} className="flex items-center justify-between py-1">
            <span className="text-stone-600">{formatDate(d.day)}</span>
            <span className="flex items-center gap-2">
              <span className="text-stone-500">{formatKg(d.occupied_kg)} used</span>
              <span className="font-semibold text-leaf-800">{formatKg(d.free_kg)} free</span>
            </span>
          </li>
        ))}
        {avail.days.length > 8 && (
          <li className="py-1 text-stone-400">and {avail.days.length - 8} more days…</li>
        )}
      </ul>
    </div>
  )
}

export function MyBookings() {
  const [status, setStatus] = useState('')
  const bookings = useQuery(() => api.myBookings({ status: status || undefined }), [status])
  const [busy, setBusy] = useState<number | null>(null)
  const [error, setError] = useState<string | null>(null)

  const filters = [
    { value: '', label: 'All' },
    { value: 'requested', label: 'Requested' },
    { value: 'confirmed', label: 'Confirmed' },
    { value: 'cancelled', label: 'Cancelled' },
  ]

  async function cancel(id: number) {
    setBusy(id)
    setError(null)
    try {
      await api.cancelBooking(id)
      bookings.reload()
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : 'Could not cancel the booking.')
    } finally {
      setBusy(null)
    }
  }

  return (
    <div>
      <div className="mb-4 flex gap-1 overflow-x-auto pb-1">
        {filters.map((f) => (
          <button
            key={f.value}
            onClick={() => setStatus(f.value)}
            aria-pressed={status === f.value}
            className={`min-h-9 shrink-0 rounded-full px-3 text-sm font-medium ${
              status === f.value ? 'bg-leaf-600 text-white' : 'bg-white text-stone-600 ring-1 ring-stone-200'
            }`}
          >
            {f.label}
          </button>
        ))}
      </div>

      {error && <ErrorBanner message={error} onDismiss={() => setError(null)} />}
      <QueryBody query={bookings} loadingLabel="Loading your bookings…">
        {(data) =>
          data.items.length === 0 ? (
            <EmptyState
              title="No storage bookings"
              description="Find a warehouse and request space for your produce."
            />
          ) : (
      <ul className="space-y-3">
        {data.items.map((b) => (
          <li key={b.id}>
            <Card>
              <div className="flex items-start justify-between gap-2">
                <div>
                  <p className="text-sm font-bold text-stone-900">{b.warehouse_name}</p>
                  <p className="text-xs text-stone-500">
                    #{b.id} · {formatKg(b.quantity_kg)} · {formatNights(b.days)}
                  </p>
                </div>
                <StatusBadge status={b.status} kind="booking" />
              </div>
              <dl className="mt-2 space-y-1 text-sm">
                <div className="flex justify-between">
                  <dt className="text-stone-500">Dates</dt>
                  <dd className="font-medium">{formatDate(b.start_date)} → {formatDate(b.end_date)}</dd>
                </div>
                <div className="flex justify-between">
                  <dt className="text-stone-500">Rate</dt>
                  <dd className="font-medium">{formatRatePerKgDay(b.rate_per_kg_per_day)}</dd>
                </div>
                <div className="flex justify-between">
                  <dt className="text-stone-500">Total</dt>
                  <dd className="font-bold">{formatINR(b.total_amount)}</dd>
                </div>
              </dl>
              {b.status !== 'cancelled' && (
                <Button
                  variant="secondary"
                  className="mt-3 w-full"
                  disabled={busy === b.id}
                  onClick={() => cancel(b.id)}
                >
                  {busy === b.id ? 'Cancelling…' : 'Cancel booking'}
                </Button>
              )}
            </Card>
          </li>
        ))}
      </ul>
          )
        }
      </QueryBody>
    </div>
  )
}
