import { useState } from 'react'
import { api, ApiError } from '../api/client'
import type { AreaUnit, CropCycle, CropStatus, Farm, FarmWithCyclesType } from '../api/types'
import { Button, Card, EmptyState, ErrorBanner, Field, Input, Loading, Select, Sheet } from './ui'
import { formatDate } from '../lib/format'
import { useQuery } from '../lib/useQuery'
import { SoilHealthSection } from './SoilHealth'

/**
 * Farmer workspace: **My Farms** and **My Crops** (Phase 13). All text is English.
 *
 * Two screens in one component:
 * * **My Farms** — add or edit a farm (name, village, district, area + unit).
 * * **My Crops** — crop cycles grouped by farm, with status and expected harvest date.
 *   A cycle can be added under a farm and marked harvested (which records the real date).
 *
 * Both are short forms built for a phone: one column, large targets, and the API's
 * validation messages shown verbatim (it already words them for a person).
 */

const STATUS_LABEL: Record<CropStatus, string> = {
  planned: 'Planned',
  growing: 'Growing',
  harvested: 'Harvested',
}

const STATUS_TONE: Record<CropStatus, string> = {
  planned: 'bg-sky-50 text-sky-900 ring-sky-200',
  growing: 'bg-leaf-50 text-leaf-900 ring-leaf-200',
  harvested: 'bg-stone-100 text-stone-700 ring-stone-200',
}

function today(): string {
  // The date input is date-only; build it from local parts so it never shifts a day.
  const d = new Date()
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}

export function FarmsTab({ autoOpenNew = false }: { autoOpenNew?: boolean } = {}) {
  const farms = useQuery(() => api.farms(), [])
  const [editing, setEditing] = useState<Farm | 'new' | null>(null)

  // Arriving from Today's Work "Add your farm": open the form straight away.
  const [openedAuto, setOpenedAuto] = useState(false)
  if (autoOpenNew && !openedAuto && farms.data && farms.data.length === 0) {
    setOpenedAuto(true)
    setEditing('new')
  }

  return (
    <div data-testid="farms-tab">
      <div className="mb-3 flex items-center justify-between gap-2">
        <h3 className="text-base font-bold text-stone-900">My farms</h3>
        <Button className="min-h-11" data-testid="add-farm" onClick={() => setEditing('new')}>
          Add farm
        </Button>
      </div>

      {farms.error && <ErrorBanner message={farms.error.userMessage} onRetry={farms.reload} />}
      {farms.loading && <Loading label="Loading farms…" />}
      {!farms.loading && farms.data && farms.data.length === 0 && (
        <div data-testid="farms-empty">
          <EmptyState
            title="No farms yet"
            description="Add your first farm to start recording crops."
            action={
              <Button data-testid="add-first-farm" onClick={() => setEditing('new')}>
                Add farm
              </Button>
            }
          />
        </div>
      )}

      <ul className="space-y-2">
        {(farms.data ?? []).map((farm) => (
          <li key={farm.id}>
            <Card>
              <div data-testid="farm-row" data-farm-id={farm.id}>
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <p className="truncate text-sm font-semibold text-stone-900">{farm.name}</p>
                    <p className="text-xs text-stone-600">
                      {farm.village} · {farm.district}
                    </p>
                  </div>
                  <p className="shrink-0 text-sm font-semibold text-stone-800">
                    {farm.area} {farm.area_unit}
                  </p>
                </div>
                <p className="mt-1 text-xs text-stone-600">
                  {farm.used_acres} of {farm.area_acres} acres under planned or growing crops
                  {farm.live_crop_count ? ` · ${farm.live_crop_count} live crop${farm.live_crop_count === 1 ? '' : 's'}` : ''}
                </p>
                <Button
                  variant="secondary"
                  className="mt-2 min-h-11 w-full"
                  data-testid="edit-farm"
                  onClick={() => setEditing(farm)}
                >
                  Edit farm
                </Button>
                <SoilHealthSection farm={farm} />
              </div>
            </Card>
          </li>
        ))}
      </ul>

      <FarmForm
        key={editing === 'new' ? 'new' : (editing?.id ?? 'closed')}
        farm={editing === 'new' ? null : editing}
        open={editing !== null}
        onClose={() => setEditing(null)}
        onSaved={() => {
          setEditing(null)
          farms.reload()
        }}
      />
    </div>
  )
}

