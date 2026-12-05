import { useEffect, useRef } from 'react'
import type { ButtonHTMLAttributes, InputHTMLAttributes, ReactNode, SelectHTMLAttributes } from 'react'
import { useI18n } from '../i18n/context'
import { useVocab } from '../i18n/vocab'

// ---------- buttons ----------

type ButtonVariant = 'primary' | 'secondary' | 'danger' | 'ghost'

const BUTTON_STYLES: Record<ButtonVariant, string> = {
  primary: 'bg-leaf-600 text-white hover:bg-leaf-700 disabled:bg-leaf-300',
  secondary: 'bg-white text-leaf-800 border border-leaf-300 hover:bg-leaf-50',
  danger: 'bg-red-600 text-white hover:bg-red-700 disabled:bg-red-300',
  ghost: 'text-leaf-800 hover:bg-leaf-50',
}

/**
 * 44px minimum height (iOS/Android tap-target guidance) and an always-visible
 * focus ring, so a keyboard or switch-control user can see where they are.
 */
export function Button({
  variant = 'primary',
  className = '',
  children,
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: ButtonVariant }) {
  return (
    <button
      className={`inline-flex min-h-11 items-center justify-center gap-2 rounded-lg px-4 py-2 text-sm font-semibold transition disabled:cursor-not-allowed ${BUTTON_STYLES[variant]} ${className}`}
      {...props}
    >
      {children}
    </button>
  )
}

