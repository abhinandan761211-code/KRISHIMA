import { useState } from 'react'
import { api, ApiError } from '../api/client'
import type { StorageType, Warehouse, WarehouseBooking } from '../api/types'
import {
  Button,
  Card,
  EmptyState,
  ErrorBanner,
  Field,
  Input,
  QueryBody,
  SectionTitle,
  Select,
  Sheet,
  StatusBadge,
} from '../components/ui'
import {
  formatDate,
  formatINR,
  formatKg,
  formatNights,
  formatRatePerKgDay,
  titleCase,
} from '../lib/format'
import { useQuery } from '../lib/useQuery'
import { HiringSection } from './HiringSection'

type Tab = 'warehouses' | 'requests' | 'hiring'

export function WarehousePage() {
  const [tab, setTab] = useState<Tab>('warehouses')
  const [editing, setEditing] = useState<Warehouse | 'new' | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const warehouses = useQuery(() => api.myWarehouses(), [])

  return (
    <div>
      <SectionTitle
        action={
          tab === 'warehouses' ? (
            <Button onClick={() => setEditing('new')}>+ New warehouse</Button>
          ) : undefined
        }
      >
        Warehouse
      </SectionTitle>

      <div className="mb-4 grid grid-cols-3 gap-1 rounded-lg bg-stone-200 p-1">
        {(['warehouses', 'requests', 'hiring'] as Tab[]).map((t) => (
          <button
            key={t}
            onClick={() => setTab(t)}
            aria-pressed={tab === t}
            className={`min-h-10 rounded-md text-sm font-semibold ${
              tab === t ? 'bg-white text-leaf-800 shadow-sm' : 'text-stone-600'
            }`}
          >
            {t === 'warehouses' ? 'Warehouses' : t === 'requests' ? 'Requests' : 'Hiring'}
          </button>
        ))}
      </div>

      {tab === 'warehouses' ? (
        <div>
          {notice && (
            <div role="status" className="mb-3 rounded-lg border border-leaf-200 bg-leaf-50 p-3 text-sm text-leaf-800">
              {notice}
            </div>
          )}
          <QueryBody query={warehouses} loadingLabel="Loading your warehouses…">
            {(data) =>
              data.items.length === 0 ? (
                <EmptyState
                  title="No storage listings yet"
                  description="Publish a warehouse so farmers, buyers and retailers can book space."
                  action={<Button onClick={() => setEditing('new')}>Publish a warehouse</Button>}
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
                        {titleCase(w.district)} · {w.storage_type === 'cold' ? '❄ Cold' : '☀ Dry'}
                      </p>
                    </div>
                    <span
                      className={`rounded-full px-2.5 py-0.5 text-xs font-semibold ${
                        w.is_active ? 'bg-leaf-100 text-leaf-800' : 'bg-stone-200 text-stone-600'
                      }`}
                    >
                      {w.is_active ? 'Active' : 'Inactive'}
                    </span>
                  </div>
                  <div className="mt-3 flex items-end justify-between">
                    <div>
                      <p className="text-[11px] uppercase tracking-wide text-stone-400">Capacity</p>
                      <p className="text-sm font-semibold text-stone-800">{formatKg(w.capacity_kg)}</p>
                    </div>
                    <p className="text-sm font-bold text-leaf-800">{formatRatePerKgDay(w.rate_per_kg_per_day)}</p>
                  </div>
                  <Button variant="secondary" className="mt-3 w-full" onClick={() => setEditing(w)}>
                    Edit listing
                  </Button>
                </Card>
              </li>
            ))}
          </ul>
              )
            }
          </QueryBody>

          <WarehouseForm
            warehouse={editing}
            onClose={() => setEditing(null)}
            onSaved={(msg) => {
              setEditing(null)
              setNotice(msg)
              warehouses.reload()
            }}
          />
        </div>
      ) : tab === 'requests' ? (
        <BookingRequests />
      ) : (
        <HiringSectionHarness />
      )}
    </div>
  )
}

