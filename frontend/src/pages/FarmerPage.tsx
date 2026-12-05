import { useEffect, useState } from 'react'
import { api, ApiError } from '../api/client'
import type { CropGrade, HarvestLot, Listing, Order, VoiceDraftResponse } from '../api/types'
import { Button, Card, EmptyState, ErrorBanner, Field, Input, Loading, PrimaryAction, SectionTitle, Select, Sheet, StockBar, StatusBadge } from '../components/ui'
import { OrderDetailSheet } from '../components/OrderDetail'
import { formatDate, formatEnteredQuantity, formatINR, formatKg, availablePercent, todayPlusDays, titleCase } from '../lib/format'
import { useQuery } from '../lib/useQuery'
import { HiringSection } from './HiringSection'
import { VoiceRecorder } from '../components/VoiceRecorder'
import { CalendarTab } from '../components/Calendar'
import { CropsTab, FarmsTab } from '../components/Farms'
import { HarvestTab } from '../components/Harvest'
import { FinanceTab } from '../components/Finance'
import { PurchaseRequestsPanel } from '../components/PurchaseRequests'
import { FarmSuppliesPanel, MySupplyOrdersPanel } from '../components/Shop'
import { TodayWork } from '../components/TodayWork'
import { SchemesTab } from '../components/Schemes'
import { MarketplacePanel, type MarketplaceSection } from '../components/Marketplace'
import { FarmerOffersPanel, ListingPhotos } from '../components/SellMyCrops'
import { FindWorkersPanel } from '../components/FindWorkers'
import { useI18n } from '../i18n/context'
import { useVocab } from '../i18n/vocab'
import { useNotifications } from '../notifications/context'

/**
 * A second-level tab strip inside one top-level tab (the grouping pattern).
 *
 * Top-level navigation is kept to five tabs, so each group gets its own short row of
 * views rather than pushing every panel onto the main bar. Each view is a full-width
 * tap target that wraps onto a second line if the row is tight, rather than being
 * squeezed until its label clips.
 */
function ViewSwitcher<K extends string>({
  label,
  views,
  value,
  onChange,
}: {
  label: string
  views: readonly { key: K; label: string; count?: number }[]
  value: K
  onChange: (key: K) => void
}) {
  return (
    <div
      className="mb-3 flex flex-wrap gap-1 rounded-lg bg-stone-200 p-1"
      role="tablist"
      aria-label={label}
    >
      {views.map((v) => (
        <button
          key={v.key}
          role="tab"
          aria-selected={value === v.key}
          data-testid={`view-${v.key}`}
          onClick={() => onChange(v.key)}
          className={`flex min-h-10 flex-1 items-center justify-center gap-1 whitespace-nowrap rounded-md px-2 text-sm font-semibold ${value === v.key ? 'bg-white text-leaf-800 shadow-sm' : 'text-stone-700'
            }`}
        >
          <span>{v.label}</span>
          {v.count ? (
            <span className="rounded-full bg-amber-500 px-1.5 text-[11px] font-bold text-white">{v.count}</span>
          ) : null}
        </button>
      ))}
    </div>
  )
}

/** **Farm** — the land side: farms, crops, calendar and harvest. */
function FarmTab({
  view,
  setView,
  onList,
  setupSignal,
  onReturnToday,
}: {
  view: FarmView
  setView: (v: FarmView) => void
  onList: (lot: HarvestLot) => void
  /** Bumped to force the setup form open (Farms or Crops) on arrival from Today's Work. */
  setupSignal: { key: number; next: 'farm' | 'crop' } | null
  onReturnToday: (cycleId: number) => void
}) {
  const views = [
    { key: 'farms', label: 'My Farms' },
    { key: 'crops', label: 'My Crops' },
    { key: 'calendar', label: 'Calendar' },
    { key: 'harvest', label: 'Harvest' },
  ] as const
  // Re-mount the tab when a setup signal changes so its form opens exactly once.
  const setupKey = setupSignal ? setupSignal.key : 0
  return (
    <div data-testid="farm-tab">
      <ViewSwitcher label="Farm views" views={views} value={view} onChange={setView} />
      {view === 'farms' ? (
        <FarmsTab key={`f-${setupKey}`} autoOpenNew={setupSignal?.next === 'farm'} />
      ) : view === 'crops' ? (
        <CropsTab
          key={`c-${setupKey}`}
          autoOpenFirst={setupSignal?.next === 'crop'}
          onReturnToday={onReturnToday}
        />
      ) : view === 'calendar' ? (
        <CalendarTab />
      ) : (
        <HarvestTab onList={onList} />
      )}
    </div>
  )
}

/**
 * **Supplies** — farm tools from shops: browse the catalog, or follow the orders placed from it.
 *
 * Grouping keeps "what can I buy" beside "what did I order" — the two things a farmer does
 * with a shop — one tap apart.
 */