function FarmForm({
  farm,
  open,
  onClose,
  onSaved,
}: {
  farm: Farm | null
  open: boolean
  onClose: () => void
  onSaved: () => void
}) {
  // Seed once from the farm being edited. The parent mounts a fresh form per farm
  // (``key``), so this never needs to sync state during render.
  const [name, setName] = useState(farm?.name ?? '')
  const [village, setVillage] = useState(farm?.village ?? '')
  const [district, setDistrict] = useState(farm?.district ?? '')
  const [area, setArea] = useState(farm ? String(farm.area) : '')
  const [unit, setUnit] = useState<AreaUnit>((farm?.area_unit as AreaUnit) ?? 'acres')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    if (busy) return
    setBusy(true)
    setError(null)
    try {
      const body = {
        name: name.trim(),
        village: village.trim(),
        district: district.trim(),
        area,
        area_unit: unit,
      }
      if (farm) await api.updateFarm(farm.id, body)
      else await api.createFarm(body)
      onSaved()
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : 'Could not save the farm. Try again.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Sheet open={open} onClose={onClose} title={farm ? 'Edit farm' : 'Add farm'}>
      <form onSubmit={submit} className="space-y-3" data-testid="farm-form">
        {error && <ErrorBanner message={error} onDismiss={() => setError(null)} />}
        <Field label="Farm name">
          <Input required minLength={2} maxLength={120} value={name} onChange={(e) => setName(e.target.value)} data-testid="farm-name" />
        </Field>
        <Field label="Village">
          <Input required maxLength={120} value={village} onChange={(e) => setVillage(e.target.value)} data-testid="farm-village" />
        </Field>
        <Field label="District">
          <Input required maxLength={96} value={district} onChange={(e) => setDistrict(e.target.value)} data-testid="farm-district" />
        </Field>
        <div className="grid grid-cols-2 gap-2">
          <Field label="Land area">
            <Input
              required
              type="number"
              inputMode="decimal"
              min="0.001"
              step="0.001"
              value={area}
              onChange={(e) => setArea(e.target.value)}
              data-testid="farm-area"
            />
          </Field>
          <Field label="Unit">
            <Select value={unit} onChange={(e) => setUnit(e.target.value as AreaUnit)} data-testid="farm-unit">
              <option value="acres">Acres</option>
              <option value="hectares">Hectares</option>
            </Select>
          </Field>
        </div>
        <p className="text-xs text-stone-500">1 hectare = 2.47105 acres.</p>
        <Button type="submit" className="min-h-12 w-full" disabled={busy} data-testid="farm-save">
          {busy ? 'Saving…' : farm ? 'Save changes' : 'Add farm'}
        </Button>
      </form>
    </Sheet>
  )
}

