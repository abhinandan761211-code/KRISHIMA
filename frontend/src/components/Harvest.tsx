import { useState } from 'react'
import { api, ApiError } from '../api/client'
import type { CropGrade, FarmWithCyclesType, HarvestLot } from '../api/types'
import { Button, Card, EmptyState, ErrorBanner, Field, Input, Loading, Select, Sheet } from './ui'
import { formatDate, formatKg, todayLocal } from '../lib/format'
import { useQuery } from '../lib/useQuery'

/**
 * Farmer workspace: **Harvest** (Phase 15). All text is English.
 *
 * * Lists the farmer's harvest lots with what is still **Available to list** on each.
 * * **Record Harvest** — pick one of the farmer's live crop cycles, then enter date,
 *   quantity (kg or quintal), grade and notes. Quantity is stored in kg.
 *
 * The total available to list is shown at the top and is what the listing form prefills
 * from, so a farmer can only ever list what they actually harvested.
 */

const GRADES: CropGrade[] = ['A', 'B', 'C']

export function HarvestTab({ onList }: { onList: (lot: HarvestLot) => void }) {
  const lots = useQuery(() => api.harvestLots(), [])
  const [recording, setRecording] = useState(false)

  const items = lots.data?.items ?? []
  const totalAvailable = items.reduce((sum, lot) => sum + Number(lot.available_kg), 0)

  return (
    <div data-testid="harvest-tab">
      <div className="mb-3 flex items-center justify-between gap-2">
        <h3 className="text-base font-bold text-stone-900">Harvest</h3>
        <Button className="min-h-11" data-testid="record-harvest" onClick={() => setRecording(true)}>
          Record Harvest
        </Button>
      </div>

      <Card className="mb-3">
        <p className="text-[11px] uppercase tracking-wide text-stone-500">Available to list</p>
        <p className="text-2xl font-extrabold text-leaf-800" data-testid="available-to-list">
          {lots.data ? formatKg(totalAvailable) : '…'}
        </p>
        <p className="mt-0.5 text-xs text-stone-600">
          Harvested minus what listings have allocated or sold. The unsold part goes back up
          when you close a listing, and a cancelled order returns to it too.
        </p>
      </Card>

      {lots.error && <ErrorBanner message={lots.error.userMessage} onRetry={lots.reload} />}
      {lots.loading && <Loading label="Loading harvest lots…" />}
      {!lots.loading && lots.data && items.length === 0 && (
        <div data-testid="harvest-empty">
          <EmptyState
            title="No harvest recorded yet"
            description="Record what you harvested from a crop to start listing it."
            action={
              <Button data-testid="record-first-harvest" onClick={() => setRecording(true)}>
                Record Harvest
              </Button>
            }
          />
        </div>
      )}

      <ul className="space-y-2">
        {items.map((lot) => (
          <li key={lot.id}>
            <Card>
              <div data-testid="harvest-row" data-lot-id={lot.id} data-available={lot.available_kg}>
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <p className="truncate text-sm font-semibold capitalize text-stone-900">
                      {lot.crop}
                      {lot.variety ? <span className="font-normal text-stone-600"> · {lot.variety}</span> : null}
                    </p>
                    <p className="text-xs text-stone-600">
                      {lot.farm_name ?? 'Farm'} · grade {lot.grade} · {formatDate(lot.harvest_date)}
                    </p>
                  </div>
                  <p className="shrink-0 text-sm font-bold text-leaf-800" data-testid="lot-available">
                    {formatKg(lot.available_kg)}
                  </p>
                </div>
                <p className="mt-1 text-xs text-stone-600">
                  {formatKg(lot.quantity_kg)} harvested · {formatKg(lot.allocated_kg)} allocated or sold
                </p>
                {lot.notes && <p className="mt-1 text-xs text-stone-500">{lot.notes}</p>}
                <Button
                  variant="secondary"
                  className="mt-2 min-h-11 w-full"
                  data-testid="list-from-lot"
                  disabled={Number(lot.available_kg) <= 0}
                  onClick={() => onList(lot)}
                >
                  {Number(lot.available_kg) > 0 ? 'List from this lot' : 'Nothing left to list'}
                </Button>
              </div>
            </Card>
          </li>
        ))}
      </ul>

      <HarvestForm
        open={recording}
        onClose={() => setRecording(false)}
        onSaved={() => {
          setRecording(false)
          lots.reload()
        }}
      />
    </div>
  )
}

