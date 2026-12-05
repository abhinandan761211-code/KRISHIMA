import { useState } from 'react'
import { api, ApiError } from '../api/client'
import type { FinanceEntry, FinanceKind } from '../api/types'
import { Button, Card, EmptyState, ErrorBanner, Field, Input, Loading, Select, Sheet } from './ui'
import { formatDate, formatDateTime, formatINR, formatKg, indiaMonthRange, todayLocal } from '../lib/format'
import { useQuery } from '../lib/useQuery'

/**
 * Farmer workspace: **Farm Finance** (Phase 17). All text is English.
 *
 * * Income and expense entries per farm: date, category, amount (INR), optional note.
 * * **Totals are computed by the server** for the filtered range — the client never adds
 *   money, so the figures above the list always match the entries in it.
 * * Defaults to the **current month in India time**, and can be filtered by farm and by an
 *   explicit date range.
 */

const KIND_LABEL: Record<FinanceKind, string> = { income: 'Income', expense: 'Expense' }

export function FinanceTab() {
  const month = indiaMonthRange()
  const farms = useQuery(() => api.farms(), [])
  const categories = useQuery(() => api.financeCategories(), [])

  const [farmId, setFarmId] = useState<string>('')
  const [start, setStart] = useState(month.start)
  const [end, setEnd] = useState(month.end)
  const [editing, setEditing] = useState<FinanceEntry | 'new' | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const page = useQuery(
    () => api.finance({ farm_id: farmId ? Number(farmId) : undefined, start_date: start, end_date: end }),
    [farmId, start, end],
  )
  // Read-only confirmed crop payments share the same farm + date filters.
  const confirmed = useQuery(
    () =>
      api.confirmedPayments({
        farm_id: farmId ? Number(farmId) : undefined,
        start_date: start,
        end_date: end,
      }),
    [farmId, start, end],
  )

  const items = page.data?.items ?? []
  const totals = page.data?.totals

  function resetToMonth() {
    const m = indiaMonthRange()
    setStart(m.start)
    setEnd(m.end)
  }

  async function remove(entry: FinanceEntry) {
    if (!window.confirm(`Delete this ${KIND_LABEL[entry.kind].toLowerCase()} of ${formatINR(entry.amount)}?`)) return
    try {
      await api.deleteFinanceEntry(entry.id)
      setNotice('Entry deleted.')
      page.reload()
    } catch (err) {
      setNotice(err instanceof ApiError ? err.userMessage : 'Could not delete the entry.')
    }
  }

  return (
    <div data-testid="finance-tab">
      <div className="mb-3 flex items-center justify-between gap-2">
        <h3 className="text-base font-bold text-stone-900">Farm finance</h3>
        <Button
          className="min-h-11"
          data-testid="add-entry"
          disabled={(farms.data ?? []).length === 0}
          onClick={() => setEditing('new')}
        >
          Add entry
        </Button>
      </div>

      {/* Totals: three numbers a farmer reads first. */}
      <Card className="mb-3">
        <p className="text-[11px] uppercase tracking-wide text-stone-500">
          {page.data ? `${formatDate(page.data.start_date)} – ${formatDate(page.data.end_date)}` : 'This month'}
        </p>
        <div className="mt-2 grid grid-cols-3 gap-2 text-center">
          <div className="rounded-lg bg-leaf-50 p-2">
            <p className="text-[11px] font-semibold text-leaf-800">Income</p>
            <p className="text-base font-extrabold text-leaf-900" data-testid="total-income">
              {totals ? formatINR(totals.income) : '…'}
            </p>
          </div>
          <div className="rounded-lg bg-red-50 p-2">
            <p className="text-[11px] font-semibold text-red-800">Expenses</p>
            <p className="text-base font-extrabold text-red-900" data-testid="total-expense">
              {totals ? formatINR(totals.expense) : '…'}
            </p>
          </div>
          <div className="rounded-lg bg-stone-100 p-2">
            <p className="text-[11px] font-semibold text-stone-700">Net</p>
            <p className="text-base font-extrabold text-stone-900" data-testid="total-net">
              {totals ? formatINR(totals.net) : '…'}
            </p>
          </div>
        </div>
      </Card>

      {/* Filters: farm + date range, applied by the server. */}
      <div className="mb-3 space-y-2">
        <Field label="Farm">
          <Select value={farmId} onChange={(e) => setFarmId(e.target.value)} data-testid="finance-farm-filter">
            <option value="">All farms</option>
            {(farms.data ?? []).map((f) => (
              <option key={f.id} value={f.id}>
                {f.name}
              </option>
            ))}
          </Select>
        </Field>
        <div className="grid grid-cols-2 gap-2">
          <Field label="From">
            <Input
              type="date"
              max={end}
              value={start}
              onChange={(e) => setStart(e.target.value)}
              data-testid="finance-start"
            />
          </Field>
          <Field label="To">
            <Input
              type="date"
              min={start}
              value={end}
              onChange={(e) => setEnd(e.target.value)}
              data-testid="finance-end"
            />
          </Field>
        </div>
        <Button variant="ghost" className="min-h-10 px-2 text-xs" data-testid="finance-this-month" onClick={resetToMonth}>
          This month
        </Button>
      </div>

      {notice && (
        <div role="status" className="mb-3 rounded-lg border border-leaf-200 bg-leaf-50 p-3 text-sm text-leaf-900">
          {notice}
        </div>
      )}
      {page.error && <ErrorBanner message={page.error.userMessage} onRetry={page.reload} />}
      {page.loading && !page.data && <Loading label="Loading finance…" />}

      {!page.loading && page.data && items.length === 0 && (
        <div data-testid="finance-empty">
          <EmptyState
            title="No entries in this period"
            description="Record income and expenses to see your cash flow."
            action={
              (farms.data ?? []).length > 0 ? (
                <Button data-testid="add-first-entry" onClick={() => setEditing('new')}>
                  Add entry
                </Button>
              ) : undefined
            }
          />
        </div>
      )}

      <ul className="space-y-2">
        {items.map((e) => (
          <li key={e.id}>
            <Card>
              <div data-testid="finance-row" data-entry-id={e.id} data-kind={e.kind}>
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <p className="truncate text-sm font-semibold text-stone-900">
                      {e.category_label ?? e.category.replace(/_/g, ' ')}
                    </p>
                    <p className="text-xs text-stone-600">
                      {formatDate(e.entry_date)} · {e.farm_name ?? 'Farm'}
                    </p>
                    {e.note && <p className="mt-0.5 text-xs text-stone-500">{e.note}</p>}
                  </div>
                  <p
                    className={`shrink-0 text-sm font-bold ${e.kind === 'income' ? 'text-leaf-800' : 'text-red-700'}`}
                    data-testid="entry-amount"
                  >
                    {e.kind === 'income' ? '+' : '−'}
                    {formatINR(e.amount)}
                  </p>
                </div>
                <div className="mt-2 flex gap-2">
                  <Button
                    variant="secondary"
                    className="min-h-10 flex-1 px-3 text-xs"
                    data-testid="edit-entry"
                    onClick={() => setEditing(e)}
                  >
                    Edit
                  </Button>
                  <Button
                    variant="ghost"
                    className="min-h-10 flex-1 px-3 text-xs"
                    data-testid="delete-entry"
                    onClick={() => void remove(e)}
                  >
                    Delete
                  </Button>
                </div>
              </div>
            </Card>
          </li>
        ))}
      </ul>

      <ConfirmedPaymentsSection query={confirmed} />

      <EntryForm
        key={editing === 'new' ? 'new' : (editing?.id ?? 'closed')}
        entry={editing === 'new' ? null : editing}
        farms={farms.data ?? []}
        categories={categories.data ?? { income: [], expense: [] }}
        defaultFarmId={farmId || String((farms.data ?? [])[0]?.id ?? '')}
        open={editing !== null}
        onClose={() => setEditing(null)}
        onSaved={(msg) => {
          setEditing(null)
          setNotice(msg)
          page.reload()
        }}
      />
    </div>
  )
}

