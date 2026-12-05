import { useState } from 'react'
import { api, ApiError } from '../api/client'
import type { Product, ProductWritePayload, Shop, ShopOrder, ShopWritePayload, ShopWithProducts } from '../api/types'
import { Button, Card, EmptyState, ErrorBanner, Field, Input, Loading, Select } from './ui'
import { formatINR, titleCase } from '../lib/format'
import { useQuery } from '../lib/useQuery'

/**
 * Retailer **My shop** (Phase 24) and the farmer-facing **Farm supplies** catalog.
 *
 * A retailer owns one shop (name, district, optional description) and lists farm tools in it.
 * Each tool has a price in INR per one selling unit, a free-text unit ("piece", "bag") and a
 * stock counted in whole selling units. A tool is either **published** (in the catalog) or
 * **paused** (hidden from farmers, still listed here).
 *
 * The catalog shows published tools only. A published tool with no stock stays in the list,
 * clearly marked **Out of stock** — hiding it would make a real shop look empty.
 */

const DISTRICTS = ['nashik', 'pune', 'nagpur', 'aurangabad', 'solapur', 'kolhapur', 'sangli', 'jalgaon']

/** Publication state of a product, in the same chip shape as the rest of the app. */
function ProductStatusChip({ status }: { status: string }) {
  const published = status === 'published'
  return (
    <span
      className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ring-1 ring-inset ${published
          ? 'bg-leaf-50 text-leaf-900 ring-leaf-200'
          : 'bg-stone-100 text-stone-700 ring-stone-200'
        }`}
      data-testid="product-status-chip"
      data-status={status}
    >
      {published ? 'Published' : 'Paused'}
    </span>
  )
}

/** Availability, which is about stock and belongs beside the price, not the status. */
function AvailabilityLabel({ inStock }: { inStock: boolean }) {
  return (
    <span
      className={`text-[11px] font-semibold ${inStock ? 'text-leaf-800' : 'text-red-700'}`}
      data-testid={inStock ? 'availability-in-stock' : 'availability-out-of-stock'}
    >
      {inStock ? 'In stock' : 'Out of stock'}
    </span>
  )
}

/** Order lifecycle chip: requested → confirmed → collected, or declined/cancelled. */
function OrderStatusChip({ status }: { status: string }) {
  const tone =
    status === 'confirmed'
      ? 'bg-leaf-50 text-leaf-900 ring-leaf-200'
      : status === 'collected'
        ? 'bg-stone-100 text-stone-700 ring-stone-200'
        : status === 'declined' || status === 'cancelled'
          ? 'bg-red-50 text-red-800 ring-red-200'
          : 'bg-amber-50 text-amber-900 ring-amber-200'
  const label =
    status === 'confirmed'
      ? 'Confirmed'
      : status === 'collected'
        ? 'Collected'
        : status === 'declined'
          ? 'Declined'
          : status === 'cancelled'
            ? 'Cancelled'
            : 'Awaiting shop'
  return (
    <span
      className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ring-1 ring-inset ${tone}`}
      data-testid="order-status-chip"
      data-status={status}
    >
      {label}
    </span>
  )
}

// --- My shop (retailer) ------------------------------------------------------

export function MyShopPanel() {
  const shop = useQuery(() => api.myShop(), [])

  if (shop.loading && !shop.data) return <Loading label="Loading your shop…" />

  // No shop yet is a first-run state, not an error: show the create form.
  const missing = shop.error instanceof ApiError && shop.error.status === 404
  if (missing) {
    return <ShopForm mode="create" onSaved={shop.reload} />
  }
  if (shop.error && !shop.data) {
    return <ErrorBanner message={shop.error.userMessage} onRetry={shop.reload} />
  }
  if (!shop.data) return null

  return <ShopHome shop={shop.data} onChange={shop.reload} />
}

