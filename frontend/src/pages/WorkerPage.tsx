import { useState } from 'react'
import { api, ApiError } from '../api/client'
import type { Job, JobApplication, WorkerProfile } from '../api/types'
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
import { formatDate, formatDailyRate, formatSkill, formatWorkDates, titleCase } from '../lib/format'
import { useQuery } from '../lib/useQuery'

type Tab = 'jobs' | 'applications' | 'profile'

export function WorkerPage() {
  const [tab, setTab] = useState<Tab>('jobs')
  const profile = useQuery(() => api.myWorkerProfile().catch((e) => {
    // A 404 simply means "no profile yet" — an expected first-run state.
    if (e instanceof ApiError && e.status === 404) return null
    throw e
  }), [])

  return (
    <div>
      <SectionTitle>Work</SectionTitle>
      <div className="mb-4 grid grid-cols-3 gap-1 rounded-lg bg-stone-200 p-1">
        {(['jobs', 'applications', 'profile'] as Tab[]).map((t) => (
          <button
            key={t}
            onClick={() => setTab(t)}
            aria-pressed={tab === t}
            className={`min-h-10 rounded-md text-xs font-semibold sm:text-sm ${tab === t ? 'bg-white text-leaf-800 shadow-sm' : 'text-stone-600'
              }`}
          >
            {t === 'jobs' ? 'Find work' : t === 'applications' ? 'Applications' : 'Profile'}
          </button>
        ))}
      </div>

      {!profile.loading && tab === 'jobs' && !profile.data && (
        <div className="mb-3 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-800">
          Add a profile with your district and skills so employers can find you.{' '}
          <button className="font-semibold underline" onClick={() => setTab('profile')}>
            Create profile
          </button>
        </div>
      )}

      {tab === 'jobs' && <JobSearch />}
      {tab === 'applications' && <MyApplications />}
      {tab === 'profile' && <ProfileEditor initial={profile.data} onSaved={profile.reload} />}
    </div>
  )
}

function JobSearch() {
  const [district, setDistrict] = useState('')
  const [skill, setSkill] = useState('')
  const [applied, setApplied] = useState({ district: '', skill: '' })
  const [selected, setSelected] = useState<Job | null>(null)

  const districts = useQuery(() => api.districts(), [])
  const jobs = useQuery(
    () => api.searchJobs({ district: applied.district || undefined, skill: applied.skill || undefined }),
    [applied.district, applied.skill],
  )

  return (
    <div>
      <form
        onSubmit={(e) => {
          e.preventDefault()
          setApplied({ district, skill })
        }}
        className="mb-4 grid grid-cols-[1fr_1fr_auto] gap-2"
      >
        <Select aria-label="District" value={district} onChange={(e) => setDistrict(e.target.value)}>
          <option value="">All districts</option>
          {(districts.data ?? []).map((d) => (
            <option key={d} value={d}>{titleCase(d)}</option>
          ))}
        </Select>
        <Input
          aria-label="Skill"
          placeholder="Skill (e.g. harvesting)"
          value={skill}
          onChange={(e) => setSkill(e.target.value)}
        />
        <Button type="submit">Search</Button>
      </form>

      <QueryBody query={jobs} loadingLabel="Finding jobs…">
        {(data) =>
          data.items.length === 0 ? (
            <EmptyState
              title="No open jobs match"
              description="Try a different district or skill, or clear the filters."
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
                      <div className="text-right">
                        <p className="text-sm font-bold text-leaf-800">{formatDailyRate(j.offered_daily_rate)}</p>
                        <p className="text-[11px] text-stone-500">
                          {j.remaining_positions} of {j.workers_needed} left
                        </p>
                      </div>
                    </div>
                    <p className="mt-2 text-xs text-stone-600">{formatWorkDates(j.start_date, j.end_date)}</p>
                    <Button
                      className="mt-3 w-full"
                      onClick={() => setSelected(j)}
                      disabled={j.remaining_positions <= 0}
                    >
                      {j.remaining_positions > 0 ? 'View & apply' : 'All positions filled'}
                    </Button>
                  </Card>
                </li>
              ))}
            </ul>
          )
        }
      </QueryBody>

      <ApplySheet job={selected} onClose={() => setSelected(null)} onApplied={jobs.reload} />
    </div>
  )
}

