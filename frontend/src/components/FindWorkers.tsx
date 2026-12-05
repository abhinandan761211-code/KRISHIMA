import { useState } from 'react'
import { api } from '../api/client'
import type { WorkerProfile } from '../api/types'
import { Card, EmptyState, Field, Loading, Select, ErrorBanner } from '../components/ui'
import { formatDailyRate, formatSkill, titleCase } from '../lib/format'
import { useQuery } from '../lib/useQuery'

/**
 * **Find Workers** — the employer side of Phase 5B, which existed only as API
 * (`GET /api/v1/workers`) until the Marketplace sprint surfaced it.
 *
 * A farmer (or warehouse operator) browses available worker profiles by district and
 * skill, sees the expected daily rate and a short bio, and can then post a job for the
 * work they need — hiring itself is the audited job/application flow, not a direct
 * booking, so this screen only *finds* people.
 *
 * Read-only: it never writes. The `GET /workers` endpoint is scoped to
 * farmer/warehouse_operator by the API, so an ordinary account gets 403 here exactly
 * as the server would answer.
 */
export function FindWorkersPanel() {
  const [district, setDistrict] = useState('')
  const [skill, setSkill] = useState('')
  const [applied, setApplied] = useState({ district: '', skill: '' })

  const districts = useQuery(() => api.districts(), [])
  const workers = useQuery(
    () =>
      api.browseWorkers({
        district: applied.district || undefined,
        skill: applied.skill || undefined,
      }),
    [applied.district, applied.skill],
  )

  return (
    <div data-testid="find-workers">
      <div className="mb-3 grid grid-cols-2 gap-2">
        <Field label="District">
          <Select
            value={district}
            onChange={(e) => {
              setDistrict(e.target.value)
              setApplied((p) => ({ ...p, district: e.target.value }))
            }}
            data-testid="workers-district"
          >
            <option value="">All districts</option>
            {(districts.data ?? []).map((d) => (
              <option key={d} value={d}>{titleCase(d)}</option>
            ))}
          </Select>
        </Field>
        <Field label="Skill">
          <Select
            value={skill}
            onChange={(e) => {
              setSkill(e.target.value)
              setApplied((p) => ({ ...p, skill: e.target.value }))
            }}
            data-testid="workers-skill"
          >
            <option value="">Any skill</option>
            {['harvesting', 'sowing', 'tractor_driving', 'spraying', 'weeding', 'irrigation'].map(
              (s) => (
                <option key={s} value={s}>{formatSkill(s)}</option>
              ),
            )}
          </Select>
        </Field>
      </div>

      <p className="mb-2 text-xs text-stone-600">
        Workers available now. To hire, switch to the <strong>Post a job &amp; applicants</strong>
        {' '}view above and post the work you need.
      </p>

      {workers.error && <ErrorBanner message={workers.error.userMessage} onRetry={workers.reload} />}
      {workers.loading && !workers.data && <Loading label="Finding workers…" />}

      {!workers.loading && workers.data && workers.data.items.length === 0 && (
        <div data-testid="workers-empty">
          <EmptyState
            title="No available workers"
            description={
              applied.district || applied.skill
                ? 'No worker matches this district and skill. Try widening the filter.'
                : 'No worker profiles are marked available yet.'
            }
          />
        </div>
      )}

      <ul className="space-y-3">
        {(workers.data?.items ?? []).map((w: WorkerProfile) => (
          <li key={w.id}>
            <Card>
              <div data-testid="worker-card" data-worker-id={w.id}>
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <p className="text-base font-bold text-stone-900">{w.display_name}</p>
                    <p className="text-xs text-stone-600">{titleCase(w.district)}</p>
                  </div>
                  <p className="shrink-0 text-sm font-bold text-leaf-800">
                    {formatDailyRate(w.expected_daily_rate)}
                    <span className="block text-right text-[11px] font-normal text-stone-500">per day</span>
                  </p>
                </div>
                {w.skills.length > 0 && (
                  <div className="mt-2 flex flex-wrap gap-1">
                    {w.skills.map((s) => (
                      <span
                        key={s}
                        className="rounded-full bg-leaf-50 px-2 py-0.5 text-[11px] font-medium text-leaf-800 ring-1 ring-inset ring-leaf-200"
                      >
                        {formatSkill(s)}
                      </span>
                    ))}
                  </div>
                )}
                {w.bio && <p className="mt-2 line-clamp-3 text-sm text-stone-700">{w.bio}</p>}
              </div>
            </Card>
          </li>
        ))}
      </ul>
    </div>
  )
}