/**
 * Read-only **Confirmed crop payments** (Phase 18).
 *
 * One row per crop order whose payment the farmer confirmed, over the same farm and date
 * filters as the entries above. The confirmed crop revenue is shown **separately** from
 * recorded cash flow, because a farmer's manual "crop sale" entry must not be added to a
 * sale the platform already recorded. The delivery charge is shown per row but is never
 * part of crop revenue.
 */
function ConfirmedPaymentsSection({
  query,
}: {
  query: ReturnType<typeof useQuery<import('../api/types').ConfirmedPaymentsPageType>>
}) {
  const data = query.data
  return (
    <section className="mt-6 border-t border-stone-200 pt-4" data-testid="confirmed-payments">
      <div className="mb-2">
        <h4 className="text-sm font-bold text-stone-900">Confirmed crop payments</h4>
        <p className="text-[11px] text-stone-500">
          Read-only, from orders where you confirmed payment. Kept separate from the recorded
          cash flow above so a sale is never counted twice. Delivery charges are shown but not
          counted as crop revenue.
        </p>
      </div>

      <Card className="mb-2">
        <p className="text-[11px] uppercase tracking-wide text-stone-500">Confirmed crop revenue</p>
        <p className="text-2xl font-extrabold text-leaf-800" data-testid="confirmed-revenue">
          {data ? formatINR(data.confirmed_crop_revenue) : '…'}
        </p>
        <p className="mt-0.5 text-xs text-stone-600" data-testid="confirmed-count">
          {data ? `${data.entry_count} confirmed sale${data.entry_count === 1 ? '' : 's'}` : 'Loading…'}
          {data && Number(data.confirmed_delivery_total) > 0
            ? ` · delivery charges ${formatINR(data.confirmed_delivery_total)} (not crop revenue)`
            : ''}
        </p>
      </Card>

      {query.error && <ErrorBanner message={query.error.userMessage} onRetry={query.reload} />}
      {query.loading && !data && <Loading label="Loading confirmed payments…" />}
      {!query.loading && data && data.items.length === 0 && (
        <p className="text-xs text-stone-500" data-testid="confirmed-empty">
          No confirmed payments in this period.
        </p>
      )}

      <ul className="space-y-2">
        {(data?.items ?? []).map((row) => (
          <li key={row.order_id}>
            <Card>
              <div
                data-testid="confirmed-row"
                data-order-id={row.order_id}
                data-farm-linked={row.farm_linked ? 'yes' : 'no'}
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <p className="truncate text-sm font-semibold capitalize text-stone-900">
                      {row.crop} · {formatKg(row.quantity_kg)}
                    </p>
                    <p className="text-xs text-stone-600">
                      #{row.order_id} · {row.farm_name}
                    </p>
                    <p className="text-[11px] text-stone-500">
                      Confirmed {formatDateTime(row.confirmed_at)} IST
                    </p>
                  </div>
                  <div className="shrink-0 text-right">
                    <p className="text-[11px] uppercase tracking-wide text-stone-500">Crop</p>
                    <p className="text-sm font-bold text-leaf-800" data-testid="confirmed-crop-amount">
                      {formatINR(row.crop_amount)}
                    </p>
                  </div>
                </div>
                <p className="mt-1 text-xs text-stone-600" data-testid="confirmed-delivery">
                  Delivery charge{' '}
                  {row.delivery_charge === null || row.delivery_charge === undefined
                    ? 'not recorded'
                    : formatINR(row.delivery_charge)}
                  {row.delivery_charge ? ' · not counted as crop revenue' : ''}
                </p>
              </div>
            </Card>
          </li>
        ))}
      </ul>
    </section>
  )
}

