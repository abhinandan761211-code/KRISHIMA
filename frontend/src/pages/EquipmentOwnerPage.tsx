import { useState } from 'react'
import { api, ApiError } from '../api/client'
import type { Equipment, EquipmentRental, EquipmentType } from '../api/types'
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
  formatDailyRate,
  formatDate,
  formatEquipmentType,
  formatINR,
  formatWorkDates,
  titleCase,
} from '../lib/format'
import { useQuery } from '../lib/useQuery'

type Tab = 'machines' | 'requests'

export function EquipmentOwnerPage() {
  const [tab, setTab] = useState<Tab>('machines')
  const [editing, setEditing] = useState<Equipment | 'new' | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const machines = useQuery(() => api.myEquipment(), [])

  return (
    <div>
      <SectionTitle
        action={
          tab === 'machines' ? <Button onClick={() => setEditing('new')}>+ Add machine</Button> : undefined
        }
      >
        Equipment
      </SectionTitle>

      <div className="mb-4 grid grid-cols-2 gap-1 rounded-lg bg-stone-200 p-1">
        {(['machines', 'requests'] as Tab[]).map((t) => (
          <button
            key={t}
            onClick={() => setTab(t)}
            aria-pressed={tab === t}
            className={`min-h-10 rounded-md text-sm font-semibold ${
              tab === t ? 'bg-white text-leaf-800 shadow-sm' : 'text-stone-600'
            }`}
          >
            {t === 'machines' ? 'My machines' : 'Rental requests'}
          </button>
        ))}
      </div>

      {tab === 'machines' ? (
        <div>
          {notice && (
            <div role="status" className="mb-3 rounded-lg border border-leaf-200 bg-leaf-50 p-3 text-sm text-leaf-800">
              {notice}
            </div>
          )}
          <QueryBody query={machines} loadingLabel="Loading your machines…">
            {(data) =>
              data.items.length === 0 ? (
                <EmptyState
                  title="No machines listed"
                  description="Publish a tractor, harvester, or other machine so farmers can rent it."
                  action={<Button onClick={() => setEditing('new')}>Add machine</Button>}
                />
              ) : (
                <ul className="space-y-3">
                  {data.items.map((m) => (
                    <li key={m.id}>
                      <Card>
                        <div className="flex items-start justify-between gap-2">
                          <div>
                            <h3 className="text-base font-bold text-stone-900">{m.name}</h3>
                            <p className="text-xs text-stone-500">
                              {formatEquipmentType(m.equipment_type)} · {titleCase(m.district)}
                            </p>
                          </div>
                          <span
                            className={`rounded-full px-2.5 py-0.5 text-xs font-semibold ${
                              m.status === 'active'
                                ? 'bg-leaf-100 text-leaf-800'
                                : 'bg-amber-100 text-amber-800'
                            }`}
                          >
                            {titleCase(m.status)}
                          </span>
                        </div>
                        <div className="mt-2 flex items-center justify-between text-sm">
                          <span className="text-stone-500">Daily rate</span>
                          <span className="font-bold text-leaf-800">{formatDailyRate(m.daily_rate)}</span>
                        </div>
                        <BookedDates equipmentId={m.id} />
                        <div className="mt-3 flex gap-2">
                          <Button variant="secondary" className="flex-1" onClick={() => setEditing(m)}>
                            Edit
                          </Button>
                          <Button
                            variant={m.status === 'active' ? 'danger' : 'primary'}
                            className="flex-1"
                            onClick={async () => {
                              try {
                                await api.updateEquipment(m.id, {
                                  status: m.status === 'active' ? 'paused' : 'active',
                                })
                                setNotice(
                                  m.status === 'active'
                                    ? `"${m.name}" paused — no new bookings accepted. Existing rentals stay.`
                                    : `"${m.name}" is active again.`,
                                )
                                machines.reload()
                              } catch (err) {
                                setNotice(err instanceof ApiError ? err.userMessage : 'Could not update.')
                              }
                            }}
                          >
                            {m.status === 'active' ? 'Pause' : 'Reactivate'}
                          </Button>
                        </div>
                      </Card>
                    </li>
                  ))}
                </ul>
              )
            }
          </QueryBody>

          <MachineForm
            machine={editing}
            onClose={() => setEditing(null)}
            onSaved={(msg) => {
              setEditing(null)
              setNotice(msg)
              machines.reload()
            }}
          />
        </div>
      ) : (
        <OwnerRequests />
      )}
    </div>
  )
}

/** Booked date ranges for a machine — dates only, never renter details. */
function BookedDates({ equipmentId }: { equipmentId: number }) {
  const cal = useQuery(() => api.equipmentCalendar(equipmentId), [equipmentId])
  if (cal.loading) return <p className="mt-2 text-xs text-stone-400">Loading calendar…</p>
  if (cal.error) return null
  const booked = cal.data?.booked ?? []
  return (
    <div className="mt-2 rounded-lg bg-stone-50 p-2">
      <p className="text-[11px] uppercase tracking-wide text-stone-400">Booked dates</p>
      {booked.length === 0 ? (
        <p className="text-xs text-stone-500">No confirmed bookings in the next 60 days.</p>
      ) : (
        <ul className="mt-0.5 space-y-0.5">
          {booked.slice(0, 4).map((b, i) => (
            <li key={i} className="text-xs font-medium text-stone-700">
              {formatDate(b.start_date)} → {formatDate(b.end_date)}
            </li>
          ))}
          {booked.length > 4 && <li className="text-xs text-stone-400">and {booked.length - 4} more…</li>}
        </ul>
      )}
    </div>
  )
}