function ApplySheet({ job, onClose, onApplied }: { job: Job | null; onClose: () => void; onApplied: () => void }) {
  const [message, setMessage] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [ok, setOk] = useState(false)
  if (!job) return null

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    setError(null)
    setBusy(true)
    try {
      await api.applyToJob(job!.id, message || null)
      setOk(true)
      onApplied()
    } catch (err) {
      if (err instanceof ApiError && err.code === 'conflict') {
        setError(err.detail)
      } else {
        setError(err instanceof ApiError ? err.userMessage : 'Could not apply.')
      }
    } finally {
      setBusy(false)
    }
  }

  return (
    <Sheet open onClose={onClose} title={job.title}>
      <div className="mb-4 rounded-lg bg-stone-50 p-3 text-sm">
        <Row label="District" value={titleCase(job.district)} />
        <Row label="Skill" value={formatSkill(job.required_skill)} />
        <Row label="Work days" value={formatWorkDates(job.start_date, job.end_date)} />
        <Row label="Daily rate" value={formatDailyRate(job.offered_daily_rate)} />
        <Row label="Positions left" value={`${job.remaining_positions} of ${job.workers_needed}`} />
        <p className="mt-2 border-t border-stone-200 pt-2 text-xs text-stone-600">{job.description}</p>
      </div>
      {ok ? (
        <>
          <p className="rounded-lg border border-leaf-200 bg-leaf-50 p-3 text-sm text-leaf-800">
            Application sent. You'll see the employer's decision under <strong>Applications</strong>.
          </p>
          <Button className="mt-3 w-full" onClick={onClose}>Done</Button>
        </>
      ) : (
        <form onSubmit={submit} className="space-y-3">
          {error && <ErrorBanner message={error} />}
          <Field label="Message (optional)">
            <Input
              value={message}
              onChange={(e) => setMessage(e.target.value)}
              placeholder="I have 5 years of harvesting experience."
            />
          </Field>
          <p className="text-xs text-stone-500">
            You are applying for {formatWorkDates(job.start_date, job.end_date)} at{' '}
            {formatDailyRate(job.offered_daily_rate)}. These terms are saved with your application.
          </p>
          <div className="flex gap-2">
            <Button type="button" variant="secondary" className="flex-1" onClick={onClose}>Cancel</Button>
            <Button type="submit" className="flex-1" disabled={busy}>
              {busy ? 'Applying…' : 'Apply'}
            </Button>
          </div>
        </form>
      )}
    </Sheet>
  )
}

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex justify-between gap-3 py-0.5">
      <span className="text-stone-500">{label}</span>
      <span className="text-right font-medium text-stone-800">{value}</span>
    </div>
  )
}

