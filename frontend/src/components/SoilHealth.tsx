import { useRef, useState } from 'react'
import { api, ApiError, uploadSoilReport } from '../api/client'
import type { Farm, SoilTest } from '../api/types'
import { Button, Card, ErrorBanner, Field, Input, Loading, Sheet } from './ui'
import { formatDate, todayLocal } from '../lib/format'
import { useQuery } from '../lib/useQuery'

/**
 * Soil Health Records on the My Farms screen (Phase 16). All text is English.
 *
 * A farmer keeps one or more lab soil tests per farm (a Soil Health Card each season).
 * The **latest** test is shown inline; older results open from a list. Every measurement
 * is optional, so a partial report (pH only, or just notes) is accepted, and nutrient
 * values display exactly the unit printed on the report.
 */

const SAMPLE_LIMIT = 1000

/**
 * A stored decimal string with its trailing zeros removed (`"280.0000"` → `"280"`,
 * `"24.5000"` → `"24.5"`). Storage keeps 4 decimals; the display should not show them.
 */
function formatReading(value: string): string {
  const n = Number(value)
  if (!Number.isFinite(n)) return value
  return n.toLocaleString('en-IN', { maximumFractionDigits: 4 })
}

export function SoilHealthSection({ farm }: { farm: Farm }) {
  const tests = useQuery(() => api.farmSoilTests(farm.id), [farm.id])
  const [adding, setAdding] = useState(false)
  const [showAll, setShowAll] = useState(false)

  const items = tests.data?.items ?? []
  const latest = items[0] ?? null
  const older = items.slice(1)

  return (
    <section className="mt-3 border-t border-stone-200 pt-3" data-testid="soil-section" data-farm-id={farm.id}>
      <div className="mb-2 flex items-center justify-between gap-2">
        <h5 className="text-sm font-bold text-stone-900">Soil health</h5>
        <Button
          variant="secondary"
          className="min-h-10 px-3 text-xs"
          data-testid="add-soil-test"
          onClick={() => setAdding(true)}
        >
          Add soil test
        </Button>
      </div>

      {tests.error && <ErrorBanner message={tests.error.userMessage} onRetry={tests.reload} />}
      {tests.loading && !tests.data && <Loading label="Loading soil tests…" />}

      {!tests.loading && tests.data && items.length === 0 && (
        <p className="text-xs text-stone-500" data-testid="soil-empty">
          No soil test recorded for this farm yet.
        </p>
      )}

      {latest && (
        <div data-testid="soil-latest" data-latest-id={latest.id}>
          <SoilTestCard test={latest} label="Latest test" />
        </div>
      )}

      {older.length > 0 && (
        <div className="mt-2">
          <Button
            variant="ghost"
            className="min-h-10 px-2 text-xs"
            data-testid="toggle-older-soil"
            aria-expanded={showAll}
            onClick={() => setShowAll((v) => !v)}
          >
            {showAll ? 'Hide older results' : `Show older results (${older.length})`}
          </Button>
          {showAll && (
            <ul className="mt-2 space-y-2" data-testid="soil-older-list">
              {older.map((t) => (
                <li key={t.id}>
                  <SoilTestCard test={t} label={`Test ${formatDate(t.sample_date)}`} />
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      <SoilTestForm
        key={adding ? `add-${farm.id}` : 'closed'}
        farm={farm}
        open={adding}
        onClose={() => setAdding(false)}
        onSaved={() => {
          setAdding(false)
          tests.reload()
        }}
      />
    </section>
  )
}

/** One result. A missing measurement shows an em dash rather than a misleading zero. */
function SoilTestCard({ test, label }: { test: SoilTest; label: string }) {
  const nutrients = [
    { key: 'N', value: test.nitrogen, unit: test.nitrogen_unit },
    { key: 'P', value: test.phosphorus, unit: test.phosphorus_unit },
    { key: 'K', value: test.potassium, unit: test.potassium_unit },
  ]

  return (
    <Card>
      <div data-testid="soil-row" data-test-id={test.id} data-sample-date={test.sample_date}>
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <p className="text-xs font-semibold uppercase tracking-wide text-leaf-800">{label}</p>
            <p className="text-sm font-semibold text-stone-900">Sample {formatDate(test.sample_date)}</p>
            <p className="text-xs text-stone-600">
              {test.lab_name ?? 'Lab not stated'}
              {test.reference ? ` · ${test.reference}` : ''}
            </p>
          </div>
          <div className="shrink-0 text-right">
            <p className="text-[11px] uppercase tracking-wide text-stone-500">pH</p>
            <p className="text-lg font-bold text-stone-900" data-testid="soil-ph">
              {test.ph == null ? '—' : formatReading(test.ph)}
            </p>
          </div>
        </div>

        <dl className="mt-2 grid grid-cols-3 gap-2 text-center" data-testid="soil-nutrients">
          {nutrients.map((n) => (
            <div key={n.key} className="min-w-0 rounded-lg bg-stone-50 p-2">
              <dt className="text-[11px] font-semibold text-stone-500">{n.key}</dt>
              <dd className="text-sm font-semibold text-stone-900">
                {n.value == null ? (
                  '—'
                ) : (
                  <>
                    <span className="block">{formatReading(n.value)}</span>
                    {n.unit ? (
                      <span className="block truncate text-[11px] font-normal text-stone-600">
                        {n.unit}
                      </span>
                    ) : null}
                  </>
                )}
              </dd>
            </div>
          ))}
        </dl>

        {test.notes && <p className="mt-2 text-xs text-stone-600">{test.notes}</p>}
        <ReportActions test={test} />
      </div>
    </Card>
  )
}

/** Max report size the API accepts; checked here so the farmer is told before uploading. */
const MAX_REPORT_BYTES = 8 * 1024 * 1024
const REPORT_TYPES = ['application/pdf', 'image/jpeg', 'image/png']

/**
 * Attach report / Open report for one soil test.
 *
 * The file goes straight to the private bucket with a server-issued signed URL; the API
 * verifies size and format before attaching it. Progress is shown during the PUT, and a
 * failed attempt leaves a clear retry action (the message says the file was not attached).
 */
function ReportActions({ test }: { test: SoilTest }) {
  const [busy, setBusy] = useState(false)
  const [progress, setProgress] = useState<number | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [attached, setAttached] = useState(test.has_attachment ?? false)
  const inputRef = useRef<HTMLInputElement>(null)

  function reset() {
    setBusy(false)
    setProgress(null)
    if (inputRef.current) inputRef.current.value = ''
  }

  async function upload(file: File) {
    setError(null)
    if (!REPORT_TYPES.includes(file.type)) {
      setError('Choose a PDF, JPEG or PNG file.')
      reset()
      return
    }
    if (file.size > MAX_REPORT_BYTES) {
      setError('That file is larger than 8 MB. Compress the report or take a clearer photo.')
      reset()
      return
    }
    setBusy(true)
    setProgress(0)
    try {
      const ticket = await api.soilReportUploadUrl(test.id, file.type)
      await uploadSoilReport(ticket.upload_url, file, ticket.mime_type, setProgress)
      setProgress(100)
      await api.attachSoilReport(test.id, ticket.storage_path)
      setAttached(true)
      setError(null)
    } catch (err) {
      // The file did not attach, so retrying re-uploads from the start.
      setError(
        err instanceof ApiError
          ? `${err.userMessage} The report was not attached — tap Attach report to try again.`
          : 'The report was not attached — tap Attach report to try again.',
      )
    } finally {
      reset()
    }
  }

  async function open() {
    setError(null)
    setBusy(true)
    try {
      const link = await api.soilReportLink(test.id)
      window.open(link.url, '_blank', 'noopener,noreferrer')
    } catch (err) {
      setError(
        err instanceof ApiError
          ? `${err.userMessage} The report could not be opened — tap Open report to try again.`
          : 'The report could not be opened — tap Open report to try again.',
      )
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="mt-2 border-t border-stone-100 pt-2">
      <input
        ref={inputRef}
        type="file"
        accept="application/pdf,image/jpeg,image/png"
        className="hidden"
        data-testid="soil-report-file"
        onChange={(e) => {
          const f = e.target.files?.[0]
          if (f) void upload(f)
        }}
      />

      {progress !== null && (
        <div className="mb-2" role="status" aria-live="polite" data-testid="soil-report-progress">
          <div className="h-2 w-full overflow-hidden rounded-full bg-stone-200">
            <div className="h-full rounded-full bg-leaf-500 transition-all" style={{ width: `${progress}%` }} />
          </div>
          <p className="mt-1 text-[11px] text-stone-600">
            {progress < 100 ? `Uploading report… ${progress}%` : 'Uploading complete, verifying…'}
          </p>
        </div>
      )}

      <div className="flex gap-2">
        <Button
          variant="secondary"
          className="min-h-10 flex-1 px-3 text-xs"
          data-testid="attach-report"
          disabled={busy}
          onClick={() => inputRef.current?.click()}
        >
          {attached ? 'Replace report' : 'Attach report'}
        </Button>
        <Button
          variant="ghost"
          className="min-h-10 flex-1 px-3 text-xs"
          data-testid="open-report"
          disabled={busy || !attached}
          onClick={() => void open()}
        >
          Open report
        </Button>
      </div>

      {error && (
        <p role="alert" className="mt-2 rounded-lg bg-red-50 p-2 text-xs text-red-900" data-testid="soil-report-error">
          {error}
        </p>
      )}
    </div>
  )
}

function SoilTestForm({
  farm,
  open,
  onClose,
  onSaved,
}: {
  farm: Farm
  open: boolean
  onClose: () => void
  onSaved: () => void
}) {
  const [sampleDate, setSampleDate] = useState(todayLocal())
  const [labName, setLabName] = useState('')
  const [reference, setReference] = useState('')
  const [ph, setPh] = useState('')
  const [nitrogen, setNitrogen] = useState('')
  const [nitrogenUnit, setNitrogenUnit] = useState('kg/ha')
  const [phosphorus, setPhosphorus] = useState('')
  const [phosphorusUnit, setPhosphorusUnit] = useState('kg/ha')
  const [potassium, setPotassium] = useState('')
  const [potassiumUnit, setPotassiumUnit] = useState('kg/ha')
  const [notes, setNotes] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const blank = (v: string) => v.trim() === ''

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    if (busy) return
    setBusy(true)
    setError(null)
    try {
      // Only send what the report actually has: a partial report is valid.
      await api.addSoilTest({
        farm_id: farm.id,
        sample_date: sampleDate,
        lab_name: blank(labName) ? null : labName.trim(),
        reference: blank(reference) ? null : reference.trim(),
        ph: blank(ph) ? null : ph,
        nitrogen: blank(nitrogen) ? null : nitrogen,
        nitrogen_unit: blank(nitrogen) ? null : nitrogenUnit,
        phosphorus: blank(phosphorus) ? null : phosphorus,
        phosphorus_unit: blank(phosphorus) ? null : phosphorusUnit,
        potassium: blank(potassium) ? null : potassium,
        potassium_unit: blank(potassium) ? null : potassiumUnit,
        notes: blank(notes) ? null : notes.trim(),
      })
      onSaved()
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : 'Could not save the soil test. Try again.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Sheet open={open} onClose={onClose} title={`Add soil test · ${farm.name}`}>
      <form onSubmit={submit} className="space-y-3" data-testid="soil-form">
        {error && <ErrorBanner message={error} onDismiss={() => setError(null)} />}
        <p className="rounded-lg bg-stone-50 p-2 text-xs text-stone-600">
          Fill in what your report has — you can leave anything blank.
        </p>

        <div className="grid grid-cols-2 gap-2">
          <Field label="Sample date">
            <Input
              required
              type="date"
              max={todayLocal()}
              value={sampleDate}
              onChange={(e) => setSampleDate(e.target.value)}
              data-testid="soil-sample-date"
            />
          </Field>
          <Field label="pH">
            <Input
              type="number"
              inputMode="decimal"
              min="0"
              max="14"
              step="0.01"
              value={ph}
              onChange={(e) => setPh(e.target.value)}
              placeholder="e.g. 6.8"
              data-testid="soil-ph-input"
            />
          </Field>
        </div>

        <Field label="Lab name (optional)">
          <Input
            maxLength={160}
            value={labName}
            onChange={(e) => setLabName(e.target.value)}
            placeholder="Nashik Soil Lab"
            data-testid="soil-lab"
          />
        </Field>
        <Field label="Soil Health Card / report reference (optional)">
          <Input
            maxLength={120}
            value={reference}
            onChange={(e) => setReference(e.target.value)}
            placeholder="SHC-2026-0042"
            data-testid="soil-ref"
          />
        </Field>

        {[
          { key: 'nitrogen', label: 'Nitrogen (N)', value: nitrogen, set: setNitrogen, unit: nitrogenUnit, setUnit: setNitrogenUnit },
          { key: 'phosphorus', label: 'Phosphorus (P)', value: phosphorus, set: setPhosphorus, unit: phosphorusUnit, setUnit: setPhosphorusUnit },
          { key: 'potassium', label: 'Potassium (K)', value: potassium, set: setPotassium, unit: potassiumUnit, setUnit: setPotassiumUnit },
        ].map((n) => (
          <div key={n.key} className="grid grid-cols-[1fr_6.5rem] gap-2">
            <Field label={`${n.label} (optional)`}>
              <Input
                type="number"
                inputMode="decimal"
                min="0"
                step="0.0001"
                value={n.value}
                onChange={(e) => n.set(e.target.value)}
                data-testid={`soil-${n.key}`}
              />
            </Field>
            <Field label="Unit on report">
              <Input
                maxLength={24}
                value={n.unit}
                onChange={(e) => n.setUnit(e.target.value)}
                disabled={n.value.trim() === ''}
                data-testid={`soil-${n.key}-unit`}
              />
            </Field>
          </div>
        ))}

        <Field label="Notes (optional)" hint="Shown with the result.">
          <textarea
            maxLength={SAMPLE_LIMIT}
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
            placeholder="Slightly acidic, add lime before sowing"
            className="block min-h-20 w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-base text-stone-900 shadow-sm focus:border-leaf-500 focus:outline-none focus:ring-2 focus:ring-leaf-300"
            data-testid="soil-notes"
          />
        </Field>

        <Button type="submit" className="min-h-12 w-full" disabled={busy} data-testid="soil-save">
          {busy ? 'Saving…' : 'Save soil test'}
        </Button>
      </form>
    </Sheet>
  )
}