function MachineForm({
  machine,
  onClose,
  onSaved,
}: {
  machine: Equipment | 'new' | null
  onClose: () => void
  onSaved: (message: string) => void
}) {
  const isNew = machine === 'new'
  const existing = machine && machine !== 'new' ? machine : null

  const [name, setName] = useState('')
  const [type, setType] = useState<EquipmentType>('tractor')
  const [district, setDistrict] = useState('nashik')
  const [rate, setRate] = useState('')
  const [description, setDescription] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [key, setKey] = useState<string | null>(null)

  const districts = useQuery(() => api.districts(), [])
  const types = useQuery(() => api.equipmentTypes(), [])

  const formKey = machine === 'new' ? 'new' : existing ? String(existing.id) : null
  if (formKey !== key) {
    setKey(formKey)
    if (existing) {
      setName(existing.name)
      setType(existing.equipment_type)
      setDistrict(existing.district)
      setRate(existing.daily_rate)
      setDescription(existing.description ?? '')
    } else {
      setName('')
      setRate('')
      setDescription('')
    }
    setError(null)
  }

  if (!machine) return null

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    setError(null)
    setBusy(true)
    try {
      if (isNew) {
        await api.createEquipment({
          name,
          equipment_type: type,
          district,
          daily_rate: rate,
          description: description || null,
        })
        onSaved(`"${name}" published at ${formatDailyRate(rate)}.`)
      } else {
        await api.updateEquipment(existing!.id, {
          name,
          equipment_type: type,
          district,
          daily_rate: rate,
          description: description || null,
        })
        onSaved('Machine updated. Existing rental quotes are unchanged.')
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : 'Could not save the machine.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Sheet open onClose={onClose} title={isNew ? 'Add machine' : 'Edit machine'}>
      {error && <ErrorBanner message={error} />}
      <form onSubmit={submit} className="space-y-4">
        <Field label="Machine name">
          <Input required value={name} onChange={(e) => setName(e.target.value)} placeholder="Mahindra 575 DI" />
        </Field>
        <div className="grid grid-cols-2 gap-2">
          <Field label="Equipment type">
            <Select value={type} onChange={(e) => setType(e.target.value as EquipmentType)}>
              {(types.data?.types ?? [type]).map((t) => (
                <option key={t} value={t}>{formatEquipmentType(t)}</option>
              ))}
            </Select>
          </Field>
          <Field label="District">
            <Select value={district} onChange={(e) => setDistrict(e.target.value)}>
              {(districts.data ?? [district]).map((d) => (
                <option key={d} value={d}>{titleCase(d)}</option>
              ))}
            </Select>
          </Field>
        </div>
        <Field label="Daily rate (₹)">
          <Input
            type="number"
            min="0"
            step="0.01"
            inputMode="decimal"
            required
            value={rate}
            onChange={(e) => setRate(e.target.value)}
            placeholder="1200.00"
          />
        </Field>
        <Field label="Description (optional)">
          <Input value={description} onChange={(e) => setDescription(e.target.value)} placeholder="75 HP, with rotavator" />
        </Field>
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

function OwnerRequests() {
  const [status, setStatus] = useState('')
  const rentals = useQuery(() => api.ownerRentals({ status: status || undefined }), [status])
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
      await (action === 'confirm' ? api.confirmRental(id) : api.cancelRental(id))
      setNotice(action === 'confirm' ? 'Rental confirmed and the dates are reserved.' : 'Rental cancelled.')
      rentals.reload()
    } catch (err) {
      if (err instanceof ApiError && err.code === 'conflict') {
        setError(err.detail)
        rentals.reload()
      } else {
        setError(err instanceof ApiError ? err.userMessage : 'Action failed.')
      }
    } finally {
      setBusy(null)
    }
  }

  return (
    <div>
      <div className="-mx-1 mb-4 flex gap-1 overflow-x-auto px-1 pb-1">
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

      <QueryBody query={rentals} loadingLabel="Loading rental requests…">
        {(data) =>
          data.items.length === 0 ? (
            <EmptyState
              title="No rental requests"
              description={
                status === 'requested'
                  ? 'Nothing is waiting for your confirmation right now.'
                  : 'When farmers request your machines, their bookings appear here.'
              }
            />
          ) : (
            <ul className="space-y-3">
              {data.items.map((r: EquipmentRental) => (
                <li key={r.id}>
                  <Card>
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <p className="text-sm font-bold text-stone-900">{r.equipment_name}</p>
                        <p className="text-xs text-stone-500">
                          #{r.id} · renter #{r.renter_id}
                        </p>
                      </div>
                      <StatusBadge status={r.status} kind="booking" />
                    </div>
                    <div className="mt-2 space-y-1 text-sm">
                      <div className="flex justify-between">
                        <span className="text-stone-500">Dates</span>
                        <span className="font-medium">{formatWorkDates(r.start_date, r.end_date)}</span>
                      </div>
                      <div className="flex justify-between">
                        <span className="text-stone-500">Quoted total</span>
                        <span className="font-bold">{formatINR(r.total_amount)}</span>
                      </div>
                    </div>
                    {r.status === 'requested' && (
                      <div className="mt-3 flex gap-2">
                        <Button className="flex-1" disabled={busy === r.id} onClick={() => act(r.id, 'confirm')}>
                          {busy === r.id ? 'Confirming…' : 'Confirm'}
                        </Button>
                        <Button variant="danger" disabled={busy === r.id} onClick={() => act(r.id, 'cancel')}>
                          Decline
                        </Button>
                      </div>
                    )}
                    {r.status === 'confirmed' && (
                      <Button
                        variant="secondary"
                        className="mt-3 w-full"
                        disabled={busy === r.id}
                        onClick={() => act(r.id, 'cancel')}
                      >
                        {busy === r.id ? 'Cancelling…' : 'Cancel rental'}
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
