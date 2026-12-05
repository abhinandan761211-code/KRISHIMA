import { useState } from 'react'
import { api, ApiError } from '../api/client'
import type { Job, JobApplication } from '../api/types'
import {
  Button,
  Card,
  EmptyState,
  ErrorBanner,
  Field,
  Input,
  QueryBody,
  Sheet,
  StatusBadge,
} from '../components/ui'
import { formatDailyRate, formatSkill, formatWorkDates, todayPlusDays, titleCase } from '../lib/format'
import { useQuery } from '../lib/useQuery'

/**
 * Hiring section shared by the Farmer and Warehouse Operator dashboards.
 * Employers publish jobs, review applicants, hire/reject, and close jobs.
 */
export function HiringSection({ districts }: { districts: string[] }) {
  const [posting, setPosting] = useState(false)
  const [openJob, setOpenJob] = useState<Job | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const jobs = useQuery(() => api.myJobs(), [])

  async function closeJob(job: Job) {
    setError(null)
    try {
      await api.closeJob(job.id)
      setNotice(`"${job.title}" closed. Existing hires stay visible.`)
      jobs.reload()
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : 'Could not close the job.')
    }
  }

  return (
    <div>
      <div className="mb-3 flex justify-end">
        <Button onClick={() => setPosting(true)}>+ Post a job</Button>
      </div>

      {notice && (
        <div role="status" className="mb-3 rounded-lg border border-leaf-200 bg-leaf-50 p-3 text-sm text-leaf-800">
          {notice}
        </div>
      )}
      {error && <ErrorBanner message={error} onDismiss={() => setError(null)} />}

      <QueryBody query={jobs} loadingLabel="Loading your jobs…">
        {(data) =>
          data.items.length === 0 ? (
            <EmptyState
              title="No jobs posted"
              description="Post a job to hire workers for harvest or warehouse work."
              action={<Button onClick={() => setPosting(true)}>Post a job</Button>}
            />
          ) : (
            <ul className="space-y-3">
              {data.items.map((j) => (
                <li key={j.id}>
                  <Card>
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <h3 className="text-base font-bold text-stone-900">{j.title}</h3>
                        <p className="text-xs text-stone-500">
                          {titleCase(j.district)} · {formatSkill(j.required_skill)}
                        </p>
                      </div>
                      <span
                        className={`rounded-full px-2.5 py-0.5 text-xs font-semibold ${
                          j.status === 'open' ? 'bg-leaf-100 text-leaf-800' : 'bg-stone-200 text-stone-600'
                        }`}
                      >
                        {titleCase(j.status)}
                      </span>
                    </div>
                    <div className="mt-2 space-y-1 text-sm">
                      <div className="flex justify-between">
                        <span className="text-stone-500">Work days</span>
                        <span className="font-medium">{formatWorkDates(j.start_date, j.end_date)}</span>
                      </div>
                      <div className="flex justify-between">
                        <span className="text-stone-500">Daily rate</span>
                        <span className="font-medium">{formatDailyRate(j.offered_daily_rate)}</span>
                      </div>
                      <div className="flex justify-between">
                        <span className="text-stone-500">Positions</span>
                        <span className="font-semibold">
                          {j.hired_count} filled · {j.remaining_positions} of {j.workers_needed} left
                        </span>
                      </div>
                    </div>
                    <div className="mt-3 flex gap-2">
                      <Button className="flex-1" onClick={() => setOpenJob(j)}>
                        Review applicants
                      </Button>
                      {j.status === 'open' && (
                        <Button variant="danger" onClick={() => closeJob(j)}>
                          Close
                        </Button>
                      )}
                    </div>
                  </Card>
                </li>
              ))}
            </ul>
          )
        }
      </QueryBody>

      <PostJobSheet
        open={posting}
        districts={districts}
        onClose={() => setPosting(false)}
        onSaved={(title) => {
          setPosting(false)
          setNotice(`"${title}" published. Workers can now find and apply to it.`)
          jobs.reload()
        }}
      />
      <ApplicantsSheet job={openJob} onClose={() => setOpenJob(null)} onChange={jobs.reload} />
    </div>
  )
}