function HarvestForm({
  open,
  onClose,
  onSaved,
}: {
  open: boolean
  onClose: () => void
  onSaved: () => void
}) {
  const overview = useQuery(() => api.farmsOverview(), [])
  // Only live cycles can be harvested: a cycle already marked harvested has its produce
  // recorded, and the lot is what the farmer lists from after that.
  const cycles = (overview.data ?? [])
    .filter((farm: FarmWithCyclesType) => (farm.cycles ?? []).length > 0)
    .flatMap((farm) =>
      (farm.cycles ?? [])
        .filter((cycle) => cycle.status !== 'harvested')
        .map((cycle) => ({ ...cycle, farmName: farm.name })),
    )

  const [cycleId, setCycleId] = useState<string>('')
  const [grade, setGrade] = useState<CropGrade>('A')
  const [quantity, setQuantity] = useState('')
  const [unit, setUnit] = useState<'kg' | 'quintal'>('kg')
  const [harvestDate, setHarvestDate] = useState(todayLocal())
  const [notes, setNotes] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const enteredKg = Number(quantity || 0) * (unit === 'quintal' ? 100 : 1)

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    if (busy) return
    if (!cycleId) {
      setError('Choose the crop cycle this harvest came from.')
      return
    }
    setBusy(true)
    setError(null)
    try {
      await api.recordHarvest({
        cycle_id: Number(cycleId),
        grade,
        quantity,
        unit,
        harvest_date: harvestDate,
        notes: notes.trim() || null,
      })
      setQuantity('')
      setNotes('')
      onSaved()
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : 'Could not record the harvest. Try again.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Sheet open={open} onClose={onClose} title="Record Harvest">
      <form onSubmit={submit} className="space-y-3" data-testid="harvest-form">
        {error && <ErrorBanner message={error} onDismiss={() => setError(null)} />}

        {overview.loading && <Loading label="Loading your crops…" />}
        {!overview.loading && cycles.length === 0 && (
          <p className="rounded-lg bg-amber-50 p-3 text-sm text-amber-900" data-testid="harvest-no-cycles">
            Add a crop under one of your farms first — a harvest is recorded against a crop.
          </p>
        )}

        {cycles.length > 0 && (
          <Field label="Crop cycle">
            <Select
              required
              value={cycleId}
              onChange={(e) => setCycleId(e.target.value)}
              data-testid="harvest-cycle"
            >
              <option value="">Choose a crop…</option>
              {cycles.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.crop}
                  {c.variety ? ` (${c.variety})` : ''} · {c.farmName}
                </option>
              ))}
            </Select>
          </Field>
        )}

        <div className="grid grid-cols-[1fr_7rem] gap-2">
          <Field label="Quantity harvested">
            <Input
              required
              type="number"
              inputMode="decimal"
              min="0.001"
              step="0.001"
              value={quantity}
              onChange={(e) => setQuantity(e.target.value)}
              placeholder={unit === 'quintal' ? 'e.g. 10' : 'e.g. 1000'}
              data-testid="harvest-quantity"
            />
          </Field>
          <Field label="Unit" hint={unit === 'quintal' ? '1 quintal = 100 kg' : 'Measured in kg'}>
            <Select
              value={unit}
              onChange={(e) => setUnit(e.target.value as 'kg' | 'quintal')}
              data-testid="harvest-unit"
            >
              <option value="kg">kg</option>
              <option value="quintal">quintal</option>
            </Select>
          </Field>
        </div>
        {enteredKg > 0 && (
          <p className="-mt-2 text-xs text-stone-500" data-testid="harvest-converted">
            Will be stored as {formatKg(enteredKg)}
            {unit === 'quintal' ? ` — ${quantity} quintal × 100` : ''}
          </p>
        )}

        <div className="grid grid-cols-2 gap-2">
          <Field label="Grade">
            <Select value={grade} onChange={(e) => setGrade(e.target.value as CropGrade)} data-testid="harvest-grade">
              {GRADES.map((g) => (
                <option key={g} value={g}>
                  {g === 'A' ? 'A (best)' : g}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Harvest date">
            <Input
              required
              type="date"
              max={todayLocal()}
              value={harvestDate}
              onChange={(e) => setHarvestDate(e.target.value)}
              data-testid="harvest-date"
            />
          </Field>
        </div>

        <Field label="Notes (optional)">
          <Input
            maxLength={1000}
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
            placeholder="First pick, north field"
            data-testid="harvest-notes"
          />
        </Field>

        <Button type="submit" className="min-h-12 w-full" disabled={busy} data-testid="harvest-save">
          {busy ? 'Saving…' : 'Record Harvest'}
        </Button>
      </form>
    </Sheet>
  )
}