function SuppliesTab() {
  const [view, setView] = useState<SuppliesView>('browse')
  const views = [
    { key: 'browse', label: 'Browse Supplies' },
    { key: 'orders', label: 'My Supply Orders' },
  ] as const
  return (
    <div data-testid="supplies-tab">
      <ViewSwitcher label="Supplies views" views={views} value={view} onChange={setView} />
      {view === 'browse' ? <FarmSuppliesPanel /> : <MySupplyOrdersPanel />}
    </div>
  )
}

type Tab = 'marketplace' | 'farm' | 'sales' | 'hiring' | 'finance' | 'supplies' | 'schemes'
type FarmView = 'farms' | 'crops' | 'calendar' | 'harvest'
type SalesView = 'listings' | 'orders' | 'history' | 'offers' | 'buyers'
type SuppliesView = 'browse' | 'orders'
type HiringView = 'post' | 'workers'

/**
 * Farmer dashboard.
 *
 * Five top-level tabs, grouped by what the farmer is doing: **Farm** (farms, crops,
 * calendar, harvest), **Sales** (listings, incoming orders, buyer requests), **Hiring**,
 * **Finance** and **Supplies**. Each group holds its panels as views behind one tab, so
 * the bar stays one row on a phone instead of wrapping a long label mid-word.
 *
 * The **incoming orders** view is the default: on a phone the farmer's first question is
 * "what is waiting for me?". The primary action (sell produce) and the attention counts
 * sit above the fold, and every order shows its single next step.
 *
 * Orders and notifications are loaded **once here** and shared by the attention
 * strip, the tab badge and the list. Loading them separately let the screen show
 * "0 new requests" while the list below was still fetching — the worst possible
 * message on a farmer's home screen.
 */
