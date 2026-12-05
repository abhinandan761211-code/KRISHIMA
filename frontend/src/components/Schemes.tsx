import { useEffect, useMemo, useState } from 'react'
import { api, ApiError } from '../api/client'
import type { Scheme, SchemeAction, SchemeCategoryValue, SchemeCoverageType } from '../api/types'
import { Button, Card, EmptyState, ErrorBanner, Field, Input, Loading, SectionTitle, Sheet } from './ui'
import { formatDate } from '../lib/format'
import { useQuery } from '../lib/useQuery'

/**
 * Farmer dashboard → **Government Schemes** (MVP). All text is English.
 *
 * What a farmer can do here:
 * * filter the catalog by **state, district, category** — prefilled from the farm profile
 *   when available, and freely changeable without touching the saved farm address;
 * * open a scheme to read its benefit summary, eligibility, **document checklist**, the
 *   single application action (online / offline / closed / check the official source), the
 *   official source and the **last verified** date;
 * * **save / unsave** a scheme, and find saved schemes under the **Saved** view.
 *
 * The location and category are chosen **here**, in this screen — they never write back to a
 * farm. National and statewide schemes are included by the API when the chosen district is
 * covered; the screen only shows what it is given.
 *
 * No Aadhaar number, bank details or document scans are collected: the checklist is read
 * only, and applying happens on the official channel.
 */

const CATEGORIES: { value: SchemeCategoryValue | ''; label: string }[] = [
  { value: '', label: 'All categories' },
  { value: 'income_support', label: 'Income Support' },
  { value: 'crop_insurance', label: 'Crop Insurance' },
  { value: 'irrigation', label: 'Irrigation' },
  { value: 'equipment_subsidy', label: 'Equipment Subsidy' },
]

const CATEGORY_LABEL: Record<string, string> = {
  income_support: 'Income Support',
  crop_insurance: 'Crop Insurance',
  irrigation: 'Irrigation',
  equipment_subsidy: 'Equipment Subsidy',
}

/** The one line a farmer reads to know what they can do now. Never implies "open" wrongly. */
function ActionBadge({ action, status }: { action: SchemeAction; status: string }) {
  const map: Record<SchemeAction, { label: string; className: string }> = {
    apply_online: { label: 'Apply on official portal', className: 'bg-leaf-100 text-leaf-800 ring-leaf-300' },
    offline: { label: 'Apply offline', className: 'bg-blue-100 text-blue-900 ring-blue-300' },
    closed: { label: 'Applications closed', className: 'bg-stone-200 text-stone-700 ring-stone-300' },
    check_source: { label: 'Check official source', className: 'bg-amber-100 text-amber-900 ring-amber-300' },
  }
  const v = map[action]
  return (
    <span
      className={`inline-flex max-w-full items-center rounded-full px-2.5 py-1 text-xs font-semibold ring-1 ring-inset ${v.className}`}
      data-testid={`scheme-action-${action}`}
      data-status={status}
    >
      {v.label}
    </span>
  )
}

/** Poll the farm location once so the filters can start where the farm is. */
function useFarmLocation() {
  const farms = useQuery(() => api.farms(), [])
  const [prefilled, setPrefilled] = useState(false)
  return { farms, prefilled, setPrefilled }
}

/**
 * The **Browse** tab: location + category filters, a result list, and the detail sheet.
 * `selected` is lifted so opening a scheme survives a category change and back.
 */