function ShopHome({ shop, onChange }: { shop: ShopWithProducts; onChange: () => void }) {
  const [editing, setEditing] = useState(false)

  return (
    <div className="space-y-4" data-testid="my-shop">
      <Card>
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <h3 className="truncate text-base font-bold text-stone-900" data-testid="shop-name">
              {shop.name}
            </h3>
            <p className="text-xs text-stone-600" data-testid="shop-district">
              {titleCase(shop.district)}
            </p>
            {shop.description && (
              <p className="mt-1 text-xs text-stone-700">{shop.description}</p>
            )}
          </div>
          <Button
            variant="secondary"
            className="min-h-9 shrink-0 px-3 text-xs"
            data-testid="edit-shop"
            onClick={() => setEditing(true)}
          >
            Edit shop
          </Button>
        </div>
      </Card>

      {editing && (
        <ShopForm
          mode="edit"
          shop={shop}
          onCancel={() => setEditing(false)}
          onSaved={() => {
            setEditing(false)
            onChange()
          }}
        />
      )}

      <ProductManager shop={shop} onChange={onChange} />

      <IncomingOrders onChange={onChange} />
    </div>
  )
}

function ShopForm({
  mode,
  shop,
  onSaved,
  onCancel,
}: {
  mode: 'create' | 'edit'
  shop?: Shop
  onSaved: () => void
  onCancel?: () => void
}) {
  const [name, setName] = useState(shop?.name ?? '')
  const [district, setDistrict] = useState(shop?.district ?? 'nashik')
  const [description, setDescription] = useState(shop?.description ?? '')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    if (busy) return
    setBusy(true)
    setError(null)
    try {
      const body: ShopWritePayload = {
        name: name.trim(),
        district,
        description: description.trim() || null,
      }
      if (mode === 'edit' && shop) await api.updateShop(shop.id, body)
      else await api.createShop(body)
      onSaved()
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : 'Could not save the shop.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Card>
      <form onSubmit={submit} className="space-y-3" data-testid="shop-form">
        <h3 className="text-sm font-bold text-stone-900">
          {mode === 'edit' ? 'Edit shop' : 'Create your shop'}
        </h3>
        {mode === 'create' && (
          <p className="text-xs text-stone-600">
            A shop lets you sell farm tools to farmers in your district. You can edit it later.
          </p>
        )}
        {error && <ErrorBanner message={error} onDismiss={() => setError(null)} />}

        <Field label="Shop name">
          <Input
            required
            maxLength={120}
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="Nashik Farm Tools"
            data-testid="shop-name-input"
          />
        </Field>

        <Field label="District">
          <Select
            value={district}
            onChange={(e) => setDistrict(e.target.value)}
            data-testid="shop-district-input"
          >
            {DISTRICTS.map((d) => (
              <option key={d} value={d}>
                {titleCase(d)}
              </option>
            ))}
          </Select>
        </Field>

        <Field label="Description (optional)">
          <Input
            maxLength={500}
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder="Hand tools and irrigation supplies"
            data-testid="shop-description-input"
          />
        </Field>

        <div className="flex gap-2">
          {onCancel && (
            <Button
              variant="secondary"
              type="button"
              className="min-h-11 flex-1"
              onClick={onCancel}
              data-testid="shop-cancel"
            >
              Cancel
            </Button>
          )}
          <Button type="submit" className="min-h-11 flex-1" disabled={busy} data-testid="shop-save">
            {busy ? 'Saving…' : mode === 'edit' ? 'Save changes' : 'Create shop'}
          </Button>
        </div>
      </form>
    </Card>
  )
}

// --- products (retailer) -----------------------------------------------------