function MyApplications() {
  const [status, setStatus] = useState('')
  const apps = useQuery(() => api.myApplications({ status: status || undefined }), [status])
  const [busy, setBusy] = useState<number | null>(null)
  const [error, setError] = useState<string | null>(null)

  const filters = [
    { value: '', label: 'All' },
    { value: 'applied', label: 'Pending' },
    { value: 'hired', label: 'Hired' },
    { value: 'rejected', label: 'Not selected' },
    { value: 'withdrawn', label: 'Withdrawn' },
  ]

  async function act(id: number, action: 'withdraw' | 'cancel-hire') {
    setBusy(id)
    setError(null)
    try {
      if (action === 'withdraw') await api.withdrawApplication(id)
      else await api.cancelHire(id)
      apps.reload()
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : 'Action failed.')
    } finally {
      setBusy(null)
    }
  }

  return (
    <div>
      <div className="-mx-1 mb-4 flex gap-1 overflow-x-auto px-1 pb-1 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
        {filters.map((f) => (
          <button
            key={f.value}
            onClick={() => setStatus(f.value)}
            aria-pressed={status === f.value}
            className={`min-h-9 shrink-0 rounded-full px-3 text-sm font-medium ${status === f.value ? 'bg-leaf-600 text-white' : 'bg-white text-stone-600 ring-1 ring-stone-200'
              }`}
          >
            {f.label}
          </button>
        ))}
      </div>

      {error && <ErrorBanner message={error} onDismiss={() => setError(null)} />}
      <QueryBody query={apps} loadingLabel="Loading your applications…">
        {(data) =>
          data.items.length === 0 ? (
            <EmptyState
              title="No applications yet"
              description="Find work and apply — your applications and decisions appear here."
            />
          ) : (
            <ul className="space-y-3">
              {data.items.map((a: JobApplication) => (
                <li key={a.id}>
                  <Card>
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <p className="text-sm font-bold text-stone-900">{a.job_title}</p>
                        <p className="text-xs text-stone-500">
                          {titleCase(a.district)} · {formatSkill(a.required_skill)}
                        </p>
                      </div>
                      <StatusBadge status={a.status} kind="application" />
                    </div>
                    <div className="mt-2 space-y-1 text-sm">
                      <Row label="Work days" value={formatWorkDates(a.start_date, a.end_date)} />
                      <Row label="Daily rate" value={formatDailyRate(a.offered_daily_rate)} />
                    </div>
                    {a.status === 'applied' && (
                      <Button
                        variant="secondary"
                        className="mt-3 w-full"
                        disabled={busy === a.id}
                        onClick={() => act(a.id, 'withdraw')}
                      >
                        {busy === a.id ? 'Withdrawing…' : 'Withdraw application'}
                      </Button>
                    )}
                    {a.status === 'hired' && (
                      <Button
                        variant="secondary"
                        className="mt-3 w-full"
                        disabled={busy === a.id}
                        onClick={() => act(a.id, 'cancel-hire')}
                      >
                        {busy === a.id ? 'Cancelling…' : 'Cancel this hire'}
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

function ProfileEditor({ initial, onSaved }: { initial: WorkerProfile | null | undefined; onSaved: () => void }) {
  const [displayName, setDisplayName] = useState(initial?.display_name ?? '')
  const [district, setDistrict] = useState(initial?.district ?? 'nashik')
  const [skills, setSkills] = useState((initial?.skills ?? []).join(', '))
  const [rate, setRate] = useState(initial?.expected_daily_rate ?? '')
  const [available, setAvailable] = useState(initial?.is_available ?? true)
  const [error, setError] = useState<string | null>(null)
  const [ok, setOk] = useState(false)
  const [busy, setBusy] = useState(false)

  const districts = useQuery(() => api.districts(), [])

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    setError(null)
    setOk(false)
    const skillList = skills.split(',').map((s) => s.trim()).filter(Boolean)
    if (skillList.length === 0) {
      setError('Add at least one skill, separated by commas.')
      return
    }
    setBusy(true)
    try {
      await api.saveWorkerProfile({
        display_name: displayName,
        district,
        skills: skillList,
        expected_daily_rate: rate,
        is_available: available,
      })
      setOk(true)
      onSaved()
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : 'Could not save your profile.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Card>
      {ok && (
        <div role="status" className="mb-3 rounded-lg border border-leaf-200 bg-leaf-50 p-3 text-sm text-leaf-800">
          Profile saved.
        </div>
      )}
      {error && <ErrorBanner message={error} />}
      <form onSubmit={submit} className="space-y-4">
        {initial === undefined && <Loading label="Loading profile…" />}
        <Field label="Your name">
          <Input required value={displayName} onChange={(e) => setDisplayName(e.target.value)} placeholder="Ravi Patil" />
        </Field>
        <Field label="District">
          <Select value={district} onChange={(e) => setDistrict(e.target.value)}>
            {(districts.data ?? [district]).map((d) => (
              <option key={d} value={d}>{titleCase(d)}</option>
            ))}
          </Select>
        </Field>
        <Field label="Skills" hint="Comma separated, e.g. harvesting, tractor driving">
          <Input value={skills} onChange={(e) => setSkills(e.target.value)} placeholder="harvesting, tractor_driving" />
        </Field>
        <Field label="Expected daily rate (₹)">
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
        <label className="flex items-center gap-2 text-sm text-stone-700">
          <input
            type="checkbox"
            checked={available}
            onChange={(e) => setAvailable(e.target.checked)}
            className="h-4 w-4 rounded border-stone-300 text-leaf-600"
          />
          Available for work
        </label>
        <Button type="submit" className="w-full" disabled={busy}>
          {busy ? 'Saving…' : initial ? 'Update profile' : 'Create profile'}
        </Button>
        {initial && (
          <p className="text-xs text-stone-400">Profile #{initial.id} · member since {formatDate(initial.created_at)}</p>
        )}
      </form>
    </Card>
  )
}