function WarehouseForm({
  warehouse,
  onClose,
  onSaved,
}: {
  warehouse: Warehouse | 'new' | null
  onClose: () => void
  onSaved: (message: string) => void
}) {
  const isNew = warehouse === 'new'
  const existing = warehouse && warehouse !== 'new' ? warehouse : null

  const [name, setName] = useState('')
  const [district, setDistrict] = useState('nashik')
  const [storageType, setStorageType] = useState<StorageType>('cold')
  const [capacity, setCapacity] = useState('')
  const [rate, setRate] = useState('')
  const [isActive, setIsActive] = useState(true)
  const [description, setDescription] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [key, setKey] = useState<string | null>(null)

  const districts = useQuery(() => api.districts(), [])

  const formKey = warehouse === 'new' ? 'new' : existing ? String(existing.id) : null
  if (formKey !== key) {
    setKey(formKey)
    if (existing) {
      setName(existing.name)
      setDistrict(existing.district)
      setStorageType(existing.storage_type)
      setCapacity(existing.capacity_kg)
      setRate(existing.rate_per_kg_per_day)
      setIsActive(existing.is_active)
      setDescription(existing.description ?? '')
    } else {
      setName('')
      setCapacity('')
      setRate('')
      setDescription('')
      setIsActive(true)
    }
    setError(null)
  }

  if (!warehouse) return null

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    setError(null)
    setBusy(true)
    try {
      if (isNew) {
        await api.createWarehouse({
          name,
          district,
          storage_type: storageType,
          capacity_kg: capacity,
          rate_per_kg_per_day: rate,
          description: description || null,
        })
        onSaved(`Warehouse published: ${formatKg(capacity)} of ${storageType} storage.`)
      } else {
        await api.updateWarehouse(existing!.id, {
          name,
          district,
          storage_type: storageType,
          capacity_kg: capacity,
          rate_per_kg_per_day: rate,
          description: description || null,
          is_active: isActive,
        })
        onSaved('Warehouse updated.')
      }
    } catch (err) {
      if (err instanceof ApiError && err.code === 'conflict') {
        setError(
          err.detail.includes('peak concurrent')
            ? `${err.detail} Confirmed bookings still need that space.`
            : err.userMessage,
        )
      } else {
        setError(err instanceof ApiError ? err.userMessage : 'Could not save the warehouse.')
      }
    } finally {
      setBusy(false)
    }
  }

  return (
    <Sheet open onClose={onClose} title={isNew ? 'Publish warehouse' : 'Edit warehouse'}>
      {error && <ErrorBanner message={error} />}
      <form onSubmit={submit} className="space-y-4">
        <Field label="Warehouse name">
          <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="Nashik Cold Storage" required />
        </Field>
        <div className="grid grid-cols-2 gap-2">
          <Field label="District">
            <Select value={district} onChange={(e) => setDistrict(e.target.value)}>
              {(districts.data ?? [district]).map((d) => (
                <option key={d} value={d}>{titleCase(d)}</option>
              ))}
            </Select>
          </Field>
          <Field label="Storage type">
            <Select value={storageType} onChange={(e) => setStorageType(e.target.value as StorageType)}>
              <option value="cold">Cold</option>
              <option value="dry">Dry</option>
            </Select>
          </Field>
        </div>
        <div className="grid grid-cols-2 gap-2">
          <Field label="Capacity (kg)">
            <Input
              type="number"
              min="0"
              step="0.001"
              inputMode="decimal"
              required
              value={capacity}
              onChange={(e) => setCapacity(e.target.value)}
              placeholder="500"
            />
          </Field>
          <Field label="Rate (₹ / kg / day)">
            <Input
              type="number"
              min="0"
              step="0.01"
              inputMode="decimal"
              required
              value={rate}
              onChange={(e) => setRate(e.target.value)}
              placeholder="0.75"
            />
          </Field>
        </div>
        {existing && (
          <p className="-mt-2 rounded-lg bg-amber-50 p-2 text-xs text-amber-800">
            Capacity can't drop below the peak concurrent amount already confirmed. Reducing it below
            that is rejected.
          </p>
        )}
        <Field label="Description (optional)">
          <Input value={description} onChange={(e) => setDescription(e.target.value)} placeholder="Temperature-controlled onion storage" />
        </Field>
        {existing && (
          <label className="flex items-center gap-2 text-sm text-stone-700">
            <input
              type="checkbox"
              checked={isActive}
              onChange={(e) => setIsActive(e.target.checked)}
              className="h-4 w-4 rounded border-stone-300 text-leaf-600"
            />
            Active (visible to customers)
          </label>
        )}
        <div className="flex gap-2">
          <Button type="button" variant="secondary" className="flex-1" onClick={onClose}>Cancel</Button>
          <Button type="submit" className="flex-1" disabled={busy}>
            {busy ? 'Saving…' : isNew ? 'Publish' : 'Save changes'}
          </Button>
        </div>
      </form>
    </Sheet>
  )
}