function ProductManager({ shop, onChange }: { shop: ShopWithProducts; onChange: () => void }) {
  const [adding, setAdding] = useState(false)
  // Filter by the API's derived ``low_stock`` flag (a published tool at or below its
  // configured threshold). The badge and the filter read the same field, so they agree.
  const [lowStockOnly, setLowStockOnly] = useState(false)
  // The schema leaves ``products`` optional; treat a missing list as empty.
  const allProducts = shop.products ?? []
  const products = lowStockOnly ? allProducts.filter((p) => p.low_stock) : allProducts
  const lowStockCount = allProducts.filter((p) => p.low_stock).length

  async function toggle(product: Product) {
    if (product.status === 'published') await api.pauseProduct(product.id)
    else await api.publishProduct(product.id)
    onChange()
  }

  return (
    <section data-testid="my-products">
      <div className="mb-2 flex items-center justify-between gap-2">
        <h4 className="text-sm font-bold text-stone-900">Tools for sale</h4>
        {!adding && (
          <Button className="min-h-9 px-3 text-xs" data-testid="add-product" onClick={() => setAdding(true)}>
            Add tool
          </Button>
        )}
      </div>

      {allProducts.length > 0 && (
        <div className="mb-2 flex flex-wrap items-center gap-1" role="group" aria-label="Filter tools">
          <button
            type="button"
            data-testid="product-filter-all"
            aria-pressed={!lowStockOnly}
            onClick={() => setLowStockOnly(false)}
            className={`min-h-9 rounded-full px-3 text-xs font-medium ${!lowStockOnly ? 'bg-leaf-600 text-white' : 'bg-white text-stone-600 ring-1 ring-stone-200'
              }`}
          >
            All tools
          </button>
          <button
            type="button"
            data-testid="product-filter-low-stock"
            aria-pressed={lowStockOnly}
            onClick={() => setLowStockOnly(true)}
            className={`min-h-9 rounded-full px-3 text-xs font-medium ${lowStockOnly ? 'bg-amber-600 text-white' : 'bg-white text-stone-600 ring-1 ring-stone-200'
              }`}
          >
            Low stock{lowStockCount > 0 ? ` (${lowStockCount})` : ''}
          </button>
        </div>
      )}

      {adding && (
        <ProductForm
          onCancel={() => setAdding(false)}
          onSaved={() => {
            setAdding(false)
            onChange()
          }}
        />
      )}

      {allProducts.length === 0 && !adding && (
        <div data-testid="my-products-empty">
          <EmptyState
            title="No tools yet"
            description="Add your first farm tool so farmers in your district can find it."
          />
        </div>
      )}

      {allProducts.length > 0 && products.length === 0 && (
        <div data-testid="my-products-low-stock-empty">
          <EmptyState
            title="No tools are low on stock"
            description="Every published tool is above its low-stock threshold right now."
          />
        </div>
      )}

      <ul className="space-y-1">
        {products.map((product) => (
          <li key={product.id}>
            <OwnerProductRow product={product} onToggle={() => void toggle(product)} onChanged={onChange} />
          </li>
        ))}
      </ul>
    </section>
  )
}

function OwnerProductRow({
  product,
  onToggle,
  onChanged,
}: {
  product: Product
  onToggle: () => void
  onChanged: () => void
}) {
  const [editing, setEditing] = useState(false)

  return (
    <div className="rounded-lg bg-stone-50 p-2" data-testid="owner-product-row" data-product-id={product.id} data-status={product.status}>
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="truncate text-xs font-semibold text-stone-900" data-testid="owner-product-name">
            {product.name}
          </p>
          <p className="text-[11px] text-stone-600" data-testid="owner-product-price">
            {formatINR(product.price_per_unit)} per {product.unit_label}
          </p>
          <p className="text-[11px] text-stone-600" data-testid="owner-product-stock">
            {product.stock_units} {product.unit_label}
            {product.stock_units === 1 ? '' : 's'} in stock
          </p>
          {product.low_stock && (
            <span
              className="mt-1 inline-block rounded-full bg-amber-100 px-2 py-0.5 text-[11px] font-semibold text-amber-900 ring-1 ring-inset ring-amber-300"
              data-testid="low-stock-badge"
            >
              Low stock
            </span>
          )}
        </div>
        <ProductStatusChip status={product.status} />
      </div>
      {!editing && (
        <div className="mt-1 flex gap-2">
          <Button
            variant="secondary"
            className="min-h-9 flex-1 px-2 text-[11px]"
            data-testid="edit-product"
            onClick={() => setEditing(true)}
          >
            Edit
          </Button>
          <Button
            variant="ghost"
            className="min-h-9 flex-1 px-2 text-[11px]"
            data-testid={product.status === 'published' ? 'pause-product' : 'publish-product'}
            onClick={onToggle}
          >
            {product.status === 'published' ? 'Pause' : 'Publish'}
          </Button>
        </div>
      )}
      {editing && (
        <ProductForm
          product={product}
          onCancel={() => setEditing(false)}
          onSaved={() => {
            setEditing(false)
            onChanged()
          }}
        />
      )}
    </div>
  )
}

