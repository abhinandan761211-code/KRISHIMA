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
  formatDailyRate,
  formatEquipmentType,
  formatINR,
  formatRentalDays,
  formatWorkDates,
  titleCase,
  todayISO,
} from '../lib/format'
import { useQuery } from '../lib/useQuery'

type Tab = 'search' | 'rentals'

export function EquipmentRentalsPage() {
  const [tab, setTab] = useState<Tab>('search')
  return (
    <div>
      <SectionTitle>Equipment rentals</SectionTitle>
      <div className="mb-4 grid grid-cols-2 gap-1 rounded-lg bg-stone-200 p-1">
        {(['search', 'rentals'] as Tab[]).map((t) => (
          <button
            key={t}
            onClick={() => setTab(t)}
            aria-pressed={tab === t}
            className={`min-h-10 rounded-md text-sm font-semibold ${
              tab === t ? 'bg-white text-leaf-800 shadow-sm' : 'text-stone-600'
            }`}
          >
            {t === 'search' ? 'Find equipment' : 'My rentals'}
          </button>
        ))}
      </div>
      {tab === 'search' ? <EquipmentSearch /> : <MyRentals />}
    </div>
  )
}

function EquipmentSearch() {
  const today = todayISO()
  const [district, setDistrict] = useState('')
  const [type, setType] = useState<'' | EquipmentType>('')
  const [start, setStart] = useState(addDaysISO(today, 1))
  const [end, setEnd] = useState(addDaysISO(today, 5))
  const [applied, setApplied] = useState<{
    district: string
    type: '' | EquipmentType
    start: string
    end: string
  } | null>(null)
  const [selected, setSelected] = useState<Equipment | null>(null)

  const districts = useQuery(() => api.districts(), [])
  const types = useQuery(() => api.equipmentTypes(), [])
  const equipment = useQuery(
    () =>
      applied
        ? api.searchEquipment({
            district: applied.district || undefined,
            equipment_type: applied.type || undefined,
            start_date: applied.start,
            end_date: applied.end,
          })
        : Promise.resolve(null),
    [applied],
  )

  const invalidRange = end <= start

  return (
    <div>
      <form
        onSubmit={(e) => {
          e.preventDefault()
          setApplied({ district, type, start, end })
        }}
        className="mb-4 space-y-2"
      >
        <div className="grid grid-cols-2 gap-2">
          <Select aria-label="District" value={district} onChange={(e) => setDistrict(e.target.value)}>
            <option value="">All districts</option>
            {(districts.data ?? []).map((d) => (
              <option key={d} value={d}>{titleCase(d)}</option>
            ))}
          </Select>
          <Select
            aria-label="Equipment type"
            value={type}
            onChange={(e) => setType(e.target.value as '' | EquipmentType)}
          >
            <option value="">Any type</option>
            {(types.data?.types ?? []).map((t) => (
              <option key={t} value={t}>{formatEquipmentType(t)}</option>
            ))}
          </Select>
        </div>
        <div className="grid grid-cols-2 gap-2">
          <Field label="From (inclusive)">
            <Input type="date" min={today} value={start} onChange={(e) => setStart(e.target.value)} />
          </Field>
          <Field label="To (exclusive)">
            <Input type="date" min={addDaysISO(start, 1)} value={end} onChange={(e) => setEnd(e.target.value)} />
          </Field>
        </div>
        <p className="-mt-1 text-xs text-stone-500">
          {invalidRange
            ? 'The end date must be after the start date.'
            : `${formatWorkDates(start, end)} — the end date is not a rental day.`}
        </p>
        <Button type="submit" className="w-full" disabled={invalidRange}>
          Search available equipment
        </Button>
      </form>

      {!applied && (
        <EmptyState
          title="Choose your rental dates"
          description="Pick a district and dates to see machines that are free for that period."
        />
      )}

      {applied && (
        <QueryBody query={equipment} loadingLabel="Checking availability…">
          {(data) =>
            data === null ? null : data.items.length === 0 ? (
              <EmptyState
                title="No equipment available"
                description="No machines of this type are free for those dates in that district. Try different dates or a wider search."
              />
            ) : (
              <ul className="space-y-3">
                {data.items.map((e) => (
                  <li key={e.id}>
                    <Card>
                      <div className="flex items-start justify-between gap-2">
                        <div>
                          <h3 className="text-base font-bold text-stone-900">{e.name}</h3>
                          <p className="text-xs text-stone-500">
                            {formatEquipmentType(e.equipment_type)} · {titleCase(e.district)}
                          </p>
                        </div>
                        <div className="text-right">
                          <p className="text-sm font-bold text-leaf-800">{formatDailyRate(e.daily_rate)}</p>
                          <p className="text-[11px] font-medium text-leaf-700">Available</p>
                        </div>
                      </div>
                      <Button className="mt-3 w-full" onClick={() => setSelected(e)}>
                        View & request
                      </Button>
                    </Card>
                  </li>
                ))}
              </ul>
            )
          }
        </QueryBody>
      )}

      <RentalSheet
        equipment={selected}
        defaultStart={start}
        defaultEnd={end}
        onClose={() => setSelected(null)}
        onRequested={() => equipment.reload()}
      />
    </div>
  )
}

