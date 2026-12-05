import { useEffect, useState } from 'react'
import { api, ApiError } from '../api/client'
import type { Activity, ActivityType, PendingSale } from '../api/types'
import { Button, Card, EmptyState, ErrorBanner, Field, Input, Loading, SectionTitle } from '../components/ui'
import { formatDate, formatINR, formatKg, titleCase } from '../lib/format'
import { useQuery } from '../lib/useQuery'
import { useI18n } from '../i18n/context'
import { useVocab } from '../i18n/vocab'
import { ScheduleSheet } from '../components/Calendar'

/**
 * "Aaj ka kaam" — the farmer's home screen.
 *
 * Three sections, all bucketed by the **India calendar date** (the server computes the
 * buckets and returns its `today`):
 *
 * 1. **Today** — planned tasks due today, plus any overdue ones (labelled *Overdue*).
 *    Each row can be marked done or moved to another date; both hit the existing
 *    activity endpoints, so a moved task lands in the right section on reload and a
 *    completed one never returns to pending.
 * 2. **Next 7 days** — planned tasks for tomorrow through today + 7, date-ordered.
 * 3. **Pending in sales** — incoming orders the farmer must act on (confirm / assign a
 *    transporter). Tapping one opens that order's existing detail sheet.
 *
 * Farm and crop come from the activity itself (the API resolves them), so a task shows
 * *which* field and crop it belongs to without another lookup. New work uses the same
 * Schedule sheet as the Calendar tab.
 */

const TYPE_ICON: Record<ActivityType, string> = {
  sowing: '🌱',
  irrigation: '💧',
  fertilization: '🧪',
  harvesting: '🌾',
  other: '📝',
}

const TYPE_LABEL: Record<ActivityType, string> = {
  sowing: 'Sowing',
  irrigation: 'Irrigation',
  fertilization: 'Fertilization',
  harvesting: 'Harvesting',
  other: 'Other',
}