function ProductForm({
  product,
  onSaved,
  onCancel,
}: {
  product?: Product
  onSaved: () => void
  onCancel: () => void
}) {
  const [name, setName] = useState(product?.name ?? '')
  const [price, setPrice] = useState(product?.price_per_unit ?? '')
  const [unit, setUnit] = useState(product?.unit_label ?? 'piece')
  const [stock, setStock] = useState(product ? String(product.stock_units) : '')
  // Optional whole-unit alert level. ``null`` = no threshold; 0 = alert only at zero.
  const [threshold, setThreshold] = useState(
    product?.low_stock_threshold != null ? String(product.low_stock_threshold) : '',
  )
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // Mirror the API's rules so a mistake is caught before the request is sent.
  const priceValue = Number(price || 0)
  const stockValue = Number(stock)
  const priceBad = price !== '' && !(priceValue > 0)
  const stockBad = stock !== '' && (!Number.isInteger(stockValue) || stockValue < 0)
  const thresholdValue = threshold === '' ? null : Number(threshold)
  const thresholdBad =
    threshold !== '' && (!Number.isInteger(thresholdValue) || (thresholdValue as number) < 0)

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    if (busy) return
    if (priceBad || stockBad) return
    if (thresholdBad) return
    setBusy(true)
    setError(null)
    try {
      const body: ProductWritePayload = {
        name: name.trim(),
        price_per_unit: price,
        unit_label: unit.trim(),
        stock_units: stockValue,
        low_stock_threshold: thresholdValue,
        category: 'farm_tool',
        description: null,
      }
      if (product) await api.updateProduct(product.id, body)
      else await api.createProduct(body)
      onSaved()
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : 'Could not save the tool.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <form onSubmit={submit} className="mt-1 space-y-2 rounded-lg border border-stone-200 bg-white p-2" data-testid="product-form">
      {error && <ErrorBanner message={error} onDismiss={() => setError(null)} />}

      <Field label="Tool name">
        <Input
          required
          maxLength={160}
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder="Steel hoe"
          data-testid="product-name-input"
        />
      </Field>

      <div className="grid grid-cols-[1fr_7rem] gap-2">
        <Field
          label="Price (₹ per unit)"
          error={priceBad ? 'Enter a price above zero' : undefined}
        >
          <Input
            required
            type="number"
            inputMode="decimal"
            min="0.01"
            step="0.01"
            value={price}
            onChange={(e) => setPrice(e.target.value)}
            placeholder="450.00"
            data-testid="product-price-input"
          />
        </Field>
        <Field label="Selling unit">
          <Input
            required
            maxLength={40}
            value={unit}
            onChange={(e) => setUnit(e.target.value)}
            placeholder="piece"
            data-testid="product-unit-input"
          />
        </Field>
      </div>

      <Field
        label="Stock (whole units)"
        hint="How many units you have. It can be zero — the tool shows as out of stock."
        error={stockBad ? 'Stock must be a whole number, zero or more' : undefined}
      >
        <Input
          required
          type="number"
          inputMode="numeric"
          min="0"
          step="1"
          value={stock}
          onChange={(e) => setStock(e.target.value)}
          placeholder="12"
          data-testid="product-stock-input"
        />
      </Field>

      <Field
        label="Low-stock alert (optional)"
        hint="Show “Low stock” when available units reach this number. Leave blank to turn it off; 0 alerts only at zero."
        error={thresholdBad ? 'Enter a whole number, zero or more' : undefined}
      >
        <Input
          type="number"
          inputMode="numeric"
          min="0"
          step="1"
          value={threshold}
          onChange={(e) => setThreshold(e.target.value)}
          placeholder="e.g. 2"
          data-testid="product-threshold-input"
        />
      </Field>

      <div className="flex gap-2">
        <Button
          variant="secondary"
          type="button"
          className="min-h-10 flex-1 px-2 text-xs"
          onClick={onCancel}
          data-testid="product-cancel"
        >
          Cancel
        </Button>
        <Button
          type="submit"
          className="min-h-10 flex-1 px-2 text-xs"
          disabled={busy || priceBad || stockBad || thresholdBad}
          data-testid="product-save"
        >
          {busy ? 'Saving…' : product ? 'Save tool' : 'Add tool'}
        </Button>
      </div>
    </form>
  )
}

// --- Farm supplies (farmer catalog) -----------------------------------------