/** My Crops: every farm with its cycles, plus adding and harvesting a cycle. */
export function CropsTab({
  autoOpenFirst = false,
  autoOpenNew = false,
  onReturnToday,
}: {
  autoOpenFirst?: boolean
  /** Arriving from Today's Work: open the add-crop form as the next step. */
  autoOpenNew?: boolean
  /** Show a "Back to Today's Work" shortcut after a crop is saved. */
  onReturnToday?: (cycleId: number) => void
} = {}) {
  const overview = useQuery(() => api.farmsOverview(), [])
  const [addingTo, setAddingTo] = useState<FarmWithCyclesType | null>(null)
  // The cycle just created, so we can offer "Schedule a task for this crop" next.
  const [justSaved, setJustSaved] = useState<CropCycle | null>(null)

  // Arriving from Today's Work "Add a crop cycle": open the form for the first farm
  // that still has no cycles, so the farmer lands straight on the next step.
  const [openedAuto, setOpenedAuto] = useState(false)
  if ((autoOpenFirst || autoOpenNew) && !openedAuto && overview.data) {
    setOpenedAuto(true)
    const target = overview.data.find((f) => (f.cycles ?? []).length === 0) ?? overview.data[0]
    if (target) setAddingTo(target)
  }

  return (
    <div data-testid="crops-tab">
      <h3 className="mb-3 text-base font-bold text-stone-900">My crops</h3>
      {overview.error && <ErrorBanner message={overview.error.userMessage} onRetry={overview.reload} />}
      {overview.loading && <Loading label="Loading crops…" />}

      {justSaved && (
        <div
          role="status"
          className="mb-3 rounded-lg border border-leaf-200 bg-leaf-50 p-3 text-sm text-leaf-800"
          data-testid="crop-saved-next"
        >
          <p className="font-semibold capitalize">
            Crop added: {justSaved.crop}
            {justSaved.variety ? ` (${justSaved.variety})` : ''}.
          </p>
          <p className="mt-1 text-xs">Next: schedule its first task from Today’s Work.</p>
          {onReturnToday && (
            <Button className="mt-2 min-h-11 w-full" data-testid="crop-back-to-today" onClick={() => onReturnToday(justSaved.id)}>
              Back to Today’s Work
            </Button>
          )}
        </div>
      )}
      {!overview.loading && overview.data && overview.data.length === 0 && (
        <div data-testid="crops-empty">
          <EmptyState
            title="No farms yet"
            description="Add a farm first, then record a crop under it. Go to the Farms tab to add your first farm."
          />
        </div>
      )}
      {!overview.loading &&
        overview.data &&
        overview.data.length > 0 &&
        overview.data.every((f) => (f.cycles ?? []).length === 0) &&
        !justSaved && (
          <div data-testid="crops-no-cycles" className="mb-3">
            <EmptyState
              title="No crop cycles yet"
              description="Add your first crop under a farm, then schedule its tasks from Today’s Work."
              action={
                <Button
                  data-testid="add-first-crop"
                  onClick={() => setAddingTo(overview.data![0])}
                >
                  Add crop
                </Button>
              }
            />
          </div>
        )}

      <div className="space-y-4">
        {(overview.data ?? []).map((farm) => (
          <section key={farm.id} data-testid="farm-group" data-farm-id={farm.id}>
            <div className="mb-1 flex items-baseline justify-between gap-2">
              <h4 className="truncate text-sm font-bold text-stone-900">{farm.name}</h4>
              <span className="shrink-0 text-xs text-stone-600">
                {farm.used_acres} / {farm.area_acres} acres in use
              </span>
            </div>
            {(farm.cycles ?? []).length === 0 ? (
              <p className="text-xs text-stone-500" data-testid="farm-group-empty">
                No crops recorded on this farm yet.
              </p>
            ) : (
              <ul className="space-y-2">
                {(farm.cycles ?? []).map((cycle) => (
                  <li key={cycle.id}>
                    <CycleRow cycle={cycle} onChanged={overview.reload} />
                  </li>
                ))}
              </ul>
            )}
            <Button
              variant="secondary"
              className="mt-2 min-h-11 w-full"
              data-testid="add-crop"
              onClick={() => setAddingTo(farm)}
            >
              Add crop under {farm.name}
            </Button>
          </section>
        ))}
      </div>

      <CycleForm
        key={addingTo?.id ?? 'closed'}
        farm={addingTo}
        onClose={() => setAddingTo(null)}
        onSaved={(cycle) => {
          setAddingTo(null)
          setJustSaved(cycle)
          overview.reload()
        }}
      />
    </div>
  )
}