function BrowseSchemes({
  state,
  setState,
  district,
  setDistrict,
  category,
  setCategory,
  location,
  onOpen,
}: {
  state: string
  setState: (v: string) => void
  district: string
  setDistrict: (v: string) => void
  category: string
  setCategory: (v: SchemeCategoryValue | '') => void
  location: SchemeCoverageType | null
  onOpen: (scheme: Scheme) => void
}) {
  const [notice, setNotice] = useState<string | null>(null)
  const stateDistrictOptions = useMemo(() => {
    if (!location) return { states: [] as string[], districts: [] as string[] }
    const states = location.states.map((s) => s.state)
    const districts =
      state ? (location.states.find((s) => s.state === state)?.districts ?? []) : []
    return { states, districts }
  }, [location, state])

  // The catalog requires a state. Until one is known we do not fire a request.
  const ready = state.trim().length >= 2
  const schemes = useQuery(
    () => (ready ? api.schemes({ state, district: district || undefined, category: category || undefined }) : Promise.resolve(null)),
    [state, district, category],
  )

  function changeState(next: string) {
    setState(next)
    // A district belongs to a state; clear it so we never ask about a mismatch.
    setDistrict('')
    setNotice(null)
  }

  return (
    <div data-testid="schemes-browse">
      <div className="mb-3 grid grid-cols-2 gap-2">
        <Field label="State">
          <Input
            list="scheme-states"
            value={state}
            onChange={(e) => changeState(e.target.value)}
            placeholder="e.g. Maharashtra"
            data-testid="scheme-state"
          />
          <datalist id="scheme-states">
            {stateDistrictOptions.states.map((s) => (
              <option key={s} value={s} />
            ))}
          </datalist>
        </Field>
        <Field label="District">
          <Input
            list="scheme-districts"
            value={district}
            onChange={(e) => {
              setDistrict(e.target.value)
              setNotice(null)
            }}
            placeholder="e.g. Nashik"
            data-testid="scheme-district"
          />
          <datalist id="scheme-districts">
            {stateDistrictOptions.districts.map((d) => (
              <option key={d} value={d} />
            ))}
          </datalist>
        </Field>
      </div>
      <div className="mb-3 flex gap-1 overflow-x-auto pb-1" role="group" aria-label="Scheme category">
        {CATEGORIES.map((c) => (
          <button
            key={c.value || 'all'}
            onClick={() => setCategory(c.value)}
            aria-pressed={category === c.value}
            data-testid={`scheme-category-${c.value || 'all'}`}
            className={`min-h-10 shrink-0 rounded-full px-3 text-sm font-medium ${category === c.value ? 'bg-leaf-600 text-white' : 'bg-white text-stone-700 ring-1 ring-stone-200'
              }`}
          >
            {c.label}
          </button>
        ))}
      </div>

      <p className="mb-2 text-xs text-stone-500" data-testid="scheme-location-note">
        Showing schemes for {state || 'a state'} {district ? `· ${district}` : ''}. National and
        statewide schemes are included when they cover this area.
      </p>

      {notice && (
        <div role="status" className="mb-3 rounded-lg border border-leaf-200 bg-leaf-50 p-3 text-sm text-leaf-900">
          {notice}
        </div>
      )}

      {!ready && (
        <EmptyState
          title="Choose a state"
          description="Pick a state to see the schemes available in your area. You can change the district any time."
        />
      )}
      {ready && schemes.error && <ErrorBanner message={schemes.error.userMessage} onRetry={schemes.reload} />}
      {ready && schemes.loading && !schemes.data && <Loading label="Loading schemes…" />}
      {ready && !schemes.loading && schemes.data && schemes.data.items.length === 0 && (
        <div data-testid="schemes-empty">
          <EmptyState
            title="No schemes found"
            description="There are no published schemes for this area and category yet. Try another district, or choose All categories."
          />
        </div>
      )}

      <ul className="space-y-3">
        {(schemes.data?.items ?? []).map((scheme) => (
          <li key={scheme.id}>
            <SchemeCard
              scheme={scheme}
              onOpen={() => onOpen(scheme)}
              onSaved={(msg, updated) => {
                setNotice(msg)
                schemes.setData((prev) =>
                  prev ? { ...prev, items: prev.items.map((s) => (s.id === updated.id ? updated : s)) } : prev,
                )
              }}
            />
          </li>
        ))}
      </ul>
    </div>
  )
}

