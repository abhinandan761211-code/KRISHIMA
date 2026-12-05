import { useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../api/client'
import type { ActivePurchase, PurchaseRow } from '../api/types'
import { OrderDetailSheet } from '../components/OrderDetail'
import { PurchaseRequestsPanel } from '../components/PurchaseRequests'
import {
  Button,
  Card,
  EmptyState,
  ErrorBanner,
  Field,
  Input,
  Loading,
  SectionTitle,
  StatusBadge,
} from '../components/ui'
import { formatDate, formatINR, formatKg, formatPricePerKg } from '../lib/format'
import { useQuery } from '../lib/useQuery'

/**
 * **Buyer Workspace** — a mobile-first, English-only hub for a buyer / retailer.
 *
 * Four views, each backed by the verified backend:
 *
 * * **Dashboard** — active purchases, orders needing action, and Recorded Spend.
 * * **Browse crops** — the existing marketplace (filters, direct order, listing offers).
 * * **Requirements & offers** — post a requirement and act on the farmer offers it attracts.
 * * **My purchases** — Active / Completed, opening the shared order detail.
 *
 * Spend is explained in place: it counts **confirmed payments** only, and the date range
 * filters by the **order's request date**, not the payment date.
 */

type Tab = 'dashboard' | 'browse' | 'requirements' | 'purchases'

export function BuyerWorkspacePage() {
  const [tab, setTab] = useState<Tab>('dashboard')
  const [detailId, setDetailId] = useState<number | null>(null)

  const tabs: { key: Tab; label: string }[] = [
    { key: 'dashboard', label: 'Dashboard' },
    { key: 'browse', label: 'Browse crops' },
    { key: 'requirements', label: 'Requirements & offers' },
    { key: 'purchases', label: 'My purchases' },
  ]

  return (
    <div data-testid="buyer-workspace">
      <SectionTitle>Buyer workspace</SectionTitle>

      <div className="mb-4 flex flex-wrap gap-1 rounded-lg bg-stone-200 p-1" role="tablist">
        {tabs.map((t) => (
          <button
            key={t.key}
            role="tab"
            aria-selected={tab === t.key}
            data-testid={`bw-tab-${t.key}`}
            onClick={() => setTab(t.key)}
            className={`flex min-h-11 flex-1 items-center justify-center whitespace-nowrap rounded-md px-2 text-sm font-semibold ${tab === t.key ? 'bg-white text-leaf-800 shadow-sm' : 'text-stone-700'
              }`}
          >
            {t.label}
          </button>
        ))}
      </div>

      {tab === 'dashboard' ? (
        <DashboardTab onOpenOrder={setDetailId} />
      ) : tab === 'browse' ? (
        <BrowseTab />
      ) : tab === 'requirements' ? (
        <RequirementsTab />
      ) : (
        <PurchasesTab onOpenOrder={setDetailId} />
      )}

      <OrderDetailSheet orderId={detailId} onClose={() => setDetailId(null)} />
    </div>
  )
}

// ----------------------------------------------------------------- dashboard

function StatCard({ label, value, hint, testId }: { label: string; value: string; hint?: string; testId?: string }) {
  return (
    <div className="rounded-xl border border-stone-200 bg-white p-3" data-testid={testId}>
      <p className="text-2xl font-extrabold text-stone-900">{value}</p>
      <p className="text-xs font-semibold text-stone-700">{label}</p>
      {hint && <p className="mt-0.5 text-[11px] text-stone-500">{hint}</p>}
    </div>
  )
}

function DashboardTab({ onOpenOrder }: { onOpenOrder: (id: number) => void }) {
  // The date range filters by the ORDER's request date. Empty = all time.
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const [applied, setApplied] = useState<{ from: string; to: string }>({ from: '', to: '' })

  const dash = useQuery(
    () =>
      api.buyerDashboard({
        date_from: applied.from || undefined,
        date_to: applied.to || undefined,
      }),
    [applied.from, applied.to],
  )

  if (dash.error) {
    return <ErrorBanner message={dash.error.userMessage} onRetry={dash.reload} />
  }
  if (dash.loading && !dash.data) return <Loading label="Loading your dashboard…" />

  const data = dash.data
  if (!data) return null
  const spend = data.spend

  return (
    <div data-testid="bw-dashboard">
      <div className="mb-3 grid grid-cols-2 gap-2">
        <StatCard
          label="Active purchases"
          value={String(data.counts.active)}
          hint={`${data.counts.requested} requested · ${data.counts.confirmed} confirmed`}
          testId="bw-active-count"
        />
        <StatCard
          label="Need your action"
          value={String(data.counts.needs_action)}
          hint={data.counts.open_issues ? `${data.counts.open_issues} open issue(s)` : undefined}
          testId="bw-needs-action"
        />
      </div>

      <Card>
        <div className="flex items-start justify-between gap-2">
          <div>
            <p className="text-[11px] font-semibold uppercase tracking-wide text-stone-500">Recorded spend</p>
            <p className="text-2xl font-extrabold text-leaf-800" data-testid="bw-recorded-spend">
              {formatINR(spend.recorded_spend)}
            </p>
          </div>
          <span className="rounded-full bg-stone-100 px-2 py-0.5 text-[11px] font-medium text-stone-700">
            {spend.orders_paid} paid {spend.orders_paid === 1 ? 'order' : 'orders'}
          </span>
        </div>
        <p className="mt-1 text-xs text-stone-600">
          Includes <strong>confirmed payments</strong> only. The date range uses the{' '}
          <strong>order request date</strong>, not the payment date.
        </p>
        {spend.payments_awaiting_farmer_confirmation > 0 && (
          <p className="mt-1 text-[11px] text-amber-800">
            {spend.payments_awaiting_farmer_confirmation} payment(s) sent, awaiting farmer confirmation — not counted yet.
          </p>
        )}
        <p className="mt-1 text-[11px] text-stone-500">
          {spend.date_from || spend.date_to
            ? `Showing orders placed ${spend.date_from ? `from ${spend.date_from} ` : ''}${spend.date_to ? `to ${spend.date_to}` : ''}.`
            : 'Showing all time.'}
        </p>
      </Card>

      <form
        className="mt-3 grid grid-cols-2 gap-2"
        onSubmit={(e) => {
          e.preventDefault()
          setApplied({ from, to })
        }}
      >
        <Field label="From (order date)">
          <Input type="date" value={from} onChange={(e) => setFrom(e.target.value)} data-testid="bw-date-from" />
        </Field>
        <Field label="To (order date)">
          <Input type="date" value={to} onChange={(e) => setTo(e.target.value)} data-testid="bw-date-to" />
        </Field>
        <div className="col-span-2 flex gap-2">
          <Button type="submit" className="min-h-11 flex-1" data-testid="bw-apply-dates">
            Apply dates
          </Button>
          {(applied.from || applied.to) && (
            <Button
              type="button"
              variant="secondary"
              onClick={() => {
                setFrom('')
                setTo('')
                setApplied({ from: '', to: '' })
              }}
            >
              Clear
            </Button>
          )}
        </div>
      </form>

      <div className="mt-5">
        <div className="mb-2 flex items-center justify-between gap-2">
          <h3 className="text-sm font-bold text-stone-900">Active purchases</h3>
          <span className="rounded-full bg-amber-100 px-2 py-0.5 text-xs font-bold text-amber-900">
            {data.active_purchases.length}
          </span>
        </div>
        {data.active_purchases.length === 0 ? (
          <EmptyState
            title="No active purchases"
            description="Order directly from a listing, or post a requirement and accept a farmer's offer."
            action={
              <Link to="/market">
                <Button>Browse crops</Button>
              </Link>
            }
          />
        ) : (
          <ul className="space-y-3">
            {data.active_purchases.map((p: ActivePurchase) => (
              <li key={p.order_id}>
                <button className="w-full text-left" onClick={() => onOpenOrder(p.order_id)} data-testid="bw-active-row">
                  <Card className="hover:border-leaf-300">
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <p className="text-sm font-bold capitalize text-stone-900">
                          {p.crop} · {formatKg(p.quantity_kg)}
                        </p>
                        <p className="text-xs text-stone-600">
                          #{p.order_id} · {formatPricePerKg(p.price_per_kg)} · {formatINR(p.total_amount)}
                        </p>
                      </div>
                      <StatusBadge status={p.shipment_status ?? p.status} kind={p.shipment_status ? 'shipment' : 'order'} />
                    </div>
                    <div className="mt-2 flex flex-wrap gap-2 text-[11px]">
                      <span className="rounded-full bg-stone-100 px-2 py-0.5 font-medium text-stone-700">
                        Payment: {p.payment_status}
                      </span>
                      <span className="rounded-full bg-leaf-50 px-2 py-0.5 font-medium text-leaf-800" data-testid="bw-next-action">
                        {p.next_action}
                      </span>
                    </div>
                  </Card>
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  )
}

// ----------------------------------------------------------------- browse

function BrowseTab() {
  return (
    <div data-testid="bw-browse">
      <p className="mb-3 text-sm text-stone-600">
        Search active listings, compare price per kg, and order directly or send an offer.
      </p>
      <Link to="/market">
        <Button className="min-h-12 w-full" data-testid="bw-open-market">
          Open crop marketplace
        </Button>
      </Link>
      <p className="mt-2 text-xs text-stone-500">
        The marketplace keeps both flows: <strong>Request</strong> (direct order at the listed price) and{' '}
        <strong>Make an offer</strong> (a price you propose; the farmer can counter or accept).
      </p>
    </div>
  )
}

// ----------------------------------------------------------------- requirements

function RequirementsTab() {
  return (
    <div data-testid="bw-requirements">
      <p className="mb-3 text-sm text-stone-600">
        Post what you need; farmers send offers. Accept an offer to create the purchase — it then
        appears under <strong>My purchases</strong>. Offers you send on listings live in the
        marketplace, separate from these.
      </p>
      <PurchaseRequestsPanel mode="manage" />
    </div>
  )
}

// ----------------------------------------------------------------- purchases

function PurchasesTab({ onOpenOrder }: { onOpenOrder: (id: number) => void }) {
  const [state, setState] = useState<'active' | 'completed'>('active')
  const list = useQuery(() => api.buyerPurchases({ state, limit: 50 }), [state])

  return (
    <div data-testid="bw-purchases">
      <div className="mb-3 grid grid-cols-2 gap-1 rounded-lg bg-stone-200 p-1">
        {(['active', 'completed'] as const).map((s) => (
          <button
            key={s}
            onClick={() => setState(s)}
            aria-pressed={state === s}
            data-testid={`bw-purchases-${s}`}
            className={`min-h-10 rounded-md text-sm font-semibold ${state === s ? 'bg-white text-leaf-800 shadow-sm' : 'text-stone-600'
              }`}
          >
            {s === 'active' ? 'Active' : 'Completed'}
          </button>
        ))}
      </div>

      {list.error && <ErrorBanner message={list.error.userMessage} onRetry={list.reload} />}
      {list.loading && !list.data && <Loading label="Loading your purchases…" />}

      {!list.loading && list.data && list.data.items.length === 0 && (
        <div data-testid="bw-purchases-empty">
          <EmptyState
            title={state === 'active' ? 'No active purchases' : 'No completed purchases yet'}
            description={
              state === 'active'
                ? 'Orders you place or accept appear here while in progress.'
                : 'Delivered and closed purchases will be listed here.'
            }
          />
        </div>
      )}

      <ul className="space-y-3">
        {(list.data?.items ?? []).map((p: PurchaseRow) => (
          <li key={p.order_id}>
            <button className="w-full text-left" onClick={() => onOpenOrder(p.order_id)} data-testid="bw-purchase-row">
              <Card className="hover:border-leaf-300">
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <p className="text-sm font-bold capitalize text-stone-900">
                      {p.crop} · {formatKg(p.quantity_kg)}
                    </p>
                    <p className="text-xs text-stone-600">
                      #{p.order_id} · {formatPricePerKg(p.price_per_kg)} · {formatINR(p.total_amount)}
                    </p>
                    <p className="text-[11px] text-stone-500">Ordered {formatDate(p.requested_at.slice(0, 10))}</p>
                  </div>
                  <div className="flex shrink-0 flex-col items-end gap-1">
                    <StatusBadge status={p.shipment_status ?? p.status} kind={p.shipment_status ? 'shipment' : 'order'} />
                    {p.open_issues > 0 && (
                      <span className="rounded-full bg-amber-100 px-2 py-0.5 text-[11px] font-bold text-amber-900">
                        {p.open_issues} issue(s)
                      </span>
                    )}
                  </div>
                </div>
                <div className="mt-2 flex flex-wrap gap-2 text-[11px]">
                  <span className="rounded-full bg-stone-100 px-2 py-0.5 font-medium text-stone-700">
                    Payment: {p.payment_status}
                  </span>
                  {p.receipt_confirmed_at && (
                    <span className="rounded-full bg-leaf-50 px-2 py-0.5 font-medium text-leaf-800">
                      Receipt confirmed
                    </span>
                  )}
                  <span className="rounded-full bg-stone-50 px-2 py-0.5 font-medium text-stone-600">{p.next_action}</span>
                </div>
              </Card>
            </button>
          </li>
        ))}
      </ul>
    </div>
  )
}