export function TodayWork({
  onOpenOrder,
  onSeeCalendar,
  onStartSetup,
  autoScheduleCycle = null,
  onAutoScheduleHandled,
  refreshSignal = 0,
}: {
  onOpenOrder: (orderId: number) => void
  onSeeCalendar: () => void
  /** First-time setup: open the farmer's next step (add a farm, or add a crop). */
  onStartSetup: (next: 'farm' | 'crop') => void
  /** A crop just saved during setup; open Schedule with it pre-selected, once. */
  autoScheduleCycle?: number | null
  onAutoScheduleHandled?: () => void
  /** Bumped when returning from setup, so the farms/cycles are re-read (not stale). */
  refreshSignal?: number
}) {
  const { t } = useI18n()
  const dashboard = useQuery(() => api.todayDashboard(), [])
  const [notice, setNotice] = useState<string | null>(null)
  const [scheduling, setScheduling] = useState(false)
  // When the farmer schedules straight from a just-saved crop, open the sheet with that crop chosen.
  const [prefillCycle, setPrefillCycle] = useState<number | null>(null)
  const overview = useQuery(() => api.farmsOverview(), [])

  const farms = overview.data ?? []
  const cycles = farms.flatMap((f) =>
    (f.cycles ?? []).map((c) => ({ ...c, farmName: f.name })),
  ) as Parameters<typeof ScheduleSheet>[0]['cycles']
  const data = dashboard.data

  // Arriving from "Back to Today’s Work" after saving a crop: open Schedule pre-selected
  // for that crop, once. Wait until that cycle is actually in the dropdown (the overview
  // may still be refreshing), otherwise the select would reset to empty.
  useEffect(() => {
    if (!autoScheduleCycle) return
    const ready = cycles.some((c) => c.id === autoScheduleCycle)
    if (ready) {
      setPrefillCycle(autoScheduleCycle)
      setScheduling(true)
      onAutoScheduleHandled?.()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoScheduleCycle, overview.data])

  function reload() {
    dashboard.reload()
    overview.reload()
  }

  // Returning from setup: re-read farms/cycles so the setup CTA and the Schedule crop list
  // reflect the new crop immediately instead of a stale snapshot from first mount.
  useEffect(() => {
    if (refreshSignal) {
      dashboard.reload()
      overview.reload()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [refreshSignal])

  if (dashboard.error) {
    return (
      <ErrorBanner
        message={`${t('today.loadFailed')} ${dashboard.error.userMessage}`}
        onRetry={dashboard.reload}
      />
    )
  }
  if (dashboard.loading && !data) {
    return <Loading label={t('today.loading')} />
  }
  if (!data) return null

  const todayCount = data.counts?.today ?? data.today_items.length
  const overdueCount = data.counts?.overdue ?? 0
  const upcomingCount = data.counts?.upcoming ?? data.upcoming_items.length
  const pendingSalesCount = data.counts?.pending_sales ?? data.pending_sales.length
  // Setup state: no farms yet, or farms but no crop cycles. Drives the empty-state CTA.
  const hasNoFarms = farms.length === 0
  const hasNoCycles = !hasNoFarms && cycles.length === 0

  return (
    <div className="mb-5" data-testid="today-work">
      <SectionTitle
        action={
          <Button
            className="min-h-11"
            data-testid="today-add-task"
            onClick={() => {
              // No crop cycle yet: the Schedule sheet would open with an empty crop list.
              // Send the farmer to the next setup step instead.
              if (hasNoFarms) onStartSetup('farm')
              else if (hasNoCycles) onStartSetup('crop')
              else setScheduling(true)
            }}
          >
            {t('today.addTask')}
          </Button>
        }
      >
        {t('today.title')}
      </SectionTitle>
      <p className="-mt-2 mb-3 text-xs text-stone-500" data-testid="today-in-india">
        {t('today.todayInIndia', { date: formatDate(data.today) })}
      </p>

      {notice && (
        <div role="status" className="mb-3 rounded-lg border border-leaf-200 bg-leaf-50 p-3 text-sm text-leaf-800">
          {notice}
        </div>
      )}

      {/* 1 — Today (including overdue) ------------------------------------------ */}
      <Section
        title={t('today.today')}
        count={todayCount}
        badge={overdueCount > 0 ? `${overdueCount} ${t('today.overdue').toLowerCase()}` : undefined}
        testId="today-section"
      >
        {data.today_items.length === 0 ? (
          <EmptyState
            title={t('today.noTasks')}
            description={
              hasNoFarms
                ? 'Start by adding your farm. Then record a crop, and schedule its work here.'
                : hasNoCycles
                  ? 'Add a crop cycle to your farm, then schedule its work here.'
                  : t('today.noTasksHint')
            }
            action={
              hasNoFarms ? (
                <Button data-testid="today-empty-add-farm" onClick={() => onStartSetup('farm')}>
                  Add your farm
                </Button>
              ) : hasNoCycles ? (
                <Button data-testid="today-empty-add-crop" onClick={() => onStartSetup('crop')}>
                  Add a crop cycle
                </Button>
              ) : (
                <Button data-testid="today-empty-schedule" onClick={() => setScheduling(true)}>
                  {t('today.addTask')}
                </Button>
              )
            }
          />
        ) : (
          <ul className="space-y-2">
            {data.today_items.map((a) => (
              <li key={a.id}>
                <TaskRow activity={a} overdue={a.bucket === 'overdue'} onChanged={(m) => { setNotice(m); reload() }} />
              </li>
            ))}
          </ul>
        )}
      </Section>

      {/* 2 — Next 7 days -------------------------------------------------------- */}
      <Section
        title={t('today.next7')}
        count={upcomingCount}
        testId="upcoming-section"
        action={
          <button className="text-xs font-semibold text-leaf-700 underline" onClick={onSeeCalendar}>
            {t('today.seeAll')}
          </button>
        }
      >
        {data.upcoming_items.length === 0 ? (
          <p className="rounded-lg border border-dashed border-stone-300 p-4 text-sm text-stone-600">
            {t('today.noUpcoming')}
          </p>
        ) : (
          <ul className="space-y-2">
            {data.upcoming_items.map((a) => (
              <li key={a.id}>
                <TaskRow activity={a} overdue={false} compact onChanged={(m) => { setNotice(m); reload() }} />
              </li>
            ))}
          </ul>
        )}
      </Section>

      {/* 3 — Pending in sales --------------------------------------------------- */}
      <Section
        title={t('today.pendingSales')}
        count={pendingSalesCount}
        testId="pending-sales-section"
      >
        {data.pending_sales.length === 0 ? (
          <EmptyState title={t('today.noSales')} description={t('today.noSalesHint')} />
        ) : (
          <ul className="space-y-2">
            {data.pending_sales.map((s) => (
              <li key={s.order_id}>
                <PendingSaleRow sale={s} onOpen={() => onOpenOrder(s.order_id)} />
              </li>
            ))}
          </ul>
        )}
      </Section>

      <ScheduleSheet
        open={scheduling}
        cycles={cycles}
        today={data.today}
        initialCycleId={prefillCycle}
        onClose={() => {
          setScheduling(false)
          setPrefillCycle(null)
        }}
        onSaved={() => {
          setScheduling(false)
          setPrefillCycle(null)
          setNotice(t('today.taskAdded'))
          reload()
        }}
      />
    </div>
  )
}

function Section({
  title,
  count,
  badge,
  action,
  testId,
  children,
}: {
  title: string
  count: number
  badge?: string
  action?: React.ReactNode
  testId: string
  children: React.ReactNode
}) {
  return (
    <section className="mb-4" data-testid={testId}>
      <div className="mb-2 flex items-center justify-between gap-2">
        <h3 className="flex items-center gap-2 text-sm font-bold text-stone-900">
          {title}
          <span className="rounded-full bg-stone-200 px-2 py-0.5 text-[11px] font-bold text-stone-700">
            {count}
          </span>
          {badge && (
            <span className="rounded-full bg-rose-100 px-2 py-0.5 text-[11px] font-bold text-rose-800">
              {badge}
            </span>
          )}
        </h3>
        {action}
      </div>
      {children}
    </section>
  )
}

function TaskRow({
  activity,
  overdue,
  compact = false,
  onChanged,
}: {
  activity: Activity
  overdue: boolean
  compact?: boolean
  onChanged: (message: string) => void
}) {
  const { t } = useI18n()
  const [busy, setBusy] = useState<'done' | 'date' | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [editingDate, setEditingDate] = useState(false)
  const [newDate, setNewDate] = useState(activity.planned_date)

  async function run(kind: 'done' | 'date', fn: () => Promise<unknown>, message: string) {
    if (busy) return
    setBusy(kind)
    setError(null)
    try {
      await fn()
      setEditingDate(false)
      onChanged(message)
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : t('net.failed'))
    } finally {
      setBusy(null)
    }
  }

  return (
    <Card className={overdue ? 'border-rose-200 bg-rose-50/40' : undefined}>
      <div data-testid="today-task" data-activity-id={activity.id} data-bucket={activity.bucket}>
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <p className="text-sm font-semibold text-stone-900">
              <span aria-hidden>{TYPE_ICON[activity.activity_type]}</span>{' '}
              {TYPE_LABEL[activity.activity_type]}
            </p>
            <p className="text-xs text-stone-600" data-testid="today-task-farm-crop">
              {activity.farm_name ?? t('today.farm')} ·{' '}
              <span className="capitalize">{activity.crop ?? t('today.crop')}</span>
              {activity.variety ? ` (${activity.variety})` : ''}
            </p>
            <p className="text-xs text-stone-500" data-testid="today-task-date">
              {formatDate(activity.planned_date)}
              {activity.notes ? ` · ${activity.notes}` : ''}
            </p>
          </div>
          {overdue && (
            <span
              className="shrink-0 rounded-full bg-rose-100 px-2 py-0.5 text-[11px] font-semibold text-rose-900 ring-1 ring-inset ring-rose-200"
              data-testid="today-task-overdue"
            >
              {t('today.overdueBadge')}
            </span>
          )}
        </div>

        {error && <ErrorBanner message={error} onDismiss={() => setError(null)} />}

        {!editingDate ? (
          <div className="mt-2 flex gap-2">
            <Button
              className="min-h-10 flex-1"
              data-testid="today-task-done"
              disabled={busy !== null}
              onClick={() => void run('done', () => api.completeActivity(activity.id, {}), t('today.doneToast'))}
            >
              {busy === 'done' ? t('today.markingDone') : `✓ ${t('today.markDone')}`}
            </Button>
            {!compact && (
              <Button
                variant="secondary"
                className="min-h-10 flex-1"
                data-testid="today-task-change-date"
                disabled={busy !== null}
                onClick={() => {
                  setNewDate(activity.planned_date)
                  setEditingDate(true)
                }}
              >
                {t('today.changeDate')}
              </Button>
            )}
          </div>
        ) : (
          <div className="mt-2 space-y-2">
            <Field label={t('today.newDate')}>
              <Input
                type="date"
                value={newDate}
                data-testid="today-task-new-date"
                onChange={(e) => setNewDate(e.target.value)}
              />
            </Field>
            <div className="flex gap-2">
              <Button variant="secondary" className="min-h-10 flex-1" onClick={() => setEditingDate(false)}>
                {t('common.cancel')}
              </Button>
              <Button
                className="min-h-10 flex-1"
                data-testid="today-task-save-date"
                disabled={busy !== null || !newDate}
                onClick={() =>
                  void run('date', () => api.rescheduleActivity(activity.id, newDate), t('today.movedToast'))
                }
              >
                {busy === 'date' ? t('today.saving') : t('today.saveDate')}
              </Button>
            </div>
          </div>
        )}
      </div>
    </Card>
  )
}

function PendingSaleRow({ sale, onOpen }: { sale: PendingSale; onOpen: () => void }) {
  const { t } = useI18n()
  const { action: actionLabel } = useVocab()
  return (
    <button className="w-full text-left" onClick={onOpen} data-testid="pending-sale" data-order-id={sale.order_id}>
      <Card className="hover:border-leaf-300">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <p className="text-sm font-bold text-stone-900">
              <span className="capitalize">{sale.crop}</span> · {formatKg(sale.quantity_kg)}
            </p>
            <p className="text-xs text-stone-600">
              #{sale.order_id} · {formatINR(sale.total_amount)} · {t('role.buyer')} #{sale.buyer_id}
            </p>
          </div>
          <span className="shrink-0 rounded-full bg-amber-100 px-2 py-0.5 text-[11px] font-semibold text-amber-900">
            {titleCase(sale.status)}
          </span>
        </div>
        <p className="mt-2 text-xs font-semibold text-leaf-700">
          {actionLabel(sale.next_action)} · {t('today.openOrder')} →
        </p>
      </Card>
    </button>
  )
}