function CycleRow({ cycle, onChanged }: { cycle: CropCycle; onChanged: () => void }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [harvesting, setHarvesting] = useState(false)
  const [harvestDate, setHarvestDate] = useState(today())

  async function markHarvested() {
    if (busy) return
    setBusy(true)
    setError(null)
    try {
      await api.updateCycle(cycle.id, { status: 'harvested', actual_harvest_date: harvestDate })
      setHarvesting(false)
      onChanged()
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : 'Could not mark the crop harvested.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Card>
      <div data-testid="cycle-row" data-cycle-id={cycle.id} data-status={cycle.status}>
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <p className="text-sm font-semibold capitalize text-stone-900">
              {cycle.crop}
              {cycle.variety ? <span className="font-normal text-stone-600"> · {cycle.variety}</span> : null}
            </p>
            <p className="text-xs text-stone-600">
              Sown {formatDate(cycle.sowing_date)} ·{' '}
              {cycle.status === 'harvested'
                ? `Harvested ${formatDate(cycle.actual_harvest_date)}`
                : `Expected harvest ${formatDate(cycle.expected_harvest_date) ?? 'not set'}`}
            </p>
          </div>
          <span
            className={`shrink-0 rounded-full px-2 py-0.5 text-[11px] font-semibold ring-1 ring-inset ${STATUS_TONE[cycle.status]}`}
            data-testid="cycle-status"
          >
            {STATUS_LABEL[cycle.status]}
          </span>
        </div>

        {cycle.status !== 'harvested' && (
          <div className="mt-2">
            {harvesting ? (
              <div className="space-y-2">
                <Field label="Harvest date">
                  <Input
                    type="date"
                    max={today()}
                    value={harvestDate}
                    onChange={(e) => setHarvestDate(e.target.value)}
                    data-testid="harvest-date"
                  />
                </Field>
                <div className="flex gap-2">
                  <Button variant="secondary" className="flex-1 min-h-11" onClick={() => setHarvesting(false)}>
                    Cancel
                  </Button>
                  <Button className="flex-1 min-h-11" disabled={busy || !harvestDate} onClick={() => void markHarvested()} data-testid="harvest-save">
                    {busy ? 'Saving…' : 'Confirm harvest'}
                  </Button>
                </div>
              </div>
            ) : (
              <Button
                variant="secondary"
                className="min-h-11 w-full"
                data-testid="mark-harvested"
                onClick={() => {
                  setHarvestDate(today())
                  setHarvesting(true)
                }}
              >
                Mark harvested
              </Button>
            )}
          </div>
        )}
        {error && <ErrorBanner message={error} onDismiss={() => setError(null)} />}
      </div>
    </Card>
  )
}

function CycleForm({
  farm,
  onClose,
  onSaved,
}: {
  farm: FarmWithCyclesType | null
  onClose: () => void
  onSaved: (cycle: CropCycle) => void
}) {
  const [crop, setCrop] = useState('onion')
  const [variety, setVariety] = useState('')
  const [sowing, setSowing] = useState(today())
  const [expected, setExpected] = useState('')
  const [status, setStatus] = useState<CropStatus>('growing')
  const [area, setArea] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    if (!farm || busy) return
    setBusy(true)
    setError(null)
    try {
      const cycle = await api.createCycle(farm.id, {
        crop: crop.trim(),
        variety: variety.trim() || null,
        sowing_date: sowing,
        expected_harvest_date: expected || null,
        status,
        area,
      })
      onSaved(cycle)
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : 'Could not add the crop. Try again.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Sheet open={farm !== null} onClose={onClose} title={farm ? `Add crop under ${farm.name}` : 'Add crop'}>
      <form onSubmit={submit} className="space-y-3" data-testid="cycle-form">
        {error && <ErrorBanner message={error} onDismiss={() => setError(null)} />}
        <div className="grid grid-cols-2 gap-2">
          <Field label="Crop">
            <Input required value={crop} onChange={(e) => setCrop(e.target.value)} placeholder="onion" data-testid="cycle-crop" />
          </Field>
          <Field label="Variety">
            <Input value={variety} onChange={(e) => setVariety(e.target.value)} placeholder="Nashik red" data-testid="cycle-variety" />
          </Field>
        </div>
        <Field label="Sowing date">
          <Input required type="date" value={sowing} onChange={(e) => setSowing(e.target.value)} data-testid="cycle-sowing" />
        </Field>
        <Field label="Expected harvest date">
          <Input type="date" min={sowing} value={expected} onChange={(e) => setExpected(e.target.value)} data-testid="cycle-expected" />
        </Field>
        <div className="grid grid-cols-2 gap-2">
          <Field label="Status">
            <Select value={status} onChange={(e) => setStatus(e.target.value as CropStatus)} data-testid="cycle-status-select">
              <option value="planned">Planned</option>
              <option value="growing">Growing</option>
              <option value="harvested">Harvested</option>
            </Select>
          </Field>
          <Field label={`Area (${farm?.area_unit ?? 'acres'})`}>
            <Input required type="number" inputMode="decimal" min="0.001" step="0.001" value={area} onChange={(e) => setArea(e.target.value)} data-testid="cycle-area" />
          </Field>
        </div>
        <Button type="submit" className="min-h-12 w-full" disabled={busy} data-testid="cycle-save">
          {busy ? 'Saving…' : 'Add crop'}
        </Button>
      </form>
    </Sheet>
  )
}