/** A full-width, high-contrast button for the one primary action of a screen. */
export function PrimaryAction({
  children,
  className = '',
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement>) {
  return (
    <Button
      className={`min-h-12 w-full text-base shadow-sm ${className}`}
      {...props}
    >
      {children}
    </Button>
  )
}

// ---------- form fields ----------

export function Field({
  label,
  hint,
  error,
  children,
}: {
  label: string
  hint?: string
  error?: string
  children: ReactNode
}) {
  return (
    <label className="block">
      <span className="mb-1 block text-sm font-medium text-stone-700">{label}</span>
      {children}
      {hint && !error && <span className="mt-1 block text-xs text-stone-500">{hint}</span>}
      {error && (
        <span role="alert" className="mt-1 block text-xs font-medium text-red-700">
          {error}
        </span>
      )}
    </label>
  )
}

const CONTROL =
  'block w-full min-h-11 rounded-lg border border-stone-300 bg-white px-3 py-2 text-base text-stone-900 shadow-sm focus:border-leaf-500 focus:outline-none focus:ring-2 focus:ring-leaf-300 focus:ring-offset-1 disabled:bg-stone-100'

export function Input(props: InputHTMLAttributes<HTMLInputElement>) {
  const { className = '', ...rest } = props
  return <input className={`${CONTROL} ${className}`} {...rest} />
}

export function Select(props: SelectHTMLAttributes<HTMLSelectElement>) {
  const { className = '', children, ...rest } = props
  return (
    <select className={`${CONTROL} ${className}`} {...rest}>
      {children}
    </select>
  )
}

// ---------- badges ----------

const ORDER_TONES: Record<string, string> = {
  requested: 'bg-amber-100 text-amber-900 ring-amber-300',
  confirmed: 'bg-blue-100 text-blue-900 ring-blue-300',
  completed: 'bg-leaf-100 text-leaf-800 ring-leaf-300',
  cancelled: 'bg-stone-200 text-stone-700 ring-stone-300',
}

const SHIPMENT_TONES: Record<string, string> = {
  assigned: 'bg-indigo-100 text-indigo-900 ring-indigo-300',
  picked_up: 'bg-cyan-100 text-cyan-900 ring-cyan-300',
  in_transit: 'bg-violet-100 text-violet-900 ring-violet-300',
  delivered: 'bg-leaf-100 text-leaf-800 ring-leaf-300',
  cancelled: 'bg-stone-200 text-stone-700 ring-stone-300',
}

const APPLICATION_TONES: Record<string, string> = {
  applied: 'bg-amber-100 text-amber-900 ring-amber-300',
  hired: 'bg-leaf-100 text-leaf-800 ring-leaf-300',
  rejected: 'bg-red-100 text-red-800 ring-red-300',
  withdrawn: 'bg-stone-200 text-stone-700 ring-stone-300',
}

const BOOKING_TONES: Record<string, string> = {
  requested: 'bg-amber-100 text-amber-900 ring-amber-300',
  confirmed: 'bg-leaf-100 text-leaf-800 ring-leaf-300',
  cancelled: 'bg-stone-200 text-stone-700 ring-stone-300',
}

export function StatusBadge({
  status,
  kind = 'order',
}: {
  status: string
  kind?: 'order' | 'shipment' | 'booking' | 'application'
}) {
  const { status: statusLabel } = useVocab()
  const tones =
    kind === 'order'
      ? ORDER_TONES
      : kind === 'shipment'
        ? SHIPMENT_TONES
        : kind === 'application'
          ? APPLICATION_TONES
          : BOOKING_TONES
  const tone = tones[status] ?? 'bg-stone-100 text-stone-700 ring-stone-200'
  return (
    <span
      className={`inline-flex max-w-full items-center rounded-full px-2.5 py-1 text-xs font-semibold ring-1 ring-inset ${tone}`}
    >
      {statusLabel(status)}
    </span>
  )
}

// ---------- states ----------

export function Loading({ label }: { label?: string }) {
  const { t } = useI18n()
  return (
    <div className="flex items-center justify-center gap-3 py-12 text-stone-600" role="status" aria-live="polite">
      <span className="h-5 w-5 animate-spin rounded-full border-2 border-leaf-500 border-t-transparent" />
      <span className="text-sm">{label ?? t('common.loading')}</span>
    </div>
  )
}

export function EmptyState({
  title,
  description,
  action,
}: {
  title: string
  description: string
  action?: ReactNode
}) {
  return (
    <div className="rounded-xl border border-dashed border-stone-300 bg-white px-5 py-8 text-center">
      <p className="text-base font-semibold text-stone-800">{title}</p>
      <p className="mx-auto mt-1 max-w-sm text-sm text-stone-600">{description}</p>
      {action && <div className="mt-4 flex justify-center">{action}</div>}
    </div>
  )
}

export function ErrorBanner({
  message,
  onRetry,
  onDismiss,
  retryLabel,
}: {
  message: string
  onRetry?: () => void
  onDismiss?: () => void
  retryLabel?: string
}) {
  const { t } = useI18n()
  return (
    <div role="alert" className="mb-4 rounded-lg border border-red-200 bg-red-50 p-3">
      <div className="flex items-start gap-3">
        <span aria-hidden className="mt-0.5 text-red-600">
          ⚠
        </span>
        <p className="flex-1 text-sm leading-relaxed text-red-900">{message}</p>
        {onDismiss && (
          <button
            aria-label={t('common.dismiss')}
            className="grid min-h-11 min-w-11 place-items-center text-red-500 hover:text-red-700"
            onClick={onDismiss}
          >
            ✕
          </button>
        )}
      </div>
      {onRetry && (
        <div className="mt-2 pl-6">
          <Button
            variant="secondary"
            className="!border-red-300 !text-red-800 hover:!bg-red-100"
            onClick={onRetry}
          >
            {retryLabel ?? t('common.retry')}
          </Button>
        </div>
      )}
    </div>
  )
}

export function SuccessBanner({ message, onDismiss }: { message: string; onDismiss?: () => void }) {
  const { t } = useI18n()
  return (
    <div role="status" className="mb-4 flex items-start gap-3 rounded-lg border border-leaf-200 bg-leaf-50 p-3">
      <span aria-hidden className="mt-0.5 text-leaf-700">
        ✓
      </span>
      <p className="flex-1 text-sm text-leaf-900">{message}</p>
      {onDismiss && (
        <button
          aria-label={t('common.dismiss')}
          className="grid min-h-11 min-w-11 place-items-center text-leaf-600 hover:text-leaf-800"
          onClick={onDismiss}
        >
          ✕
        </button>
      )}
    </div>
  )
}

// ---------- layout ----------

export function Card({ children, className = '' }: { children: ReactNode; className?: string }) {
  return (
    <div className={`rounded-xl border border-stone-200 bg-white p-4 shadow-sm ${className}`}>
      {children}
    </div>
  )
}

export function SectionTitle({ children, action }: { children: ReactNode; action?: ReactNode }) {
  return (
    <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
      <h2 className="min-w-0 text-lg font-bold text-stone-900">{children}</h2>
      {action}
    </div>
  )
}

/** Bottom sheet on mobile, centred dialog on larger screens.
 *
 * ``inline`` renders the same content as a normal page block instead of a full-screen
 * overlay. The deep-linked order route uses it so the app header (profile menu, Give
 * feedback) stays reachable — an overlay there would cover the header.
 */
export function Sheet({
  open,
  title,
  onClose,
  children,
  inline = false,
}: {
  open: boolean
  title: string
  onClose: () => void
  children: ReactNode
  inline?: boolean
}) {
  const { t } = useI18n()
  const lastFocused = useRef<HTMLElement | null>(null)
  const panel = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!open || inline) return
    // The opening control (the menu item) is usually gone by now, so fall back to
    // the body; focus inside the dialog also makes Escape work straight away.
    lastFocused.current = document.activeElement instanceof HTMLElement ? document.activeElement : null
    panel.current?.focus()

    function onKey(e: KeyboardEvent) {
      if (e.key === 'Escape') {
        e.stopPropagation()
        onClose()
      }
    }
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('keydown', onKey)
      lastFocused.current?.focus?.()
    }
  }, [open, inline, onClose])

  if (!open) return null
  if (inline) {
    return (
      <section aria-label={title} className="rounded-xl border border-stone-200 bg-white p-4 shadow-sm">
        <div className="mb-3 flex items-center justify-between gap-2">
          <h3 className="min-w-0 truncate text-lg font-bold text-stone-900">{title}</h3>
          <button
            aria-label={t('common.close')}
            className="grid min-h-11 min-w-11 place-items-center rounded-lg text-stone-500 hover:bg-stone-100 hover:text-stone-800"
            onClick={onClose}
          >
            ✕
          </button>
        </div>
        {children}
      </section>
    )
  }
  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center bg-black/40" onClick={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        aria-label={title}
        ref={panel}
        tabIndex={-1}
        className="max-h-[92vh] w-full overflow-y-auto rounded-t-2xl bg-white p-4 pb-6 shadow-xl outline-none sm:max-w-lg sm:rounded-2xl sm:p-5"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="mb-3 flex items-center justify-between gap-2">
          <h3 className="min-w-0 truncate text-lg font-bold text-stone-900">{title}</h3>
          <button
            aria-label={t('common.close')}
            className="grid min-h-11 min-w-11 place-items-center rounded-lg text-stone-500 hover:bg-stone-100 hover:text-stone-800"
            onClick={onClose}
          >
            ✕
          </button>
        </div>
        {children}
      </div>
    </div>
  )
}

export function StockBar({ available, total }: { available: string; total: string }) {
  const pct = total && Number(total) > 0 ? Math.max(0, Math.min(100, (Number(available) / Number(total)) * 100)) : 0
  return (
    <div className="mt-2">
      <div className="h-2 w-full overflow-hidden rounded-full bg-stone-200">
        <div className="h-full rounded-full bg-leaf-500" style={{ width: `${pct}%` }} />
      </div>
    </div>
  )
}

/**
 * Renders exactly one of: spinner, error, or content.
 *
 * Data-fetching screens previously rendered the spinner *and* the previous list
 * during a reload, so stale rows (and their action buttons) sat next to a "loading"
 * state. This makes the three states mutually exclusive.
 */
export function QueryBody<T>({
  query,
  loadingLabel,
  children,
}: {
  query: { data: T | null; loading: boolean; error: { userMessage: string } | null; reload: () => void }
  loadingLabel: string
  children: (data: T) => ReactNode
}) {
  const { t } = useI18n()
  if (query.loading) return <Loading label={loadingLabel ?? t('common.loading')} />
  if (query.error) return <ErrorBanner message={query.error.userMessage} onRetry={query.reload} />
  if (query.data === null) return null
  return <>{children(query.data)}</>
}