export function FarmerPage() {
  const { t } = useI18n()
  // Five top-level tabs. `salesView` and `farmView` are lifted here (rather than living
  // inside the group) so a cross-view action can steer the group it lands in.
  const [tab, setTab] = useState<Tab>('marketplace')
  const [salesView, setSalesView] = useState<SalesView>('orders')
  const [farmView, setFarmView] = useState<FarmView>('farms')
  const [hiringView, setHiringView] = useState<HiringView>('post')
  const [editing, setEditing] = useState<Listing | 'new' | null>(null)
  // The harvest lot a brand-new listing is being created from (null = unlinked).
  const [listingLot, setListingLot] = useState<HarvestLot | null>(null)
  // An order opened from "Aaj ka kaam" — shown in the same detail sheet the Sales tab uses.
  const [todayOrderId, setTodayOrderId] = useState<number | null>(null)
  // An order opened from Selling history — reuses the same order detail sheet.
  const [historyOrderId, setHistoryOrderId] = useState<number | null>(null)
  // First-time setup signal from Today's Work: open Farms or Crops with its form up.
  const [setupSignal, setSetupSignal] = useState<{ key: number; next: 'farm' | 'crop' } | null>(null)
  // A crop just saved from setup: Today's Work opens Schedule pre-selected for it.
  const [pendingScheduleCycle, setPendingScheduleCycle] = useState<number | null>(null)
  // Bumped on return from setup so Today's Work re-reads farms/cycles (no stale CTA).
  const [todayRefresh, setTodayRefresh] = useState(0)
  const notifications = useNotifications()
  const orders = useQuery(() => api.receivedOrders({}), [])
  // In-flight refresh only (no spinner, list stays visible): the attention counts
  // must follow another account's request without a rebuild of this screen.
  const [refreshing, setRefreshing] = useState(false)

  /**
   * Open a new listing form, optionally seeded from a harvest lot.
   *
   * Every "sell something" entry point goes through here: the primary action, the
   * empty-state button, and **List from this lot** on the harvest lot, which must land on
   * Sales → Listings with the lot already applied to the form.
   */
  function startListing(lot: HarvestLot | null = null) {
    setListingLot(lot)
    setEditing('new')
    setSalesView('listings')
    setTab('sales')
  }

  useEffect(() => {
    const refreshAll = () => {
      // The first load is already in flight; a second one would only add latency.
      if (refreshing || orders.data === null) return
      setRefreshing(true)
      api
        .receivedOrders({})
        .then((page) => orders.setData(page))
        .catch(() => {
          /* keep the current list; the next tick tries again */
        })
        .finally(() => setRefreshing(false))
    }
    window.addEventListener('krishima:notifications-loaded', refreshAll)
    window.addEventListener('focus', refreshAll)
    const id = window.setInterval(refreshAll, 15_000)
    return () => {
      window.removeEventListener('krishima:notifications-loaded', refreshAll)
      window.removeEventListener('focus', refreshAll)
      window.clearInterval(id)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [refreshing, orders.data])

  /** Jump from a Marketplace tile to the existing farmer screen for that section. */
  function openMarketplaceSection(section: MarketplaceSection) {
    if (section === 'sell') {
      // Sell My Crops opens the Sales group on its default (incoming orders) view;
      // Create listing / My listings / Selling history sit on the same view strip.
      setSalesView('orders')
      setTab('sales')
    } else if (section === 'supplies') {
      setTab('supplies')
    } else if (section === 'equipment') {
      window.location.assign('/equipment-rentals')
    } else if (section === 'workers') {
      setHiringView('workers')
      setTab('hiring')
    } else if (section === 'transport') {
      // Transport is worked from each sale: land on incoming orders, where a confirmed
      // sale shows its "Assign transporter" and delivery timeline.
      setSalesView('orders')
      setTab('sales')
    } else if (section === 'storage') {
      window.location.assign('/storage')
    }
  }

  const items: Order[] = orders.data?.items ?? []
  // Counts ship with the list (server-side SQL), so they are never a stale zero.
  const pendingCount = orders.data?.counts?.pending ?? 0
  const toAssignCount = orders.data?.counts?.to_assign ?? 0
  const attention = pendingCount + toAssignCount

  const tabs: { key: Tab; label: string; count?: number }[] = [
    // Marketplace first: the single entry that collects the six farmer jobs. Then the
    // land (Farm), what is for sale (Sales), and the standalone workspaces.
    { key: 'marketplace', label: 'Marketplace' },
    { key: 'farm', label: t('nav.farm') },
    { key: 'sales', label: t('farmer.sales'), count: pendingCount },
    { key: 'hiring', label: t('farmer.hiring') },
    { key: 'finance', label: 'Finance' },
    { key: 'supplies', label: t('farmer.supplies') },
    { key: 'schemes', label: 'Schemes' },
  ]

  /** Sales — what is for sale, who is asking for it, and buyer requests to answer. */
  function SalesTab() {
    const views = [
      // The Sell My Crops actions, in the order a sale happens.
      { key: 'listings', label: 'My listings' },
      { key: 'offers', label: 'Offers' },
      { key: 'orders', label: t('farmer.orders'), count: pendingCount },
      { key: 'history', label: 'Selling history' },
      { key: 'buyers', label: 'Find buyers' },
    ] as const
    return (
      <div data-testid="sales-tab">
        <div className="mb-3">
          <Button className="min-h-11 w-full" onClick={() => startListing()} data-testid="create-listing">
            + Create listing
          </Button>
        </div>
        <ViewSwitcher label="Sales views" views={views} value={salesView} onChange={setSalesView} />
        {salesView === 'listings' ? (
          <FarmerListings editing={editing} setEditing={setEditing} lot={listingLot} setLot={setListingLot} />
        ) : salesView === 'offers' ? (
          <FarmerOffersPanel onOpenOrder={(id) => setHistoryOrderId(id)} />
        ) : salesView === 'buyers' ? (
          <PurchaseRequestsPanel mode="browse" />
        ) : salesView === 'history' ? (
          <SellingHistory query={orders} onOpen={(id) => setHistoryOrderId(id)} />
        ) : (
          <FarmerOrders
            query={orders}
            onNotificationChange={() => notifications.reload()}
            onStartListing={() => startListing()}
          />
        )}
        <OrderDetailSheet
          orderId={historyOrderId}
          onClose={() => setHistoryOrderId(null)}
          onChange={() => {
            orders.reload()
            notifications.reload()
          }}
        />
      </div>
    )
  }

  return (
    <div>
      <SectionTitle
        action={
          <span className="text-xs text-stone-600">
            {orders.loading && !orders.data ? t('common.loading') : `${items.length} ${t('farmer.orders')}`}
          </span>
        }
      >
        {t('farmer.title')}
      </SectionTitle>

      <div className="mb-4">
        <PrimaryAction onClick={() => startListing()} data-testid="farmer-primary">
          {t('first.farmerAction')}
        </PrimaryAction>
        <p className="mt-1 text-xs text-stone-600">{t('first.farmerHint')}</p>
      </div>

      {/* "Aaj ka kaam": today + overdue, next 7 days, and sales awaiting the farmer. */}
      <TodayWork
        onOpenOrder={(orderId) => setTodayOrderId(orderId)}
        onSeeCalendar={() => {
          setFarmView('calendar')
          setTab('farm')
        }}
        onStartSetup={(next) => {
          // Land on the exact next step: My Farms (no farm yet) or My Crops (no cycle yet),
          // with that form already open.
          setSetupSignal({ key: Date.now(), next })
          setFarmView(next === 'farm' ? 'farms' : 'crops')
          setTab('farm')
        }}
        autoScheduleCycle={pendingScheduleCycle}
        onAutoScheduleHandled={() => setPendingScheduleCycle(null)}
        refreshSignal={todayRefresh}
      />

      <OrderDetailSheet
        orderId={todayOrderId}
        onClose={() => setTodayOrderId(null)}
        onChange={() => {
          orders.reload()
          notifications.reload()
        }}
      />

      {/* Attention strip: what needs the farmer right now, tappable. */}
      <div className="mb-4 grid grid-cols-2 gap-2" data-testid="attention-strip" data-attention={attention}>
        <button
          onClick={() => { setSalesView('orders'); setTab('sales') }}
          className={`rounded-xl border p-3 text-left ${pendingCount > 0 ? 'border-amber-300 bg-amber-50' : 'border-stone-200 bg-white'}`}
        >
          <p className="text-2xl font-extrabold text-stone-900" data-testid="requests-count">
            {orders.data?.counts ? pendingCount : '…'}
          </p>
          <p className="text-xs font-semibold text-stone-700">{t('farmer.requests')}</p>
          <p className="mt-0.5 text-[11px] text-stone-600">{t('farmer.requestsHint')}</p>
        </button>
        <button
          onClick={() => { setSalesView('orders'); setTab('sales') }}
          className={`rounded-xl border p-3 text-left ${toAssignCount > 0 ? 'border-blue-300 bg-blue-50' : 'border-stone-200 bg-white'}`}
        >
          <p className="text-2xl font-extrabold text-stone-900" data-testid="to-assign-count">
            {orders.data?.counts ? toAssignCount : '…'}
          </p>
          <p className="text-xs font-semibold text-stone-700">{t('farmer.toAssign')}</p>
          <p className="mt-0.5 text-[11px] text-stone-600">{t('farmer.inDelivery')}</p>
        </button>
      </div>

      {/* Five tabs are sized to fit one 390 px row; the small-screen fallback is to
          wrap onto a second row rather than scroll horizontally, and anything that will
          not fit a wrapped row scrolls inside the bar instead of clipping.

          Use `flex-none` on purpose: a growing `flex-1` there would stretch the bar's
          own scrollable width, so the last tab could never be scrolled into view. */}
      <div className="mb-4 flex flex-wrap gap-1 overflow-x-auto rounded-lg bg-stone-200 p-1" role="tablist">
        {tabs.map((item) => (
          <button
            key={item.key}
            role="tab"
            aria-selected={tab === item.key}
            data-testid={`tab-${item.key}`}
            onClick={() => setTab(item.key)}
            className={`flex min-h-11 min-w-0 flex-none items-center justify-center gap-1 whitespace-nowrap rounded-md px-2 text-sm font-semibold ${tab === item.key ? 'bg-white text-leaf-800 shadow-sm' : 'text-stone-700'
              }`}
          >
            <span>{item.label}</span>
            {item.count ? (
              <span className="rounded-full bg-amber-500 px-1.5 text-[11px] font-bold text-white">{item.count}</span>
            ) : null}
          </button>
        ))}
      </div>

      {tab === 'marketplace' ? (
        <MarketplacePanel onOpen={openMarketplaceSection} />
      ) : tab === 'farm' ? (
        <FarmTab
          view={farmView}
          setView={setFarmView}
          onList={startListing}
          setupSignal={setupSignal}
          onReturnToday={(cycleId) => {
            setSetupSignal(null)
            // Jump to the top where Today's Work sits, re-read the crop list, and open
            // Schedule pre-selected for the new crop.
            setPendingScheduleCycle(cycleId)
            setTodayRefresh((n) => n + 1)
            window.scrollTo({ top: 0, behavior: 'smooth' })
          }}
        />
      ) : tab === 'sales' ? (
        <SalesTab />
      ) : tab === 'finance' ? (
        <FinanceTab />
      ) : tab === 'supplies' ? (
        <SuppliesTab />
      ) : tab === 'schemes' ? (
        <SchemesTab />
      ) : (
        <HiringTab view={hiringView} setView={setHiringView} />
      )}
    </div>
  )
}

function FarmerListings({
  editing,
  setEditing,
  lot,
  setLot,
}: {
  editing: Listing | 'new' | null
  setEditing: (v: Listing | 'new' | null) => void
  lot: HarvestLot | null
  setLot: (v: HarvestLot | null) => void
}) {
  const { t } = useI18n()
  const [includeClosed, setIncludeClosed] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)
  const listings = useQuery(() => api.myListings({ include_closed: includeClosed, limit: 100 }), [includeClosed])

  return (
    <div>
      <label className="mb-3 flex min-h-11 items-center gap-2 text-sm text-stone-700">
        <input
          type="checkbox"
          checked={includeClosed}
          onChange={(e) => setIncludeClosed(e.target.checked)}
          className="h-5 w-5 rounded border-stone-300 text-leaf-600"
        />
        {t('status.closed')}
      </label>

      {notice && (
        <div role="status" className="mb-3 rounded-lg border border-leaf-200 bg-leaf-50 p-3 text-sm text-leaf-900">
          {notice}
        </div>
      )}
      {listings.error && <ErrorBanner message={listings.error.userMessage} onRetry={listings.reload} />}
      {listings.loading && <Loading label={t('common.loading')} />}
      {!listings.loading && listings.data && listings.data.items.length === 0 && (
        <EmptyState
          title={t('farmer.listings')}
          description={t('farmer.primary')}
          action={<Button onClick={() => setEditing('new')}>{t('farmer.primary')}</Button>}
        />
      )}

      <ul className="space-y-3">
        {listings.data?.items.map((l) => {
          const pct = availablePercent(l.available_kg, l.quantity_kg)
          return (
            <li key={l.id}>
              <Card>
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <h3 className="text-base font-bold capitalize text-stone-900">{l.crop}</h3>
                    <p className="text-xs text-stone-600">
                      {t('market.grade')} {l.grade} · {titleCase(l.district)} · {t('order.pickup')} {formatDate(l.pickup_date)}
                    </p>
                  </div>
                  <StatusBadge status={l.status} />
                </div>

                <div className="mt-3 flex items-end justify-between gap-2">
                  <div>
                    <p className="text-[11px] uppercase tracking-wide text-stone-500">{t('market.available')}</p>
                    <p className="text-sm font-semibold text-stone-800">
                      {formatKg(l.available_kg)}{' '}
                      <span className="font-normal text-stone-500">/ {formatKg(l.quantity_kg)}</span>
                    </p>
                  </div>
                  <p className="text-sm font-bold text-leaf-800">{formatINR(l.price_per_kg)}/kg</p>
                </div>
                <StockBar available={l.available_kg} total={l.quantity_kg} />
                <p className="mt-1 text-[11px] text-stone-500">
                  {pct}% · entered as {formatEnteredQuantity(l.input_quantity, l.input_unit)}
                </p>

                {l.status === 'active' && (
                  <div className="mt-3 flex gap-2">
                    <Button variant="secondary" className="flex-1" onClick={() => setEditing(l)}>
                      {t('common.save')}
                    </Button>
                    <Button
                      variant="danger"
                      className="flex-1"
                      onClick={async () => {
                        try {
                          await api.closeListing(l.id)
                          setNotice(t('status.closed'))
                          listings.reload()
                        } catch (err) {
                          setNotice(err instanceof ApiError ? err.userMessage : t('net.failed'))
                        }
                      }}
                    >
                      {t('status.closed')}
                    </Button>
                  </div>
                )}
              </Card>
            </li>
          )
        })}
      </ul>

      <ListingForm
        listing={editing}
        lot={lot}
        onClose={() => {
          setEditing(null)
          setLot(null)
        }}
        onSaved={(msg) => {
          setEditing(null)
          setLot(null)
          setNotice(msg)
          listings.reload()
        }}
      />
    </div>
  )
}

function ListingForm({
  listing,
  lot,
  onClose,
  onSaved,
}: {
  listing: Listing | 'new' | null
  lot: HarvestLot | null
  onClose: () => void
  onSaved: (message: string) => void
}) {
  const isNew = listing === 'new'
  const existing = listing && listing !== 'new' ? listing : null
  const { t } = useI18n()

  const [crop, setCrop] = useState('onion')
  const [grade, setGrade] = useState<CropGrade>('A')
  const [quantity, setQuantity] = useState('')
  const [unit, setUnit] = useState<'kg' | 'quintal'>('quintal')
  const [price, setPrice] = useState('')
  const [district, setDistrict] = useState('nashik')
  const [pickupDate, setPickupDate] = useState(todayPlusDays(7))
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [key, setKey] = useState<string | null>(null)

  // Voice draft (Phase 6A): suggestions are only *offered*; the Farmer still reviews
  // and publishes through this same form.
  const [showRecorder, setShowRecorder] = useState(false)
  const [transcript, setTranscript] = useState<string | null>(null)
  const [draftNotes, setDraftNotes] = useState<string[]>([])
  const [needsAttention, setNeedsAttention] = useState<Set<string>>(new Set())

  const crops = useQuery(() => api.crops(), [])
  const districts = useQuery(() => api.districts(), [])

  const formKey = existing ? String(existing.id) : lot ? `lot-${lot.id}` : listing === 'new' ? 'new' : null
  if (formKey !== key) {
    setKey(formKey)
    if (existing) {
      setCrop(existing.crop)
      setGrade(existing.grade)
      setQuantity(existing.input_quantity)
      setUnit(existing.input_unit)
      setPrice(existing.price_per_kg)
      setDistrict(existing.district)
      setPickupDate(existing.pickup_date)
    } else if (lot) {
      // Prefill a new listing from a harvest lot: the crop and grade come from what was
      // harvested, and the quantity defaults to everything still available to list.
      setCrop(lot.crop)
      setGrade(lot.grade)
      setQuantity(String(Number(lot.available_kg)))
      setUnit('kg')
      setPrice('')
    } else {
      setQuantity('')
      setPrice('')
    }
    setError(null)
    setShowRecorder(false)
    setTranscript(null)
    setDraftNotes([])
    setNeedsAttention(new Set())
  }

  if (!listing) return null

  const enteredKg = Number(quantity || 0) * (unit === 'quintal' ? 100 : 1)

  /**
   * Apply validated suggestions to the form.
   *
   * The server returns prices already converted to INR/kg, so that is what goes into
   * the price field. A stated price that could not be converted (unclear unit) is
   * never copied — the field stays empty and is highlighted instead.
   */
  function applySuggestions(draft: VoiceDraftResponse) {
    const s = draft.suggestions
    const attention = new Set<string>([...draft.missing, ...draft.ambiguous])

    if (s.crop) setCrop(s.crop)
    if (s.grade) setGrade(s.grade as CropGrade)
    if (s.quantity) setQuantity(s.quantity)
    if (s.unit) setUnit(s.unit as 'kg' | 'quintal')
    if (s.price_per_kg) setPrice(s.price_per_kg)
    if (s.district) setDistrict(s.district)
    if (s.pickup_date) setPickupDate(s.pickup_date)

    setTranscript(draft.transcript)
    setDraftNotes(draft.notes ?? [])
    setNeedsAttention(attention)
    setShowRecorder(false)
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    setError(null)
    // Guard locally against a lot overdraw so the farmer gets an immediate answer; the
    // API still enforces it atomically for concurrent taps.
    if (isNew && lot && enteredKg > Number(lot.available_kg)) {
      setError(
        `This harvest lot only has ${formatKg(lot.available_kg)} available to list. ` +
          'Reduce the quantity or record another harvest.',
      )
      return
    }
    setBusy(true)
    try {
      if (isNew) {
        await api.createListing({
          crop,
          grade,
          quantity,
          unit,
          price_per_kg: price,
          district,
          pickup_date: pickupDate,
          ...(lot ? { harvest_lot_id: lot.id } : {}),
        })
        onSaved(`Listing published: ${formatKg(enteredKg)} of ${crop}.`)
      } else {
        await api.updateListing(existing!.id, {
          grade,
          quantity,
          unit,
          price_per_kg: price,
          district,
          pickup_date: pickupDate,
        })
        onSaved('Listing updated.')
      }
    } catch (err) {
      if (err instanceof ApiError && err.code === 'conflict') {
        setError(
          err.detail.includes('committed')
            ? `${err.detail} Confirmed and delivered orders still need this stock.`
            : err.userMessage,
        )
      } else {
        setError(err instanceof ApiError ? err.userMessage : 'Could not save the listing.')
      }
    } finally {
      setBusy(false)
    }
  }

  return (
    <Sheet open onClose={onClose} title={isNew ? t('farmer.primary') : t('common.save')}>
      {isNew && !showRecorder && (
        <Button
          type="button"
          variant="secondary"
          className="mb-3 w-full"
          onClick={() => setShowRecorder(true)}
          data-testid="open-voice-recorder"
        >
          🎙 Record voice (Hindi)
        </Button>
      )}
      {isNew && showRecorder && (
        <div className="mb-3">
          <VoiceRecorder onSuggestions={applySuggestions} onClose={() => setShowRecorder(false)} />
        </div>
      )}

      {transcript && (
        <div className="mb-3 rounded-lg border border-leaf-200 bg-leaf-50 p-3" data-testid="voice-draft">
          <p className="text-[11px] font-semibold uppercase tracking-wide text-leaf-800">
            Transcript
          </p>
          <p className="mt-1 text-sm text-stone-800" data-testid="voice-transcript">
            {transcript}
          </p>
          {draftNotes.length > 0 && (
            <ul className="mt-2 space-y-1 text-xs text-stone-600">
              {draftNotes.map((n, i) => (
                <li key={i}>• {n}</li>
              ))}
            </ul>
          )}
          {needsAttention.size > 0 && (
            <p className="mt-2 rounded bg-amber-100 p-2 text-xs font-medium text-amber-900" data-testid="voice-attention">
              Please check: {[...needsAttention].map((f) => f.replace('_', ' ')).join(', ')}. Everything
              is editable below.
            </p>
          )}
        </div>
      )}

      {error && <ErrorBanner message={error} />}
      {isNew && lot && (
        <div className="mb-3 rounded-lg border border-leaf-200 bg-leaf-50 p-3" data-testid="listing-lot-context">
          <p className="text-[11px] font-semibold uppercase tracking-wide text-leaf-800">
            Listing from harvest lot
          </p>
          <p className="mt-1 text-sm text-stone-800">
            {formatKg(lot.available_kg)} available to list · grade {lot.grade}
            {lot.farm_name ? ` · ${lot.farm_name}` : ''}
          </p>
        </div>
      )}
      <form onSubmit={submit} className="space-y-4">
        <div className="grid grid-cols-2 gap-2">
          <Field label="Crop">
            <Select value={crop} onChange={(e) => setCrop(e.target.value)} disabled={!isNew || !!lot}>
              {(crops.data ?? [crop]).map((c) => (
                <option key={c} value={c}>{titleCase(c)}</option>
              ))}
            </Select>
          </Field>
          <Field label="Grade">
            <Select value={grade} onChange={(e) => setGrade(e.target.value as CropGrade)}>
              <option value="A">A (best)</option>
              <option value="B">B</option>
              <option value="C">C</option>
            </Select>
          </Field>
        </div>

        <div className="grid grid-cols-[1fr_7rem] gap-2">
          <Field label={isNew ? 'Total quantity' : 'Total quantity (listed)'}>
            <Input
              type="number"
              min="0"
              step="0.001"
              required
              inputMode="decimal"
              value={quantity}
              onChange={(e) => setQuantity(e.target.value)}
              placeholder={unit === 'quintal' ? 'e.g. 20' : 'e.g. 2000'}
            />
          </Field>
          <Field label="Unit" hint={unit === 'quintal' ? '1 quintal = 100 kg' : 'Measured in kg'}>
            <Select value={unit} onChange={(e) => setUnit(e.target.value as 'kg' | 'quintal')}>
              <option value="quintal">quintal</option>
              <option value="kg">kg</option>
            </Select>
          </Field>
        </div>
        {enteredKg > 0 && (
          <p className="-mt-2 text-xs text-stone-500" data-testid="listing-converted">
            Will be listed as {formatKg(enteredKg)}
            {unit === 'quintal' ? ` — ${quantity} quintal × 100` : ''}
          </p>
        )}

        {existing && (
          <p className="-mt-1 rounded-lg bg-amber-50 p-2 text-xs text-amber-800">
            {formatKg(existing.available_kg)} available · {formatKg(
              Number(existing.quantity_kg) - Number(existing.available_kg),
            )}{' '}
            already sold or reserved. You cannot reduce below the sold amount.
          </p>
        )}

        {/* Photos can be added once the listing exists (they attach to its id). */}
        {existing && <ListingPhotos listingId={existing.id} />}

        <Field label="Price per kg (₹)">
          <Input
            type="number"
            min="0"
            step="0.01"
            required
            inputMode="decimal"
            value={price}
            onChange={(e) => setPrice(e.target.value)}
            placeholder="18.50"
          />
        </Field>

        <div className="grid grid-cols-2 gap-2">
          <Field label="District">
            <Select value={district} onChange={(e) => setDistrict(e.target.value)}>
              {(districts.data ?? [district]).map((d) => (
                <option key={d} value={d}>{titleCase(d)}</option>
              ))}
            </Select>
          </Field>
          <Field label="Pickup date">
            <Input
              type="date"
              required
              min={todayPlusDays(0)}
              value={pickupDate}
              onChange={(e) => setPickupDate(e.target.value)}
            />
          </Field>
        </div>

        <div className="flex gap-2">
          <Button type="button" variant="secondary" className="flex-1" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" className="min-h-12 flex-1" disabled={busy}>
            {busy ? t('common.loading') : isNew ? t('farmer.primary') : t('common.save')}
          </Button>
        </div>
      </form>
    </Sheet>
  )
}

function FarmerOrders({
  query,
  onNotificationChange,
  onStartListing,
}: {
  query: ReturnType<typeof useQuery<import('../api/types').OrderPage>>
  onNotificationChange: () => void
  onStartListing: () => void
}) {
  const { t } = useI18n()
  const { action: actionLabel } = useVocab()
  const [status, setStatus] = useState('')
  const [detailId, setDetailId] = useState<number | null>(null)
  const orders = query

  const filters = [
    { value: '', label: t('common.all') },
    { value: 'requested', label: t('status.requested') },
    { value: 'confirmed', label: t('status.confirmed') },
    { value: 'completed', label: t('status.completed') },
    { value: 'cancelled', label: t('status.cancelled') },
  ]

  const visible: Order[] =
    (orders.data?.items ?? []).filter((o) => !status || o.status === status)
  const issueCounts = orders.data?.issue_counts ?? {}

  return (
    <div>
      <div className="mb-4 flex gap-1 overflow-x-auto pb-1">
        {filters.map((f) => (
          <button
            key={f.value}
            onClick={() => setStatus(f.value)}
            aria-pressed={status === f.value}
            className={`min-h-10 shrink-0 rounded-full px-3 text-sm font-medium ${status === f.value ? 'bg-leaf-600 text-white' : 'bg-white text-stone-700 ring-1 ring-stone-200'
              }`}
          >
            {f.label}
          </button>
        ))}
      </div>

      {orders.error && <ErrorBanner message={orders.error.userMessage} onRetry={orders.reload} />}
      {orders.loading && !orders.data && <Loading label={t('common.loading')} />}
      {!orders.loading && orders.data && visible.length === 0 && (
        <EmptyState
          title={t('empty.farmerTitle')}
          description={t('empty.farmerBody')}
          action={
            <Button
              data-testid="first-action-farmer"
              onClick={onStartListing}
            >
              {t('first.farmerAction')}
            </Button>
          }
        />
      )}

      <ul className="space-y-3">
        {visible.map((o: Order) => (
          <li key={o.id}>
            <button
              className="w-full text-left"
              onClick={() => setDetailId(o.id)}
              data-testid="farmer-order-row"
              data-order-id={o.id}
              data-status={o.status}
            >
              <Card className="hover:border-leaf-300">
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <p className="text-sm font-bold text-stone-900">
                      <span className="capitalize">{o.crop}</span> · {formatKg(o.quantity_kg)}
                    </p>
                    <p className="text-xs text-stone-600">
                      #{o.id} · {t('order.grade')} {o.grade ?? '—'} · {formatINR(o.total_amount)} · buyer #{o.buyer_id}
                    </p>
                  </div>
                  <div className="flex shrink-0 flex-col items-end gap-1">
                    {/* One badge when the delivery mirrors the order (both delivered). */}
                    <StatusBadge status={o.shipment?.status ?? o.status} kind={o.shipment ? 'shipment' : 'order'} />
                    {o.shipment && o.shipment.status === 'cancelled' && <StatusBadge status={o.status} />}
                    {issueCounts[o.id] ? (
                      <span
                        className="rounded-full bg-amber-100 px-2 py-0.5 text-[11px] font-bold text-amber-900 ring-1 ring-inset ring-amber-300"
                        data-testid="issue-badge"
                      >
                        {t('issue.badge', { n: issueCounts[o.id] })}
                      </span>
                    ) : null}
                  </div>
                </div>
                <p className="mt-2 text-xs font-semibold text-leaf-700" data-testid="order-next-action">
                  {actionLabel(o.next_action)}
                  {o.next_action && o.next_action !== 'none' ? ' →' : ''}
                </p>
              </Card>
            </button>
          </li>
        ))}
      </ul>

      <OrderDetailSheet
        orderId={detailId}
        onClose={() => setDetailId(null)}
        onChange={() => {
          orders.reload()
          onNotificationChange()
        }}
      />
    </div>
  )
}

function HiringSectionHarness() {
  // Districts power the post-a-job form's selector.
  const districts = useQuery(() => api.districts(), [])
  return <HiringSection districts={districts.data ?? []} />
}

/** **Hiring** — post jobs, or find available workers to hire. */
function HiringTab({ view, setView }: { view: HiringView; setView: (v: HiringView) => void }) {
  const views = [
    { key: 'post', label: 'Post a job & applicants' },
    { key: 'workers', label: 'Find workers' },
  ] as const
  return (
    <div data-testid="hiring-tab">
      <ViewSwitcher label="Hiring views" views={views} value={view} onChange={setView} />
      {view === 'workers' ? <FindWorkersPanel /> : <HiringSectionHarness />}
    </div>
  )
}

/**
 * **Selling history** — every sale the farmer has received, finished ones first.
 *
 * Reuses the incoming-orders query and the shared order detail sheet, so a past sale
 * opens to the same delivery timeline and payment status as a live one. Filtered to
 * `completed` and `cancelled` (the ones that have a final answer); amount and delivery
 * state are read straight from the order, never recomputed here.
 */
function SellingHistory({
  query,
  onOpen,
}: {
  query: ReturnType<typeof useQuery<import('../api/types').OrderPage>>
  onOpen: (id: number) => void
}) {
  const { t } = useI18n()
  const all = query.data?.items ?? []
  const history = all
    .filter((o) => o.status === 'completed' || o.status === 'cancelled')
    .sort((a, b) => b.id - a.id)
  const completed = history.filter((o) => o.status === 'completed')
  const revenue = completed.reduce((sum, o) => sum + Number(o.total_amount || 0), 0)

  return (
    <div data-testid="selling-history">
      <div className="mb-3 grid grid-cols-2 gap-2">
        <div className="rounded-xl border border-stone-200 bg-white p-3">
          <p className="text-xl font-extrabold text-stone-900" data-testid="history-sales-count">
            {completed.length}
          </p>
          <p className="text-xs font-semibold text-stone-700">Completed sales</p>
        </div>
        <div className="rounded-xl border border-stone-200 bg-white p-3">
          <p className="text-xl font-extrabold text-stone-900" data-testid="history-revenue">
            {formatINR(String(revenue))}
          </p>
          <p className="text-xs font-semibold text-stone-700">Crop value sold</p>
        </div>
      </div>

      {query.error && <ErrorBanner message={query.error.userMessage} onRetry={query.reload} />}
      {query.loading && !query.data && <Loading label={t('common.loading')} />}
      {query.data && history.length === 0 && (
        <div data-testid="history-empty">
          <EmptyState
            title="No past sales yet"
            description="Sales that are delivered or cancelled will be listed here with their delivery and payment status."
          />
        </div>
      )}

      <ul className="space-y-3">
        {history.map((o: Order) => {
          const delivery = o.shipment?.status ?? 'not assigned'
          const payment = o.payment_status ?? 'unpaid'
          return (
            <li key={o.id}>
              <button
                className="w-full text-left"
                onClick={() => onOpen(o.id)}
                data-testid="history-row"
                data-order-id={o.id}
                data-status={o.status}
              >
                <Card className="hover:border-leaf-300">
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <p className="text-sm font-bold text-stone-900">
                        <span className="capitalize">{o.crop}</span> · {formatKg(o.quantity_kg)}
                      </p>
                      <p className="text-xs text-stone-600">
                        #{o.id} · {t('order.grade')} {o.grade ?? '—'} · {formatINR(o.total_amount)}
                      </p>
                    </div>
                    <StatusBadge status={o.status} />
                  </div>
                  <div className="mt-2 flex flex-wrap gap-2 text-[11px]">
                    <span
                      className="rounded-full bg-stone-100 px-2 py-0.5 font-medium text-stone-700"
                      data-testid="history-delivery"
                    >
                      Delivery: {delivery}
                    </span>
                    <span
                      className="rounded-full bg-stone-100 px-2 py-0.5 font-medium text-stone-700"
                      data-testid="history-payment"
                    >
                      Payment: {payment}
                    </span>
                  </div>
                </Card>
              </button>
            </li>
          )
        })}
      </ul>
    </div>
  )
}