function SchemeCard({
  scheme,
  onOpen,
  onSaved,
}: {
  scheme: Scheme
  onOpen: () => void
  onSaved: (message: string, updated: Scheme) => void
}) {
  return (
    <Card>
      <div data-testid="scheme-card" data-scheme-id={scheme.id} data-action={scheme.action}>
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <button className="text-left" onClick={onOpen}>
              <h3 className="text-base font-bold text-stone-900">{scheme.name}</h3>
            </button>
            <p className="mt-0.5 text-xs text-stone-600">
              {CATEGORY_LABEL[scheme.category] ?? scheme.category} ·{' '}
              {scheme.level === 'national' ? 'Nationwide' : `State: ${titleCaseState(scheme.state ?? '')}`}
            </p>
          </div>
          <ActionBadge action={scheme.action} status={scheme.application_status} />
        </div>

        <p className="mt-2 line-clamp-3 text-sm text-stone-700">{scheme.benefit_summary}</p>
        <p className="mt-1 text-xs text-stone-500">Last verified {formatDate(scheme.last_verified_on)}</p>

        <div className="mt-3 flex gap-2">
          <Button variant="secondary" className="flex-1" onClick={onOpen} data-testid="scheme-open">
            View details
          </Button>
          <SaveButton scheme={scheme} onChange={onSaved} />
        </div>
      </div>
    </Card>
  )
}