function EntryForm({
  entry,
  farms,
  categories,
  defaultFarmId,
  open,
  onClose,
  onSaved,
}: {
  entry: FinanceEntry | null
  farms: { id: number; name: string }[]
  categories: Record<string, string[]>
  defaultFarmId: string
  open: boolean
  onClose: () => void
  onSaved: (message: string) => void
}) {
  const [farmId, setFarmId] = useState(entry ? String(entry.farm_id) : defaultFarmId)
  const [kind, setKind] = useState<FinanceKind>(entry?.kind ?? 'expense')
  const [category, setCategory] = useState(entry?.category ?? 'seeds')
  const [amount, setAmount] = useState(entry ? entry.amount : '')
  const [entryDate, setEntryDate] = useState(entry?.entry_date ?? todayLocal())
  const [note, setNote] = useState(entry?.note ?? '')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const options = categories[kind] ?? []

  function switchKind(next: FinanceKind) {
    setKind(next)
    const list = categories[next] ?? []
    // Keep the picked category only if it belongs to the new kind.
    if (!list.includes(category)) setCategory(list[0] ?? 'other')
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    if (busy) return
    const value = Number(amount)
    if (!Number.isFinite(value) || value <= 0) {
      setError('Enter an amount greater than zero.')
      return
    }
    setBusy(true)
    setError(null)
    try {
      const body = {
        entry_date: entryDate,
        kind,
        category,
        amount,
        note: note.trim() || null,
      }
      if (entry) await api.updateFinanceEntry(entry.id, body)
      else await api.addFinanceEntry(Number(farmId), body)
      onSaved(entry ? 'Entry updated.' : 'Entry added.')
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : 'Could not save the entry. Try again.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Sheet open={open} onClose={onClose} title={entry ? 'Edit entry' : 'Add income or expense'}>
      <form onSubmit={submit} className="space-y-3" data-testid="finance-form">
        {error && <ErrorBanner message={error} onDismiss={() => setError(null)} />}

        <div className="grid grid-cols-2 gap-2">
          <Field label="Type">
            <Select value={kind} onChange={(e) => switchKind(e.target.value as FinanceKind)} data-testid="entry-kind">
              <option value="expense">Expense</option>
              <option value="income">Income</option>
            </Select>
          </Field>
          <Field label="Amount (₹)">
            <Input
              required
              type="number"
              inputMode="decimal"
              min="0.01"
              step="0.01"
              value={amount}
              onChange={(e) => setAmount(e.target.value)}
              placeholder="2000.00"
              data-testid="entry-amount-input"
            />
          </Field>
        </div>

        <Field label="Category">
          <Select value={category} onChange={(e) => setCategory(e.target.value)} data-testid="entry-category">
            {options.map((c) => (
              <option key={c} value={c}>
                {c.replace(/_/g, ' ').replace(/^\w/, (ch) => ch.toUpperCase())}
              </option>
            ))}
          </Select>
        </Field>

        {!entry && (
          <Field label="Farm">
            <Select value={farmId} onChange={(e) => setFarmId(e.target.value)} data-testid="entry-farm">
              {farms.map((f) => (
                <option key={f.id} value={f.id}>
                  {f.name}
                </option>
              ))}
            </Select>
          </Field>
        )}

        <Field label="Date">
          <Input
            required
            type="date"
            value={entryDate}
            onChange={(e) => setEntryDate(e.target.value)}
            data-testid="entry-date"
          />
        </Field>

        <Field label="Note (optional)">
          <Input
            maxLength={500}
            value={note}
            onChange={(e) => setNote(e.target.value)}
            placeholder="Urea 2 bags"
            data-testid="entry-note"
          />
        </Field>

        <Button type="submit" className="min-h-12 w-full" disabled={busy} data-testid="entry-save">
          {busy ? 'Saving…' : entry ? 'Save changes' : 'Add entry'}
        </Button>
      </form>
    </Sheet>
  )
}
