import { useEffect, useState } from 'react'
import { api, ApiError } from '../api/client'
import type { Activity, ActivityType, ActivityView, FarmWithCyclesType } from '../api/types'
import { Button, Card, EmptyState, ErrorBanner, Field, Input, Loading, Select, Sheet } from './ui'
import { formatDate } from '../lib/format'
import { useQuery } from '../lib/useQuery'

/**
 * Crop Calendar (Phase 14) inside the Farmer Workspace. All text is English.
 *
 * Four views — **Today**, **Upcoming**, **Overdue**, **Completed** — are calculated by the
 * API against the **India calendar date** (the page returns it as `today`, shown in the
 * header so the farmer can see which day the buckets refer to). Completed activities stay
 * in the crop history as well as the Completed view.
 *
 * Each card shows the farm, crop and date. A planned activity can be rescheduled,
 * completed (with the actual date and a note) or cancelled; repeated completion keeps the
 * one completed record.
 */

const TYPE_LABEL: Record<ActivityType, string> = {
  sowing: 'Sowing',
  irrigation: 'Irrigation',
  fertilization: 'Fertilization',
  harvesting: 'Harvesting',
  other: 'Other',
}

const TYPE_ICON: Record<ActivityType, string> = {
  sowing: '🌱',
  irrigation: '💧',
  fertilization: '🧪',
  harvesting: '🌾',
  other: '📝',
}

const VIEWS: { value: ActivityView; label: string }[] = [
  { value: 'today', label: 'Today' },
  { value: 'upcoming', label: 'Upcoming' },
  { value: 'overdue', label: 'Overdue' },
  { value: 'completed', label: 'Completed' },
]

function indiaTodayInput(): string {
  // The API's "today" is the India calendar date; build the same date locally.
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Asia/Kolkata',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).format(new Date())
  return parts
}

export function CalendarTab() {
  const [view, setView] = useState<ActivityView>('today')
  const [farmId, setFarmId] = useState('')
  const [cycleId, setCycleId] = useState('')
  const [scheduling, setScheduling] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)

  const overview = useQuery(() => api.farmsOverview(), [])
  const page = useQuery(
    () =>
      api.activities({
        view,
        farm_id: farmId ? Number(farmId) : undefined,
        cycle_id: cycleId ? Number(cycleId) : undefined,
      }),
    [view, farmId, cycleId],
  )

  const farms: FarmWithCyclesType[] = overview.data ?? []
  // The cycle filter follows the farm filter (or lists every cycle).
  const cycles = farms
    .filter((f) => !farmId || String(f.id) === farmId)
    .flatMap((f) => (f.cycles ?? []).map((c) => ({ ...c, farmName: f.name })))

  function reloadAll() {
    page.reload()
    overview.reload()
  }

  return (
    <div data-testid="calendar-tab">
      <div className="mb-3 flex items-start justify-between gap-2">
        <div>
          <h3 className="text-base font-bold text-stone-900">Crop calendar</h3>
          <p className="text-xs text-stone-600" data-testid="calendar-today">
            {page.data ? `Today in India: ${formatDate(page.data.today)}` : 'Loading…'}
          </p>
        </div>
        <Button className="min-h-11" data-testid="schedule-activity" onClick={() => setScheduling(true)}>
          Schedule
        </Button>
      </div>

      <div className="mb-2 flex flex-wrap gap-1 rounded-lg bg-stone-200 p-1" role="tablist">
        {VIEWS.map((v) => {
          const count = page.data?.counts?.[v.value]
          return (
            <button
              key={v.value}
              role="tab"
              aria-selected={view === v.value}
              data-testid={`calendar-view-${v.value}`}
              onClick={() => setView(v.value)}
              className={`flex min-h-10 flex-1 items-center justify-center gap-1 rounded-md px-2 text-sm font-semibold ${view === v.value ? 'bg-white text-leaf-800 shadow-sm' : 'text-stone-700'
                }`}
            >
              {v.label}
              {count ? (
                <span className="rounded-full bg-leaf-600 px-1.5 text-[11px] font-bold text-white">
                  {count}
                </span>
              ) : null}
            </button>
          )
        })}
      </div>

      <div className="mb-3 grid grid-cols-2 gap-2">
        <Select
          aria-label="Filter by farm"
          value={farmId}
          data-testid="calendar-farm-filter"
          onChange={(e) => {
            setFarmId(e.target.value)
            setCycleId('')
          }}
        >
          <option value="">All farms</option>
          {farms.map((f) => (
            <option key={f.id} value={f.id}>{f.name}</option>
          ))}
        </Select>
        <Select
          aria-label="Filter by crop"
          value={cycleId}
          data-testid="calendar-cycle-filter"
          onChange={(e) => setCycleId(e.target.value)}
        >
          <option value="">All crops</option>
          {cycles.map((c) => (
            <option key={c.id} value={c.id}>
              {c.crop}{c.variety ? ` (${c.variety})` : ''} — {c.farmName}
            </option>
          ))}
        </Select>
      </div>

      {notice && (
        <div
          role="status"
          className="mb-3 rounded-lg border border-leaf-200 bg-leaf-50 p-3 text-sm text-leaf-800"
          data-testid="calendar-notice"
        >
          {notice}
        </div>
      )}

      {page.error && <ErrorBanner message={page.error.userMessage} onRetry={page.reload} />}
      {page.loading && <Loading label="Loading the calendar…" />}
      {!page.loading && page.data && page.data.items.length === 0 && (
        <div data-testid="calendar-empty">
          <EmptyState
            title={view === 'completed' ? 'No completed activities yet' : `Nothing ${view}`}
            description={
              view === 'completed'
                ? 'Activities you complete appear here and in the crop history.'
                : 'Schedule sowing, irrigation, fertilization or harvesting for your crops.'
            }
            action={
              view !== 'completed' ? (
                <Button data-testid="calendar-empty-schedule" onClick={() => setScheduling(true)}>
                  Schedule an activity
                </Button>
              ) : undefined
            }
          />
        </div>
      )}

      <ul className="space-y-2">
        {(page.data?.items ?? []).map((a) => (
          <li key={a.id}>
            <ActivityCard activity={a} onChanged={reloadAll} />
          </li>
        ))}
      </ul>

      <ScheduleSheet
        open={scheduling}
        cycles={cycles}
        today={page.data?.today ?? indiaTodayInput()}
        onClose={() => setScheduling(false)}
        onSaved={(task) => {
          setScheduling(false)
          setNotice(
            `${task.typeLabel} for ${task.crop} scheduled on ${formatDate(task.plannedDate)}. ` +
              'It is in the calendar now.',
          )
          reloadAll()
        }}
      />
    </div>
  )
}