/** Save / Unsave. Optimistic-free: the server is the source of truth for `saved`. */
function SaveButton({
  scheme,
  onChange,
  fullWidth = false,
}: {
  scheme: Scheme
  onChange: (message: string, updated: Scheme) => void
  fullWidth?: boolean
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const saved = scheme.saved

  async function toggle() {
    if (busy) return
    setBusy(true)
    setError(null)
    try {
      if (saved) {
        await api.unsaveScheme(scheme.id)
        onChange('Removed from saved schemes.', { ...scheme, saved: false })
      } else {
        const updated = await api.saveScheme(scheme.id)
        onChange('Saved. Find it under Saved schemes.', updated)
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : 'Could not update saved schemes.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className={fullWidth ? 'w-full' : 'flex-1'}>
      <Button
        variant={saved ? 'secondary' : 'primary'}
        className={fullWidth ? 'w-full' : 'w-full'}
        disabled={busy}
        onClick={() => void toggle()}
        data-testid={saved ? 'scheme-unsave' : 'scheme-save'}
        aria-pressed={saved}
      >
        {busy ? 'Saving…' : saved ? '★ Saved' : '☆ Save'}
      </Button>
      {error && <p className="mt-1 text-xs font-medium text-red-700">{error}</p>}
    </div>
  )
}

/**
 * One scheme in full: benefit, eligibility, **document checklist**, application status and
 * action, official source, and last verified. This is the detail sheet.
 */
export function SchemeDetail({
  scheme,
  open,
  onClose,
  onChanged,
}: {
  scheme: Scheme | null
  open: boolean
  onClose: () => void
  onChanged: (message: string, updated: Scheme) => void
}) {
  if (!scheme) return null
  return (
    <Sheet open={open} onClose={onClose} title={scheme.name}>
      <div data-testid="scheme-detail" data-scheme-id={scheme.id} data-action={scheme.action}>
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <ActionBadge action={scheme.action} status={scheme.application_status} />
          <span className="text-xs text-stone-600">
            {CATEGORY_LABEL[scheme.category] ?? scheme.category} ·{' '}
            {scheme.level === 'national' ? 'Nationwide' : `State: ${titleCaseState(scheme.state ?? '')}`}
          </span>
        </div>

        <section className="mb-4">
          <h4 className="text-sm font-bold text-stone-900">Benefit</h4>
          <p className="mt-1 text-sm text-stone-700">{scheme.benefit_summary}</p>
        </section>

        <section className="mb-4">
          <h4 className="text-sm font-bold text-stone-900">Who can apply</h4>
          <p className="mt-1 text-sm text-stone-700">{scheme.eligibility_summary}</p>
          {scheme.eligibility_criteria.length > 0 && (
            <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-stone-700">
              {scheme.eligibility_criteria.map((c, i) => (
                <li key={i}>{c}</li>
              ))}
            </ul>
          )}
        </section>

        <section className="mb-4">
          <h4 className="text-sm font-bold text-stone-900">Documents to keep ready</h4>
          {scheme.required_documents.length === 0 ? (
            <p className="mt-1 text-sm text-stone-600">No document list has been published yet.</p>
          ) : (
            <ul className="mt-2 space-y-1" data-testid="scheme-checklist">
              {scheme.required_documents.map((doc, i) => (
                <li key={i} className="flex items-start gap-2 text-sm text-stone-800">
                  <span aria-hidden className="mt-0.5 text-leaf-600">✓</span>
                  <span>{doc}</span>
                </li>
              ))}
            </ul>
          )}
          <p className="mt-2 text-xs text-stone-500">
            Keep these ready before you apply. KRISHIMA does not collect or store them.
          </p>
        </section>

        <section className="mb-4">
          <h4 className="text-sm font-bold text-stone-900">Application</h4>
          <p className="mt-1 text-sm text-stone-700" data-testid="scheme-application-status">
            {applicationStatusLine(scheme.application_status)}
          </p>
          {scheme.application_status === 'open' && scheme.deadline && (
            <p className="mt-1 text-sm font-medium text-amber-900" data-testid="scheme-deadline">
              Deadline: {formatDate(scheme.deadline)} (confirmed by the official source)
            </p>
          )}
          {scheme.action === 'apply_online' && scheme.apply_url && (
            <a href={scheme.apply_url} target="_blank" rel="noopener noreferrer" className="mt-2 block">
              <Button className="w-full" data-testid="scheme-apply-online">
                Apply on official portal ↗
              </Button>
            </a>
          )}
          {scheme.action === 'offline' && scheme.offline_instructions && (
            <div className="mt-2 rounded-lg border border-blue-200 bg-blue-50 p-3 text-sm text-blue-900" data-testid="scheme-offline">
              <p className="font-semibold">How to apply (offline)</p>
              <p className="mt-1">{scheme.offline_instructions}</p>
            </div>
          )}
          {(scheme.action === 'closed' || scheme.action === 'check_source') && (
            <a href={scheme.source_url} target="_blank" rel="noopener noreferrer" className="mt-2 block">
              <Button variant="secondary" className="w-full" data-testid="scheme-check-source">
                Check official source ↗
              </Button>
            </a>
          )}
        </section>

        <section className="mb-4 rounded-lg bg-stone-50 p-3">
          <h4 className="text-sm font-bold text-stone-900">Official source</h4>
          <a
            href={scheme.source_url}
            target="_blank"
            rel="noopener noreferrer"
            className="mt-1 block break-words text-sm font-medium text-leaf-700 underline"
            data-testid="scheme-source-link"
          >
            {scheme.source_name} ↗
          </a>
          <p className="mt-1 text-xs text-stone-600" data-testid="scheme-last-verified">
            Last verified: {formatDate(scheme.last_verified_on)}
          </p>
        </section>

        <SaveButton
          scheme={scheme}
          fullWidth
          onChange={onChanged}
        />
      </div>
    </Sheet>
  )
}

function applicationStatusLine(status: string): string {
  if (status === 'open') return 'Applications are open.'
  if (status === 'closed') return 'Applications are closed for this round.'
  return 'We could not confirm whether applications are open. Check the official source before applying.'
}

/** The **Saved** tab: the farmer's saved schemes, newest first. */
function SavedSchemes({
  onOpen,
  refreshKey,
}: {
  onOpen: (scheme: Scheme) => void
  refreshKey: number
}) {
  const saved = useQuery(() => api.savedSchemes(), [refreshKey])
  return (
    <div data-testid="schemes-saved">
      {saved.error && <ErrorBanner message={saved.error.userMessage} onRetry={saved.reload} />}
      {saved.loading && <Loading label="Loading saved schemes…" />}
      {!saved.loading && saved.data && saved.data.items.length === 0 && (
        <div data-testid="saved-empty">
          <EmptyState
            title="No saved schemes yet"
            description="Save a scheme from Browse and it will be kept here for this account."
          />
        </div>
      )}
      <ul className="space-y-3">
        {(saved.data?.items ?? []).map((row) => (
          <li key={row.scheme.id}>
            <SchemeCard
              scheme={row.scheme}
              onOpen={() => onOpen(row.scheme)}
              onSaved={() => saved.reload()}
            />
          </li>
        ))}
      </ul>
    </div>
  )
}

/**
 * Farmer dashboard → **Government Schemes** group.
 *
 * Two views behind one tab: **Browse** (discover + detail) and **Saved**. The location lives
 * at this level so switching views does not lose it. It is initialised from the farm profile
 * when there is a farm with a readable location, and is always editable.
 */
export function SchemesTab() {
  const [view, setView] = useState<'browse' | 'saved'>('browse')
  const [state, setState] = useState('')
  const [district, setDistrict] = useState('')
  const [category, setCategory] = useState<SchemeCategoryValue | ''>('')
  const [selected, setSelected] = useState<Scheme | null>(null)
  const [savedRefresh, setSavedRefresh] = useState(0)

  const coverage = useQuery(() => api.schemeCoverage(), [])
  const { farms, prefilled, setPrefilled } = useFarmLocation()

  // Prefill from the farm profile once. The farm address is never modified — this only
  // seeds the filter inputs, which the farmer can change freely.
  useEffect(() => {
    if (prefilled || !farms.data || state) return
    setPrefilled(true)
    const farm = farms.data[0]
    if (!farm) return
    if (farm.district) setDistrict(farm.district)
    // Farms store a district but not a state, so pick the state whose scheme covers that
    // district; falling back to the only state if there is exactly one.
    const match = coverage.data?.states.find((s) =>
      s.districts.some((d) => d.toLowerCase() === farm.district.toLowerCase()),
    )
    if (match) setState(titleCaseState(match.state))
    else if (coverage.data?.states.length === 1) setState(titleCaseState(coverage.data.states[0].state))
  }, [prefilled, farms.data, coverage.data, state, setPrefilled])

  const views = [
    { key: 'browse', label: 'Browse schemes' },
    { key: 'saved', label: 'Saved schemes' },
  ] as const

  function notify(message: string, updated: Scheme) {
    setSavedRefresh((n) => n + 1)
    // Keep the open detail in sync with the saved flag.
    setSelected((prev) => (prev && prev.id === updated.id ? updated : prev))
    // A short toast-style line would need a live region; the Saved view reflects it, and the
    // card's own button label changes to "★ Saved". Show nothing extra here.
    void message
  }

  return (
    <div data-testid="schemes-tab">
      <SectionTitle>Government Schemes</SectionTitle>

      <div
        className="mb-3 flex flex-wrap gap-1 rounded-lg bg-stone-200 p-1"
        role="tablist"
        aria-label="Scheme views"
      >
        {views.map((v) => (
          <button
            key={v.key}
            role="tab"
            aria-selected={view === v.key}
            data-testid={`schemes-view-${v.key}`}
            onClick={() => setView(v.key)}
            className={`flex min-h-10 flex-1 items-center justify-center whitespace-nowrap rounded-md px-2 text-sm font-semibold ${view === v.key ? 'bg-white text-leaf-800 shadow-sm' : 'text-stone-700'
              }`}
          >
            {v.label}
          </button>
        ))}
      </div>

      {view === 'browse' ? (
        <BrowseSchemes
          state={state}
          setState={setState}
          district={district}
          setDistrict={setDistrict}
          category={category}
          setCategory={setCategory}
          location={coverage.data}
          onOpen={setSelected}
        />
      ) : (
        <SavedSchemes onOpen={setSelected} refreshKey={savedRefresh} />
      )}

      <SchemeDetail
        scheme={selected}
        open={selected !== null}
        onClose={() => setSelected(null)}
        onChanged={notify}
      />
    </div>
  )
}

function titleCaseState(s: string): string {
  return s.replace(/\b\w/g, (c) => c.toUpperCase())
}