function RentalSheet({
  equipment,
  defaultStart,
  defaultEnd,
  onClose,
  onRequested,
}: {
  equipment: Equipment | null
  defaultStart: string
  defaultEnd: string
  onClose: () => void
  onRequested: () => void
}) {
  const today = todayISO()
  const [start, setStart] = useState(defaultStart)
  const [end, setEnd] = useState(defaultEnd)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState<EquipmentRental | null>(null)
  const [key, setKey] = useState<number | null>(null)

  // Reset dates each time a different machine is opened.
  if (equipment && key !== equipment.id) {
    setKey(equipment.id)
    setStart(defaultStart)
    setEnd(defaultEnd)
    setError(null)
    setDone(null)
  }

  const detail = useQuery(
    () =>
      equipment
        ? api.equipmentDetail(equipment.id, { start_date: start, end_date: end })
        : Promise.resolve(null),
    [equipment?.id, start, end],
  )

  if (!equipment) return null

  const days = Math.max(0, Math.round((Date.parse(end) - Date.parse(start)) / 86_400_000))
  const total = days * Number(equipment.daily_rate)
  const availability = detail.data?.availability
  const blocked = availability ? !availability.available : false

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    setError(null)
    if (days <= 0) {
      setError('The end date must be after the start date.')
      return
    }
    setBusy(true)
    try {
      const rental = await api.requestRental({
        equipment_id: equipment!.id,
        start_date: start,
        end_date: end,
      })
      setDone(rental)
      onRequested()
    } catch (err) {
      if (err instanceof ApiError && err.code === 'conflict') {
        setError(err.detail)
      } else {
        setError(err instanceof ApiError ? err.userMessage : 'Could not request the rental.')
      }
    } finally {
      setBusy(false)
    }
  }

  if (done) {
    return (
      <Sheet open onClose={onClose} title="Rental requested">
        <div className="space-y-3">
          <p className="text-sm text-stone-600">
            Request <span className="font-semibold">#{done.id}</span> for {done.equipment_name} was sent to
            the owner. The dates are held once they confirm.
          </p>
          <dl className="rounded-lg bg-stone-50 p-3 text-sm">
            <Row label="Dates" value={formatWorkDates(done.start_date, done.end_date)} />
            <Row label="Rental days" value={formatRentalDays(done.days)} />
            <Row label="Daily rate" value={formatDailyRate(done.daily_rate)} />
            <Row label="Total" value={formatINR(done.total_amount)} bold />
          </dl>
          <Button className="w-full" onClick={onClose}>Done</Button>
        </div>
      </Sheet>
    )
  }

  return (
    <Sheet open onClose={onClose} title={equipment.name}>
      <div className="mb-3 rounded-lg bg-stone-50 p-3 text-sm">
        <Row label="Type" value={formatEquipmentType(equipment.equipment_type)} />
        <Row label="District" value={titleCase(equipment.district)} />
        <Row label="Daily rate" value={formatDailyRate(equipment.daily_rate)} />
      </div>

      {detail.loading && <Loading label="Checking availability…" />}
      {availability && (
        <div
          className={`mb-3 rounded-lg border p-3 text-sm ${
            blocked
              ? 'border-red-200 bg-red-50 text-red-800'
              : 'border-leaf-200 bg-leaf-50 text-leaf-800'
          }`}
        >
          {blocked ? (
            <>
              <p className="font-semibold">These dates are already booked.</p>
              <p className="mt-1 text-xs">
                {availability.booked
                  .map((b) => `${formatDate(b.start_date)} → ${formatDate(b.end_date)}`)
                  .join(', ')}
              </p>
            </>
          ) : (
            <p className="font-semibold">Available for your dates.</p>
          )}
        </div>
      )}

      {error && <ErrorBanner message={error} />}

      <form onSubmit={submit} className="space-y-3">
        <div className="grid grid-cols-2 gap-2">
          <Field label="From (inclusive)">
            <Input type="date" min={today} value={start} onChange={(e) => setStart(e.target.value)} />
          </Field>
          <Field label="To (exclusive)">
            <Input type="date" min={addDaysISO(start, 1)} value={end} onChange={(e) => setEnd(e.target.value)} />
          </Field>
        </div>
        <div className="rounded-lg border border-leaf-200 bg-leaf-50 p-3 text-sm">
          <Row label="Rental days" value={formatRentalDays(days)} />
          <Row label="Daily rate" value={formatDailyRate(equipment.daily_rate)} />
          <Row label="Estimated total" value={formatINR(total)} bold />
        </div>
        <div className="flex gap-2">
          <Button type="button" variant="secondary" className="flex-1" onClick={onClose}>Cancel</Button>
          <Button type="submit" className="flex-1" disabled={busy || days <= 0 || blocked}>
            {busy ? 'Requesting…' : blocked ? 'Dates unavailable' : 'Request rental'}
          </Button>
        </div>
      </form>
    </Sheet>
  )
}