export function FarmSuppliesPanel() {
  const [district, setDistrict] = useState('')
  const products = useQuery(
    () => api.catalogProducts({ district: district || undefined, limit: 100 }),
    [district],
  )
  const items = products.data?.items ?? []
  const districts = useQuery(() => api.districts(), [])

  return (
    <div data-testid="farm-supplies">
      <div className="mb-3 grid grid-cols-1 gap-2">
        <Select
          aria-label="District"
          value={district}
          onChange={(e) => setDistrict(e.target.value)}
          data-testid="supplies-district-filter"
        >
          <option value="">All districts</option>
          {(districts.data ?? DISTRICTS).map((d) => (
            <option key={d} value={d}>
              {titleCase(d)}
            </option>
          ))}
        </Select>
      </div>

      <p className="-mt-2 mb-3 text-xs text-stone-600">
        Tools from shops on KRISHIMA. Out-of-stock tools are listed, so you can see what a shop
        usually sells.
      </p>

      {products.error && <ErrorBanner message={products.error.userMessage} onRetry={products.reload} />}
      {products.loading && !products.data && <Loading label="Loading farm supplies…" />}

      {!products.loading && products.data && items.length === 0 && (
        <div data-testid="supplies-empty">
          <EmptyState
            title="No tools found"
            description={
              district
                ? 'No shop in this district has published tools right now. Try another district.'
                : 'No shop has published tools yet.'
            }
          />
        </div>
      )}

      <ul className="space-y-2">
        {items.map((product) => (
          <li key={product.id}>
            <CatalogProduct product={product} onOrdered={products.reload} />
          </li>
        ))}
      </ul>
    </div>
  )
}

// --- shop orders (farmer) ----------------------------------------------------

/** One catalog product, with the farmer's order action when it is actually in stock. */
function CatalogProduct({ product, onOrdered }: { product: Product; onOrdered: () => void }) {
  const [ordering, setOrdering] = useState(false)

  return (
    <div
      className="rounded-lg bg-white p-2 ring-1 ring-stone-200"
      data-testid="supply-product"
      data-product-id={product.id}
      data-in-stock={product.in_stock ? 'yes' : 'no'}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="truncate text-sm font-semibold text-stone-900" data-testid="supply-name">
            {product.name}
          </p>
          <p className="truncate text-[11px] text-stone-600" data-testid="supply-shop">
            {product.shop_name ?? 'A shop'} · {titleCase(product.district)}
          </p>
        </div>
        <AvailabilityLabel inStock={product.in_stock} />
      </div>
      <p className="mt-0.5 text-xs text-stone-800" data-testid="supply-price">
        {formatINR(product.price_per_unit)} per {product.unit_label}
      </p>
      {/* Ordering is offered only for a published product that has units to promise. */}
      {product.in_stock && !ordering && (
        <Button
          variant="secondary"
          className="mt-1 min-h-9 w-full px-2 text-[11px]"
          data-testid="request-order"
          onClick={() => setOrdering(true)}
        >
          Request order
        </Button>
      )}
      {ordering && (
        <OrderRequestForm
          product={product}
          onCancel={() => setOrdering(false)}
          onDone={() => {
            setOrdering(false)
            onOrdered()
          }}
        />
      )}
    </div>
  )
}

/**
 * Request a whole number of units of one in-stock tool.
 *
 * The subtotal is previewed as ``units × price`` and the server recomputes it, so the preview
 * is never authoritative. A stable idempotency key per (product, units) submission means a
 * retry after a network failure returns the original order instead of creating a second one.
 */