function PostJobSheet({
  open,
  districts,
  onClose,
  onSaved,
}: {
  open: boolean
  districts: string[]
  onClose: () => void
  onSaved: (title: string) => void
}) {
  const [title, setTitle] = useState('')
  const [description, setDescription] = useState('')
  const [district, setDistrict] = useState(districts[0] ?? 'nashik')
  const [skill, setSkill] = useState('harvesting')
  const [start, setStart] = useState(todayPlusDays(1))
  const [end, setEnd] = useState(todayPlusDays(6))
  const [needed, setNeeded] = useState('1')
  const [rate, setRate] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    setError(null)
    if (end <= start) {
      setError('The end date must be after the start date (the start date is inclusive).')
      return
    }
    setBusy(true)
    try {
      await api.createJob({
        title,
        description,
        district,
        required_skill: skill,
        start_date: start,
        end_date: end,
        workers_needed: Number(needed),
        offered_daily_rate: rate,
      })
      onSaved(title)
      setTitle('')
      setDescription('')
      setRate('')
      setNeeded('1')
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : 'Could not publish the job.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Sheet open={open} onClose={onClose} title="Post a job">
      {error && <ErrorBanner message={error} />}
      <form onSubmit={submit} className="space-y-4">
        <Field label="Title">
          <Input required value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Onion harvest crew" />
        </Field>
        <Field label="Description">
          <Input
            required
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder="Harvest onions in the north field, tools provided."
          />
        </Field>
        <div className="grid grid-cols-2 gap-2">
          <Field label="District">
            <select
              className="block w-full min-h-11 rounded-lg border border-stone-300 px-3 py-2"
              value={district}
              onChange={(e) => setDistrict(e.target.value)}
            >
              {(districts.length ? districts : [district]).map((d) => (
                <option key={d} value={d}>{titleCase(d)}</option>
              ))}
            </select>
          </Field>
          <Field label="Required skill">
            <Input value={skill} onChange={(e) => setSkill(e.target.value)} placeholder="harvesting" />
          </Field>
        </div>
        <div className="grid grid-cols-2 gap-2">
          <Field label="Start (first work day)">
            <Input type="date" required min={todayPlusDays(0)} value={start} onChange={(e) => setStart(e.target.value)} />
          </Field>
          <Field label="End (exclusive)">
            <Input type="date" required min={start} value={end} onChange={(e) => setEnd(e.target.value)} />
          </Field>
        </div>
        <p className="-mt-2 text-xs text-stone-500">
          Workers are expected from {start} up to but <strong>not including</strong> {end}. Adjacent jobs
          (one ending where the next begins) do not conflict.
        </p>
        <div className="grid grid-cols-2 gap-2">
          <Field label="Workers needed">
            <Input
              type="number"
              min="1"
              step="1"
              inputMode="numeric"
              required
              value={needed}
              onChange={(e) => setNeeded(e.target.value)}
            />
          </Field>
          <Field label="Daily rate (₹)">
            <Input
              type="number"
              min="0"
              step="0.01"
              inputMode="decimal"
              required
              value={rate}
              onChange={(e) => setRate(e.target.value)}
              placeholder="450.00"
            />
          </Field>
        </div>
        <div className="flex gap-2">
          <Button type="button" variant="secondary" className="flex-1" onClick={onClose}>Cancel</Button>
          <Button type="submit" className="flex-1" disabled={busy}>
            {busy ? 'Publishing…' : 'Publish job'}
          </Button>
        </div>
      </form>
    </Sheet>
  )
}

function ApplicantsSheet({
  job,
  onClose,
  onChange,
}: {
  job: Job | null
  onClose: () => void
  onChange: () => void
}) {
  const apps = useQuery(
    () => (job ? api.jobApplicants(job.id) : Promise.resolve(null)),
    [job?.id],
  )
  const [busy, setBusy] = useState<number | null>(null)
  const [error, setError] = useState<string | null>(null)

  if (!job) return null

  async function act(id: number, action: 'hire' | 'reject') {
    setBusy(id)
    setError(null)
    try {
      if (action === 'hire') await api.hireApplicant(id)
      else await api.rejectApplicant(id)
      apps.reload()
      onChange()
    } catch (err) {
      if (err instanceof ApiError && err.code === 'conflict') {
        setError(err.detail)
        apps.reload()
        onChange()
      } else {
        setError(err instanceof ApiError ? err.userMessage : 'Action failed.')
      }
    } finally {
      setBusy(null)
    }
  }

  return (
    <Sheet open onClose={onClose} title={`Applicants — ${job.title}`}>
      <p className="mb-3 text-sm text-stone-600">
        {job.hired_count} hired of {job.workers_needed} needed ({job.remaining_positions} position
        {job.remaining_positions === 1 ? '' : 's'} left).
      </p>
      {error && <ErrorBanner message={error} onDismiss={() => setError(null)} />}
      <QueryBody query={apps} loadingLabel="Loading applicants…">
        {(data) =>
          data.items.length === 0 ? (
            <EmptyState title="No applicants yet" description="Workers who apply will appear here." />
          ) : (
            <ul className="space-y-2">
              {data.items.map((a: JobApplication) => (
                <li key={a.id} className="rounded-lg border border-stone-200 p-3">
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <p className="text-sm font-bold text-stone-900">Worker #{a.worker_id}</p>
                      <p className="text-xs text-stone-500">{formatWorkDates(a.start_date, a.end_date)}</p>
                    </div>
                    <StatusBadge status={a.status} kind="application" />
                  </div>
                  {a.message && <p className="mt-1 text-xs italic text-stone-600">"{a.message}"</p>}
                  {a.status === 'applied' && (
                    <div className="mt-2 flex gap-2">
                      <Button
                        className="flex-1"
                        disabled={busy === a.id || job.remaining_positions <= 0}
                        onClick={() => act(a.id, 'hire')}
                      >
                        {busy === a.id ? 'Hiring…' : 'Hire'}
                      </Button>
                      <Button variant="secondary" disabled={busy === a.id} onClick={() => act(a.id, 'reject')}>
                        Reject
                      </Button>
                    </div>
                  )}
                </li>
              ))}
            </ul>
          )
        }
      </QueryBody>
    </Sheet>
  )
}