function Row({ label, value, bold }: { label: string; value: string; bold?: boolean }) {
  return (
    <div className="flex justify-between gap-3 py-0.5">
      <span className="text-stone-500">{label}</span>
      <span className={`text-right ${bold ? 'font-bold text-stone-900' : 'font-medium text-stone-800'}`}>
        {value}
      </span>
    </div>
  )
}

function MyRentals() {
  const [status, setStatus] = useState('')
  const rentals = useQuery(() => api.myRentals({ status: status || undefined }), [status])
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
      await api.cancelRental(id)
      rentals.reload()
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : 'Could not cancel the rental.')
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

      {error && <ErrorBanner message={error} onDismiss={() => setError(null)} />}
      <QueryBody query={rentals} loadingLabel="Loading your rentals…">
        {(data) =>
          data.items.length === 0 ? (
            <EmptyState
              title="No rentals yet"
              description="Find a machine and request it — your bookings appear here."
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
                          {formatEquipmentType(r.equipment_type)} · {titleCase(r.district)}
                        </p>
                      </div>
                      <StatusBadge status={r.status} kind="booking" />
                    </div>
                    <div className="mt-2 space-y-1 text-sm">
                      <Row label="Dates" value={formatWorkDates(r.start_date, r.end_date)} />
                      <Row label="Daily rate" value={formatDailyRate(r.daily_rate)} />
                      <Row label="Total" value={formatINR(r.total_amount)} bold />
                    </div>
                    {r.status === 'confirmed' && (
                      <Button
                        variant="secondary"
                        className="mt-3 w-full"
                        disabled={busy === r.id}
                        onClick={() => cancel(r.id)}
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