function OrderRequestForm({
  product,
  onDone,
  onCancel,
}: {
  product: Product
  onDone: () => void
  onCancel: () => void
}) {
  const [units, setUnits] = useState('1')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  // One key for this product, reused across retries of the same submission.
  const [key] = useState(() => `shop-${product.id}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`)

  const count = Number(units)
  const valid = Number.isInteger(count) && count > 0 && count <= product.stock_units
  const subtotal = (Number(product.price_per_unit) * (valid ? count : 0)).toFixed(2)

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    if (busy || !valid) return
    setBusy(true)
    setError(null)
    try {
      await api.requestShopOrder(product.id, {
        quantity_units: count,
        idempotency_key: key,
      })
      onDone()
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : 'Could not place the order.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <form
      onSubmit={submit}
      className="mt-1 space-y-2 rounded-lg border border-stone-200 bg-white p-2"
      data-testid="order-form"
    >
      {error && <ErrorBanner message={error} onDismiss={() => setError(null)} />}
      <Field
        label={`How many ${product.unit_label}s?`}
        hint={`${product.stock_units} in stock · ${formatINR(product.price_per_unit)} each`}
      >
        <Input
          required
          type="number"
          inputMode="numeric"
          min="1"
          max={String(product.stock_units)}
          step="1"
          value={units}
          onChange={(e) => setUnits(e.target.value)}
          data-testid="order-units-input"
        />
      </Field>
      <p className="text-xs text-stone-700">
        Subtotal: <strong data-testid="order-subtotal">{valid ? formatINR(subtotal) : '—'}</strong>
        {valid && (
          <span className="text-stone-500">
            {' '}
            ({count} × {formatINR(product.price_per_unit)})
          </span>
        )}
      </p>
      <p className="text-[11px] text-stone-500">
        Stock is reserved once the shop confirms your request. Pay at pickup.
      </p>
      <div className="flex gap-2">
        <Button
          variant="secondary"
          type="button"
          className="min-h-9 flex-1 px-2 text-[11px]"
          onClick={onCancel}
          data-testid="order-cancel"
        >
          Cancel
        </Button>
        <Button
          type="submit"
          className="min-h-9 flex-1 px-2 text-[11px]"
          disabled={busy || !valid}
          data-testid="order-submit"
        >
          {busy ? 'Sending…' : 'Send request'}
        </Button>
      </div>
    </form>
  )
}

/** The farmer's own supply orders, newest first. */
export function MySupplyOrdersPanel() {
  const orders = useQuery(() => api.shopOrders({ view: 'farmer', limit: 100 }), [])
  const [error, setError] = useState<string | null>(null)
  const items = orders.data?.items ?? []

  async function cancel(order: ShopOrder) {
    setError(null)
    try {
      await api.cancelShopOrder(order.id, 'farmer')
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : 'Could not cancel the order.')
    }
    // Refresh either way: a conflict means our copy was stale.
    orders.reload()
  }

  return (
    <div data-testid="my-supply-orders">
      {error && (
        <div role="alert" className="mb-2 rounded bg-red-50 p-2 text-[11px] text-red-900" data-testid="supply-order-error">
          {error}
        </div>
      )}
      {orders.error && <ErrorBanner message={orders.error.userMessage} onRetry={orders.reload} />}
      {orders.loading && !orders.data && <Loading label="Loading your orders…" />}

      {!orders.loading && orders.data && items.length === 0 && (
        <div data-testid="supply-orders-empty">
          <EmptyState
            title="No orders yet"
            description="Request tools from Browse Supplies and they will appear here."
          />
        </div>
      )}

      <ul className="space-y-2">
        {items.map((order) => (
          <li key={order.id}>
            <div
              className="rounded-lg bg-white p-2 ring-1 ring-stone-200"
              data-testid="supply-order-row"
              data-order-id={order.id}
              data-status={order.status}
            >
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <p className="truncate text-sm font-semibold text-stone-900" data-testid="supply-order-product">
                    {order.quantity_units} × {order.product_name}
                  </p>
                  <p className="text-[11px] text-stone-600">{order.shop_name ?? 'Shop'}</p>
                  <p className="text-[11px] text-stone-700" data-testid="supply-order-total">
                    {formatINR(order.total_amount)} · {formatINR(order.price_per_unit)} per{' '}
                    {order.unit_label}
                  </p>
                  {order.status === 'confirmed' && (
                    <p className="text-[11px] text-leaf-800" data-testid="stock-reserved-note">
                      Stock reserved — collect from the shop
                    </p>
                  )}
                  {order.status === 'collected' && (
                    <p className="text-[11px] font-semibold text-stone-800" data-testid="pickup-complete">
                      Pickup complete
                    </p>
                  )}
                </div>
                <OrderStatusChip status={order.status} />
              </div>
              {(order.status === 'requested' || order.status === 'confirmed') && (
                <Button
                  variant="ghost"
                  className="mt-1 min-h-9 w-full px-2 text-[11px]"
                  data-testid="cancel-supply-order"
                  onClick={() => void cancel(order)}
                >
                  Cancel order
                </Button>
              )}
            </div>
          </li>
        ))}
      </ul>
    </div>
  )
}

