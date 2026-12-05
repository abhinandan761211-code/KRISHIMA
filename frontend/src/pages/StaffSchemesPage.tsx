import { useState } from 'react'
import { api, ApiError } from '../api/client'
import type { SchemeWritePayload, StaffScheme } from '../api/types'
import { Button, Card, EmptyState, ErrorBanner, Field, Input, Loading, SectionTitle, Select, Sheet } from '../components/ui'
import { formatDate } from '../lib/format'
import { useQuery } from '../lib/useQuery'

/**
 * **Staff → Government Schemes catalog.** English copy throughout.
 *
 * Only accounts holding a staff role can reach this: the route is gated by `RequireStaff`
 * and every request is refused with 403 by the API (which is the real authority). Staff can
 * create a **draft**, edit it, **publish** it, or **archive** it.
 *
 * Publishing is refused by the server unless the entry has an official source URL and a
 * verification date; the screen shows the exact reasons in that case, and the entry stays a
 * draft. This is how unverified research stays off the farmer's screen.
 */

const CATEGORIES = [
  { value: 'income_support', label: 'Income Support' },
  { value: 'crop_insurance', label: 'Crop Insurance' },
  { value: 'irrigation', label: 'Irrigation' },
  { value: 'equipment_subsidy', label: 'Equipment Subsidy' },
] as const

const STATUS_FILTERS = [
  { value: '', label: 'All' },
  { value: 'draft', label: 'Drafts' },
  { value: 'published', label: 'Published' },
  { value: 'archived', label: 'Archived' },
]

const STATUS_TONE: Record<string, string> = {
  draft: 'bg-amber-100 text-amber-900 ring-amber-300',
  published: 'bg-leaf-100 text-leaf-800 ring-leaf-300',
  archived: 'bg-stone-200 text-stone-700 ring-stone-300',
}

export function StaffSchemesPage() {
  const [status, setStatus] = useState('')
  const [editing, setEditing] = useState<StaffScheme | 'new' | null>(null)
  const list = useQuery(() => api.staffSchemes({ status: status || undefined }), [status])

  return (
    <div data-testid="staff-schemes-page">
      <SectionTitle
        action={
          <Button className="min-h-11" data-testid="staff-scheme-new" onClick={() => setEditing('new')}>
            New entry
          </Button>
        }
      >
        Government Schemes — catalog
      </SectionTitle>
      <p className="mb-3 text-sm text-stone-600">
        Publish only entries checked against an official Government source. An entry cannot go
        live without a source URL and the date it was verified.
      </p>

      <div className="mb-3 flex gap-1 overflow-x-auto pb-1">
        {STATUS_FILTERS.map((f) => (
          <button
            key={f.value || 'all'}
            onClick={() => setStatus(f.value)}
            aria-pressed={status === f.value}
            data-testid={`staff-scheme-filter-${f.value || 'all'}`}
            className={`min-h-10 shrink-0 rounded-full px-3 text-sm font-medium ${status === f.value ? 'bg-leaf-600 text-white' : 'bg-white text-stone-700 ring-1 ring-stone-200'
              }`}
          >
            {f.label}
          </button>
        ))}
      </div>

      {list.error && (
        <ErrorBanner
          message={list.error.status === 403 ? 'This page is restricted to staff accounts.' : list.error.userMessage}
          onRetry={list.reload}
        />
      )}
      {list.loading && <Loading label="Loading catalog…" />}
      {!list.loading && list.data && list.data.items.length === 0 && (
        <div data-testid="staff-schemes-empty">
          <EmptyState
            title="No catalog entries"
            description="Create the first entry as a draft, then publish it once the official source is verified."
            action={<Button onClick={() => setEditing('new')}>New entry</Button>}
          />
        </div>
      )}

      <ul className="space-y-3">
        {(list.data?.items ?? []).map((scheme) => (
          <li key={scheme.id}>
            <StaffSchemeCard
              scheme={scheme}
              onChanged={list.reload}
              onEdit={() => setEditing(scheme)}
            />
          </li>
        ))}
      </ul>

      <StaffSchemeForm
        key={editing === 'new' ? 'new' : (editing?.id ?? 'closed')}
        scheme={editing === 'new' ? null : editing}
        open={editing !== null}
        onClose={() => setEditing(null)}
        onSaved={() => {
          setEditing(null)
          list.reload()
        }}
      />
    </div>
  )
}