function BookingRequests() {
  const [status, setStatus] = useState('')
  const bookings = useQuery(() => api.operatorBookings({ status: status || undefined }), [status])
  const [busy, setBusy] = useState<number | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const filters = [
    { value: '', label: 'All' },
    { value: 'requested', label: 'Needs action' },
    { value: 'confirmed', label: 'Confirmed' },
    { value: 'cancelled', label: 'Cancelled' },
  ]

  async function act(id: number, action: 'confirm' | 'cancel') {
    setBusy(id)
    setError(null)
    setNotice(null)
    try {
      await (action === 'confirm' ? api.confirmBooking(id) : api.cancelBooking(id))
      setNotice(action === 'confirm' ? 'Booking confirmed and capacity reserved.' : 'Booking cancelled.')
      bookings.reload()
    } catch (err) {
      if (err instanceof ApiError && err.code === 'conflict') {
        setError(err.detail)
        bookings.reload()
      } else {
        setError(err instanceof ApiError ? err.userMessage : 'Action failed.')
      }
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

      {notice && (
        <div role="status" className="mb-3 rounded-lg border border-leaf-200 bg-leaf-50 p-3 text-sm text-leaf-800">
          {notice}
        </div>
      )}
      {error && <ErrorBanner message={error} onDismiss={() => setError(null)} />}
      <QueryBody query={bookings} loadingLabel="Loading booking requests…">
        {(data) =>
          data.items.length === 0 ? (
            <EmptyState
              title="No booking requests"
              description={
                status === 'requested'
                  ? 'Nothing is waiting for your confirmation right now.'
                  : 'When customers request storage in your warehouses, it appears here.'
              }
            />
          ) : (
      <ul className="space-y-3">
        {data.items.map((b: WarehouseBooking) => (
          <li key={b.id}>
            <Card>
              <div className="flex items-start justify-between gap-2">
                <div>
                  <p className="text-sm font-bold text-stone-900">{b.warehouse_name}</p>
                  <p className="text-xs text-stone-500">
                    #{b.id} · requester #{b.requester_id} · {formatKg(b.quantity_kg)}
                  </p>
                </div>
                <StatusBadge status={b.status} kind="booking" />
              </div>
              <dl className="mt-2 space-y-1 text-sm">
                <div className="flex justify-between">
                  <dt className="text-stone-500">Dates</dt>
                  <dd className="font-medium">
                    {formatDate(b.start_date)} → {formatDate(b.end_date)} ({formatNights(b.days)})
                  </dd>
                </div>
                <div className="flex justify-between">
                  <dt className="text-stone-500">Total</dt>
                  <dd className="font-bold">{formatINR(b.total_amount)}</dd>
                </div>
              </dl>
              {b.status === 'requested' && (
                <div className="mt-3 flex gap-2">
                  <Button
                    className="flex-1"
                    disabled={busy === b.id}
                    onClick={() => act(b.id, 'confirm')}
                  >
                    {busy === b.id ? 'Confirming…' : 'Confirm'}
                  </Button>
                  <Button variant="danger" disabled={busy === b.id} onClick={() => act(b.id, 'cancel')}>
                    Decline
                  </Button>
                </div>
              )}
              {b.status === 'confirmed' && (
                <Button
                  variant="secondary"
                  className="mt-3 w-full"
                  disabled={busy === b.id}
                  onClick={() => act(b.id, 'cancel')}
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

function HiringSectionHarness() {
  const districts = useQuery(() => api.districts(), [])
  return <HiringSection districts={districts.data ?? []} />
}