/** The shop owner's incoming orders, with only the actions the API allows in each state. */
function IncomingOrders({ onChange }: { onChange: () => void }) {
  const orders = useQuery(() => api.shopOrders({ view: 'retailer', limit: 100 }), [])
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState<number | null>(null)
  const items = orders.data?.items ?? []

  async function act(order: ShopOrder, action: 'confirm' | 'decline' | 'cancel' | 'collect') {
    setError(null)
    setBusy(order.id)
    try {
      if (action === 'confirm') await api.confirmShopOrder(order.id)
      else if (action === 'decline') await api.declineShopOrder(order.id)
      else if (action === 'cancel') await api.cancelShopOrder(order.id, 'retailer')
      else await api.collectShopOrder(order.id)
    } catch (err) {
      // A stock conflict is the common case; show the server's reason.
      setError(err instanceof ApiError ? err.userMessage : `Could not ${action} the order.`)
    } finally {
      setBusy(null)
      // Always refresh: on success to show the new state, on failure because we were stale.
      orders.reload()
      onChange()
    }
  }

  return (
    <section className="mt-4" data-testid="incoming-orders">
      <h4 className="mb-2 text-sm font-bold text-stone-900">Incoming orders</h4>
      {error && (
        <div
          role="alert"
          className="mb-2 flex items-start gap-2 rounded bg-red-50 p-2 text-[11px] text-red-900"
          data-testid="incoming-order-error"
        >
          <p className="flex-1">{error}</p>
          <button
            type="button"
            className="grid min-h-6 min-w-6 place-items-center rounded font-semibold text-red-700"
            aria-label="Dismiss error"
            data-testid="incoming-order-error-dismiss"
            onClick={() => setError(null)}
          >
            ✕
          </button>
        </div>
      )}
      {orders.error && <ErrorBanner message={orders.error.userMessage} onRetry={orders.reload} />}
      {orders.loading && !orders.data && <Loading label="Loading orders…" />}

      {!orders.loading && orders.data && items.length === 0 && (
        <div data-testid="incoming-orders-empty">
          <EmptyState title="No orders yet" description="Orders from farmers will appear here." />
        </div>
      )}

      <ul className="space-y-2">
        {items.map((order) => (
          <li key={order.id}>
            <div
              className="rounded-lg bg-stone-50 p-2"
              data-testid="incoming-order-row"
              data-order-id={order.id}
              data-status={order.status}
            >
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <p className="truncate text-xs font-semibold text-stone-900" data-testid="incoming-order-product">
                    {order.quantity_units} × {order.product_name}
                  </p>
                  <p className="text-[11px] text-stone-600">
                    {order.farmer_name ?? 'A farmer'} · {formatINR(order.total_amount)}
                  </p>
                </div>
                <OrderStatusChip status={order.status} />
              </div>
              <div className="mt-1 flex flex-wrap gap-1">
                {order.status === 'requested' && (
                  <>
                    <Button
                      className="min-h-9 flex-1 px-2 text-[11px]"
                      data-testid="confirm-order"
                      disabled={busy === order.id}
                      onClick={() => void act(order, 'confirm')}
                    >
                      Confirm
                    </Button>
                    <Button
                      variant="ghost"
                      className="min-h-9 flex-1 px-2 text-[11px]"
                      data-testid="decline-order"
                      disabled={busy === order.id}
                      onClick={() => void act(order, 'decline')}
                    >
                      Decline
                    </Button>
                  </>
                )}
                {order.status === 'confirmed' && (
                  <>
                    <Button
                      className="min-h-9 flex-1 px-2 text-[11px]"
                      data-testid="collect-order"
                      disabled={busy === order.id}
                      onClick={() => void act(order, 'collect')}
                    >
                      Mark collected
                    </Button>
                    <Button
                      variant="ghost"
                      className="min-h-9 flex-1 px-2 text-[11px]"
                      data-testid="cancel-incoming-order"
                      disabled={busy === order.id}
                      onClick={() => void act(order, 'cancel')}
                    >
                      Cancel
                    </Button>
                  </>
                )}
              </div>
            </div>
          </li>
        ))}
      </ul>
    </section>
  )
}