function ActivityCard({ activity, onChanged }: { activity: Activity; onChanged: () => void }) {
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [mode, setMode] = useState<'none' | 'complete' | 'reschedule'>('none')
  const [actualDate, setActualDate] = useState(indiaTodayInput())
  const [note, setNote] = useState('')
  const [newDate, setNewDate] = useState(activity.planned_date)

  const planned = activity.status === 'planned'
  const tone =
    activity.status === 'completed'
      ? 'border-leaf-200 bg-leaf-50/50'
      : activity.bucket === 'overdue'
        ? 'border-rose-200 bg-rose-50/40'
        : 'border-stone-200'

  async function run(label: string, fn: () => Promise<unknown>) {
    if (busy) return
    setBusy(label)
    setError(null)
    try {
      await fn()
      setMode('none')
      onChanged()
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : 'Something went wrong. Try again.')
    } finally {
      setBusy(null)
    }
  }

  return (
    <Card className={tone}>
      <div
        data-testid="activity-card"
        data-activity-id={activity.id}
        data-status={activity.status}
        data-bucket={activity.bucket}
      >
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <p className="text-sm font-semibold text-stone-900">
              <span aria-hidden>{TYPE_ICON[activity.activity_type]}</span>{' '}
              {TYPE_LABEL[activity.activity_type]}
            </p>
            <p className="text-xs text-stone-600" data-testid="activity-farm-crop">
              {activity.farm_name ?? 'Farm'} · <span className="capitalize">{activity.crop}</span>
              {activity.variety ? ` (${activity.variety})` : ''}
            </p>
            <p className="text-xs text-stone-600" data-testid="activity-date">
              {activity.status === 'completed'
                ? `Done ${formatDate(activity.actual_date)} (planned ${formatDate(activity.planned_date)})`
                : `Planned ${formatDate(activity.planned_date)}`}
            </p>
          </div>
          <span
            className={`shrink-0 rounded-full px-2 py-0.5 text-[11px] font-semibold ring-1 ring-inset ${activity.status === 'completed'
                ? 'bg-leaf-100 text-leaf-900 ring-leaf-200'
                : activity.status === 'cancelled'
                  ? 'bg-stone-100 text-stone-600 ring-stone-200'
                  : activity.bucket === 'overdue'
                    ? 'bg-rose-100 text-rose-900 ring-rose-200'
                    : 'bg-sky-50 text-sky-900 ring-sky-200'
              }`}
            data-testid="activity-status"
          >
            {activity.status === 'completed'
              ? 'Completed'
              : activity.status === 'cancelled'
                ? 'Cancelled'
                : activity.bucket === 'overdue'
                  ? 'Overdue'
                  : activity.bucket === 'today'
                    ? 'Today'
                    : 'Upcoming'}
          </span>
        </div>

        {activity.notes && <p className="mt-1 text-xs text-stone-600">{activity.notes}</p>}
        {activity.completion_note && (
          <p className="mt-1 rounded bg-white/70 p-1.5 text-xs text-stone-700" data-testid="activity-completion-note">
            {activity.completion_note}
          </p>
        )}

        {error && <ErrorBanner message={error} onDismiss={() => setError(null)} />}

        {planned && mode === 'none' && (
          <div className="mt-2 grid grid-cols-2 gap-2">
            <Button
              className="min-h-11"
              data-testid="activity-complete"
              onClick={() => {
                setActualDate(indiaTodayInput())
                setNote('')
                setMode('complete')
              }}
            >
              Mark done
            </Button>
            <Button
              variant="secondary"
              className="min-h-11"
              data-testid="activity-reschedule"
              onClick={() => {
                setNewDate(activity.planned_date)
                setMode('reschedule')
              }}
            >
              Reschedule
            </Button>
          </div>
        )}

        {planned && mode === 'complete' && (
          <div className="mt-2 space-y-2">
            <Field label="Actual date">
              <Input
                type="date"
                value={actualDate}
                onChange={(e) => setActualDate(e.target.value)}
                data-testid="activity-actual-date"
              />
            </Field>
            <Field label="Completion note (optional)">
              <Input
                maxLength={1000}
                value={note}
                onChange={(e) => setNote(e.target.value)}
                placeholder="e.g. Ran the drip line for 2 hours"
                data-testid="activity-completion-note-input"
              />
            </Field>
            <div className="flex gap-2">
              <Button variant="secondary" className="flex-1 min-h-11" onClick={() => setMode('none')}>
                Cancel
              </Button>
              <Button
                className="flex-1 min-h-11"
                disabled={busy !== null}
                data-testid="activity-complete-save"
                onClick={() =>
                  void run('complete', () =>
                    api.completeActivity(activity.id, {
                      actual_date: actualDate,
                      completion_note: note.trim() || null,
                    }),
                  )
                }
              >
                {busy === 'complete' ? 'Saving…' : 'Confirm done'}
              </Button>
            </div>
            <button
              type="button"
              className="min-h-10 w-full text-xs font-medium text-rose-700 underline"
              data-testid="activity-cancel"
              onClick={() => void run('cancel', () => api.cancelActivity(activity.id))}
            >
              Cancel this activity instead
            </button>
          </div>
        )}

        {planned && mode === 'reschedule' && (
          <div className="mt-2 space-y-2">
            <Field label="New date">
              <Input
                type="date"
                value={newDate}
                onChange={(e) => setNewDate(e.target.value)}
                data-testid="activity-new-date"
              />
            </Field>
            <div className="flex gap-2">
              <Button variant="secondary" className="flex-1 min-h-11" onClick={() => setMode('none')}>
                Cancel
              </Button>
              <Button
                className="flex-1 min-h-11"
                disabled={busy !== null || !newDate}
                data-testid="activity-reschedule-save"
                onClick={() => void run('reschedule', () => api.rescheduleActivity(activity.id, newDate))}
              >
                {busy === 'reschedule' ? 'Saving…' : 'Save date'}
              </Button>
            </div>
          </div>
        )}
      </div>
    </Card>
  )
}