function StaffSchemeCard({
  scheme,
  onChanged,
  onEdit,
}: {
  scheme: StaffScheme
  onChanged: () => void
  onEdit: () => void
}) {
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [problems, setProblems] = useState<string[]>([])

  async function publish() {
    if (busy) return
    setBusy('publish')
    setError(null)
    setProblems([])
    try {
      const result = await api.publishScheme(scheme.id)
      if (!result.published) setProblems(result.problems ?? [])
      onChanged()
    } catch (err) {
      // A 422 carries the reason the entry could not be published; keep it visible.
      setError(err instanceof ApiError ? err.userMessage : 'Could not publish the entry.')
    } finally {
      setBusy(null)
    }
  }

  async function archive() {
    if (busy) return
    setBusy('archive')
    setError(null)
    try {
      await api.archiveScheme(scheme.id)
      onChanged()
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : 'Could not archive the entry.')
    } finally {
      setBusy(null)
    }
  }

  return (
    <Card>
      <div data-testid="staff-scheme-card" data-scheme-id={scheme.id} data-status={scheme.status}>
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <p className="text-sm font-semibold text-stone-900">{scheme.name}</p>
            <p className="text-xs text-stone-600">
              {scheme.level === 'national' ? 'Nationwide' : `State: ${titleCase(scheme.state ?? '')}`} · {scheme.category}
            </p>
          </div>
          <span className={`shrink-0 rounded-full px-2 py-0.5 text-[11px] font-semibold ring-1 ring-inset ${STATUS_TONE[scheme.status]}`}>
            {scheme.status}
          </span>
        </div>
        <p className="mt-1 text-xs text-stone-600">
          Source: {scheme.source_name} · Last verified {formatDate(scheme.last_verified_on)}
        </p>

        {error && <ErrorBanner message={error} onDismiss={() => setError(null)} />}
        {problems.length > 0 && (
          <div role="alert" className="mt-2 rounded-lg border border-amber-300 bg-amber-50 p-2 text-xs text-amber-900" data-testid="publish-problems">
            <p className="font-semibold">Not published — fix these first:</p>
            <ul className="mt-1 list-disc pl-4">
              {problems.map((p, i) => (
                <li key={i}>{p}</li>
              ))}
            </ul>
          </div>
        )}

        <div className="mt-3 grid grid-cols-3 gap-2">
          <Button variant="secondary" className="min-h-11" onClick={onEdit} data-testid="staff-scheme-edit">
            Edit
          </Button>
          <Button
            className="min-h-11"
            disabled={busy !== null || scheme.status === 'published'}
            onClick={() => void publish()}
            data-testid="staff-scheme-publish"
          >
            {busy === 'publish' ? 'Publishing…' : 'Publish'}
          </Button>
          <Button
            variant="danger"
            className="min-h-11"
            disabled={busy !== null || scheme.status === 'archived'}
            onClick={() => void archive()}
            data-testid="staff-scheme-archive"
          >
            {busy === 'archive' ? 'Archiving…' : 'Archive'}
          </Button>
        </div>
      </div>
    </Card>
  )
}

function todayISO(): string {
  const d = new Date()
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}

/** States are stored lower-case (e.g. ``maharashtra``); show them capitalised. */
function titleCase(s: string): string {
  return s.replace(/\b\w/g, (c) => c.toUpperCase())
}

function StaffSchemeForm({
  scheme,
  open,
  onClose,
  onSaved,
}: {
  scheme: StaffScheme | null
  open: boolean
  onClose: () => void
  onSaved: () => void
}) {
  const [name, setName] = useState(scheme?.name ?? '')
  const [category, setCategory] = useState<string>(scheme?.category ?? 'income_support')
  const [level, setLevel] = useState<'national' | 'state'>(scheme?.level ?? 'national')
  const [state, setState] = useState(scheme?.state ?? '')
  const [districts, setDistricts] = useState<string>((scheme?.districts ?? []).join(', '))
  const [benefit, setBenefit] = useState(scheme?.benefit_summary ?? '')
  const [eligibility, setEligibility] = useState(scheme?.eligibility_summary ?? '')
  const [criteria, setCriteria] = useState((scheme?.eligibility_criteria ?? []).join('\n'))
  const [documents, setDocuments] = useState((scheme?.required_documents ?? []).join('\n'))
  const [applicationStatus, setApplicationStatus] = useState<'open' | 'closed' | 'unverified'>(
    scheme?.application_status ?? 'open',
  )
  const [deadline, setDeadline] = useState(scheme?.deadline ?? '')
  const [applyUrl, setApplyUrl] = useState(scheme?.apply_url ?? '')
  const [offline, setOffline] = useState(scheme?.offline_instructions ?? '')
  const [sourceName, setSourceName] = useState(scheme?.source_name ?? '')
  const [sourceUrl, setSourceUrl] = useState(scheme?.source_url ?? '')
  const [verifiedOn, setVerifiedOn] = useState(scheme?.last_verified_on ?? todayISO())
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const lines = (s: string) => s.split('\n').map((l) => l.trim()).filter(Boolean)
  const districtList = () => districts.split(',').map((d) => d.trim()).filter(Boolean)

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    if (busy) return
    setBusy(true)
    setError(null)
    const body: SchemeWritePayload = {
      name: name.trim(),
      category: category as SchemeWritePayload['category'],
      level,
      state: level === 'state' ? state.trim() || null : null,
      districts: level === 'state' ? districtList() : [],
      benefit_summary: benefit.trim(),
      eligibility_summary: eligibility.trim(),
      eligibility_criteria: lines(criteria),
      required_documents: lines(documents),
      application_status: applicationStatus,
      deadline: applicationStatus === 'open' && deadline ? deadline : null,
      apply_url: applyUrl.trim() || null,
      offline_instructions: offline.trim() || null,
      source_name: sourceName.trim(),
      source_url: sourceUrl.trim(),
      last_verified_on: verifiedOn,
    }
    try {
      if (scheme) await api.updateScheme(scheme.id, body)
      else await api.createScheme(body)
      onSaved()
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : 'Could not save the entry.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Sheet open={open} onClose={onClose} title={scheme ? 'Edit catalog entry' : 'New catalog entry'}>
      <form onSubmit={submit} className="space-y-3" data-testid="staff-scheme-form">
        {error && <ErrorBanner message={error} onDismiss={() => setError(null)} />}

        <Field label="Name">
          <Input required value={name} onChange={(e) => setName(e.target.value)} data-testid="staff-scheme-name" />
        </Field>
        <div className="grid grid-cols-2 gap-2">
          <Field label="Category">
            <Select value={category} onChange={(e) => setCategory(e.target.value)} data-testid="staff-scheme-category">
              {CATEGORIES.map((c) => (
                <option key={c.value} value={c.value}>{c.label}</option>
              ))}
            </Select>
          </Field>
          <Field label="Coverage">
            <Select
              value={level}
              onChange={(e) => setLevel(e.target.value as 'national' | 'state')}
              data-testid="staff-scheme-level"
            >
              <option value="national">National (all states)</option>
              <option value="state">State</option>
            </Select>
          </Field>
        </div>
        {level === 'state' && (
          <div className="grid grid-cols-2 gap-2">
            <Field label="State" hint="Lower-case, e.g. maharashtra">
              <Input required value={state} onChange={(e) => setState(e.target.value)} data-testid="staff-scheme-state" />
            </Field>
            <Field label="Districts (optional)" hint="Comma separated; blank = whole state">
              <Input value={districts} onChange={(e) => setDistricts(e.target.value)} data-testid="staff-scheme-districts" />
            </Field>
          </div>
        )}

        <Field label="Benefit summary">
          <textarea
            required
            className="block min-h-20 w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-base text-stone-900 shadow-sm focus:border-leaf-500 focus:outline-none focus:ring-2 focus:ring-leaf-300"
            value={benefit}
            onChange={(e) => setBenefit(e.target.value)}
            data-testid="staff-scheme-benefit"
          />
        </Field>
        <Field label="Basic eligibility">
          <Input required value={eligibility} onChange={(e) => setEligibility(e.target.value)} data-testid="staff-scheme-eligibility" />
        </Field>
        <Field label="Eligibility criteria" hint="One per line">
          <textarea
            className="block min-h-20 w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm text-stone-900 shadow-sm focus:border-leaf-500 focus:outline-none focus:ring-2 focus:ring-leaf-300"
            value={criteria}
            onChange={(e) => setCriteria(e.target.value)}
            data-testid="staff-scheme-criteria"
          />
        </Field>
        <Field label="Document checklist" hint="One document per line">
          <textarea
            className="block min-h-20 w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm text-stone-900 shadow-sm focus:border-leaf-500 focus:outline-none focus:ring-2 focus:ring-leaf-300"
            value={documents}
            onChange={(e) => setDocuments(e.target.value)}
            data-testid="staff-scheme-documents"
          />
        </Field>

        <div className="grid grid-cols-2 gap-2">
          <Field label="Application status">
            <Select
              value={applicationStatus}
              onChange={(e) => setApplicationStatus(e.target.value as 'open' | 'closed' | 'unverified')}
              data-testid="staff-scheme-app-status"
            >
              <option value="open">Open</option>
              <option value="closed">Closed</option>
              <option value="unverified">Unverified</option>
            </Select>
          </Field>
          <Field label="Deadline (open only)" hint="Leave blank unless confirmed">
            <Input
              type="date"
              value={deadline}
              disabled={applicationStatus !== 'open'}
              onChange={(e) => setDeadline(e.target.value)}
              data-testid="staff-scheme-deadline"
            />
          </Field>
        </div>

        <Field label="Online apply URL (optional)" hint="Official portal; leave blank for offline">
          <Input value={applyUrl} onChange={(e) => setApplyUrl(e.target.value)} data-testid="staff-scheme-apply-url" />
        </Field>
        <Field label="Offline instructions (optional)">
          <textarea
            className="block min-h-16 w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm text-stone-900 shadow-sm focus:border-leaf-500 focus:outline-none focus:ring-2 focus:ring-leaf-300"
            value={offline}
            onChange={(e) => setOffline(e.target.value)}
            data-testid="staff-scheme-offline"
          />
        </Field>

        <div className="rounded-lg border border-leaf-200 bg-leaf-50 p-3">
          <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-leaf-800">
            Official source (required to publish)
          </p>
          <div className="space-y-2">
            <Field label="Source name">
              <Input required value={sourceName} onChange={(e) => setSourceName(e.target.value)} data-testid="staff-scheme-source-name" />
            </Field>
            <Field label="Source URL" hint="https://…">
              <Input required type="url" value={sourceUrl} onChange={(e) => setSourceUrl(e.target.value)} data-testid="staff-scheme-source-url" />
            </Field>
            <Field label="Last verified on">
              <Input required type="date" value={verifiedOn} onChange={(e) => setVerifiedOn(e.target.value)} data-testid="staff-scheme-verified" />
            </Field>
          </div>
        </div>

        <div className="flex gap-2">
          <Button type="button" variant="secondary" className="flex-1" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" className="min-h-12 flex-1" disabled={busy} data-testid="staff-scheme-save">
            {busy ? 'Saving…' : scheme ? 'Save changes' : 'Create draft'}
          </Button>
        </div>
      </form>
    </Sheet>
  )
}