export function ScheduleSheet({
  open,
  cycles,
  today,
  onClose,
  onSaved,
  initialCycleId,
}: {
  open: boolean
  cycles: (FarmWithCyclesType['cycles'] extends (infer C)[] | undefined
    ? C & { farmName: string }
    : never)[]
  today: string
  onClose: () => void
  /** Called with the saved task (type label, crop, date) so callers can name it in a notice. */
  onSaved: (task: { typeLabel: string; crop: string; plannedDate: string }) => void
  /** Pre-select a crop (e.g. arriving from a just-saved cycle). */
  initialCycleId?: number | null
}) {
  const [cycleId, setCycleId] = useState(initialCycleId ? String(initialCycleId) : '')
  const [activityType, setActivityType] = useState<ActivityType>('irrigation')
  const [plannedDate, setPlannedDate] = useState(today)
  const [notes, setNotes] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // The sheet stays mounted between openings (only ``open`` toggles), so the initial
  // ``useState`` runs once. When a caller opens it with a specific crop (e.g. straight from
  // a just-saved cycle), sync the selection and default the date to today.
  useEffect(() => {
    if (open && initialCycleId) {
      setCycleId(String(initialCycleId))
      setPlannedDate(today)
      setError(null)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, initialCycleId])

  // Today moves while the app is open (the sheet can be opened the day after mount), and the
  // backend rejects a date in the past — so compare against the current India date, not the
  // value captured at mount.
  const currentToday = indiaTodayInput()
  const dateInPast = Boolean(plannedDate) && plannedDate < currentToday
  const chosen = cycles.find((c) => String(c.id) === cycleId)
  // One sentence that says exactly what is still missing, next to the disabled button.
  const blockedReason =
    cycles.length === 0
      ? 'Create a crop cycle first — a task must belong to a crop.'
      : !cycleId
        ? 'Choose the crop this task belongs to.'
        : !plannedDate
          ? 'Pick a planned date.'
          : dateInPast
            ? `Pick ${formatDate(currentToday)} or a later date — the planned date cannot be in the past.`
            : null

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    if (busy || blockedReason) {
      setError(blockedReason)
      return
    }
    setBusy(true)
    setError(null)
    try {
      await api.scheduleActivity({
        cycle_id: Number(cycleId),
        activity_type: activityType,
        planned_date: plannedDate,
        notes: notes.trim() || null,
      })
      const task = {
        typeLabel: TYPE_LABEL[activityType],
        crop: chosen?.crop ?? 'Crop',
        plannedDate,
      }
      // Reset for the next opening so a stale crop/note never carries over silently.
      setNotes('')
      onSaved(task)
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : 'Could not schedule the activity. Try again.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Sheet open={open} onClose={onClose} title="Schedule an activity">
      <form onSubmit={submit} className="space-y-3" data-testid="schedule-form">
        {error && <ErrorBanner message={error} onDismiss={() => setError(null)} />}

        {cycles.length === 0 && (
          <div
            className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900"
            data-testid="schedule-no-cycles"
          >
            <p className="font-semibold">Add a crop cycle first</p>
            <p className="mt-1 text-xs">
              A farm task belongs to a crop cycle. Create one under <strong>Farm → My Crops</strong>,
              then come back here to schedule your work.
            </p>
          </div>
        )}

        <Field
          label="Crop"
          hint={
            cycles.length === 0
              ? 'No crop cycles yet — create one under Farm → My Crops.'
              : 'Which farm and crop is this task for?'
          }
        >
          <Select
            required
            value={cycleId}
            onChange={(e) => {
              setCycleId(e.target.value)
              setError(null)
            }}
            data-testid="schedule-cycle"
            aria-invalid={!cycleId}
            disabled={cycles.length === 0}
          >
            <option value="">Choose a crop…</option>
            {cycles.map((c) => (
              <option key={c.id} value={c.id}>
                {c.crop}{c.variety ? ` (${c.variety})` : ''} — {c.farmName}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Activity">
          <Select
            value={activityType}
            onChange={(e) => setActivityType(e.target.value as ActivityType)}
            data-testid="schedule-type"
          >
            {(Object.keys(TYPE_LABEL) as ActivityType[]).map((t) => (
              <option key={t} value={t}>{TYPE_LABEL[t]}</option>
            ))}
          </Select>
        </Field>
        <Field
          label="Planned date"
          hint={`Today in India is ${formatDate(currentToday)}.`}
          error={dateInPast ? 'This date has already passed — choose today or later.' : undefined}
        >
          <Input
            required
            type="date"
            value={plannedDate}
            min={currentToday}
            onChange={(e) => {
              setPlannedDate(e.target.value)
              setError(null)
            }}
            data-testid="schedule-date"
            aria-invalid={dateInPast}
          />
        </Field>
        <Field label="Notes (optional)">
          <Input
            maxLength={1000}
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
            placeholder="e.g. Second irrigation, 2 hours"
            data-testid="schedule-notes"
          />
        </Field>
        <Button
          type="submit"
          className="min-h-12 w-full"
          disabled={busy || blockedReason !== null}
          data-testid="schedule-save"
        >
          {busy ? 'Saving…' : 'Schedule'}
        </Button>
        {blockedReason && (
          <p className="text-center text-xs text-stone-600" data-testid="schedule-save-hint" role="status">
            {blockedReason}
          </p>
        )}
      </form>
    </Sheet>
  )
}
