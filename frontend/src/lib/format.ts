/**
 * Display helpers.
 *
 * The API sends quantities and money as decimal *strings* to avoid float rounding.
 * These helpers only format for display and never feed a rounded value back to the
 * API — always submit the values the user typed.
 */

/** `"2000.000"` → `"2,000 kg"` */
export function formatKg(value: string | number): string {
  const n = Number(value)
  return `${n.toLocaleString('en-IN', { maximumFractionDigits: 3 })} kg`
}

/** `"500.000"` → `"500 kg"` with the same explicit lowercase unit (never "Kg"). */
export function formatQuantity(value: string | number): string {
  return formatKg(value)
}

/** `"18.50"` → `"₹18.50"` (INR, as sent by the API, unchanged). */
export function formatINR(value: string | number): string {
  const n = Number(value)
  return `₹${n.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
}

/** `"18.50"` → `"₹18.50 / kg"` */
export function formatPricePerKg(value: string): string {
  return `${formatINR(value)} / kg`
}

export function formatDate(iso: string | null | undefined): string {
  if (!iso) return '—'
  // Date-only values must not be shifted by timezone conversion: bookings, pickup
  // dates and work dates are calendar days, not instants.
  const d = /^\d{4}-\d{2}-\d{2}$/.test(iso) ? new Date(`${iso}T00:00:00`) : new Date(iso)
  return d.toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' })
}

/**
 * Instants (order events, shipment updates) are shown in **India time (IST)**, with
 * the zone spelled out so a user in another zone is not misled.
 */
export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return '—'
  return new Date(iso).toLocaleString('en-IN', {
    timeZone: 'Asia/Kolkata',
    day: 'numeric',
    month: 'short',
    hour: '2-digit',
    minute: '2-digit',
    hour12: true,
  })
}

/** Same instant, with an explicit "IST" marker, for timelines and notification lists. */
export function formatDateTimeIST(iso: string | null | undefined): string {
  if (!iso) return '—'
  return `${formatDateTime(iso)} IST`
}

/** `"18 Dec, 10:05 am"` plus the zone name for the reader (IST). */
export function formatDateTimeLong(iso: string | null | undefined): string {
  if (!iso) return '—'
  return new Date(iso).toLocaleString('en-IN', {
    timeZone: 'Asia/Kolkata',
    day: 'numeric',
    month: 'short',
    hour: '2-digit',
    minute: '2-digit',
    hour12: true,
  })
}

/** Show the farmer's original entry alongside the canonical kg value. */
export function formatEnteredQuantity(qty: string, unit: string): string {
  const n = Number(qty).toLocaleString('en-IN', { maximumFractionDigits: 3 })
  return `${n} ${unit}${Number(qty) === 1 ? '' : 's'}`
}

export function titleCase(s: string): string {
  return s.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase())
}

export function todayPlusDays(days: number): string {
  const d = new Date()
  d.setDate(d.getDate() + days)
  return d.toISOString().slice(0, 10)
}

/** Today as a local `YYYY-MM-DD` date (for date inputs; never shifted by timezone). */
export function todayLocal(): string {
  const d = new Date()
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}

/**
 * First and last day of the **current month in India time**, as `YYYY-MM-DD`.
 *
 * A farmer's books are kept against their own calendar day: at 20:00 UTC on the 31st it is
 * already the 1st in India, and the new month's view must start there.
 */
export function indiaMonthRange(now: Date = new Date()): { start: string; end: string } {
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Asia/Kolkata',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).formatToParts(now)
  const get = (t: string) => parts.find((p) => p.type === t)?.value ?? '01'
  const year = Number(get('year'))
  const month = Number(get('month'))
  const first = new Date(Date.UTC(year, month - 1, 1))
  const last = new Date(Date.UTC(year, month, 0)) // day 0 = last day of previous month
  const iso = (d: Date) => d.toISOString().slice(0, 10)
  return { start: iso(first), end: iso(last) }
}

/** Stock left as a percentage of the listed total, for the progress bar. */
export function availablePercent(available: string, total: string): number {
  const a = Number(available)
  const t = Number(total)
  if (!t || t <= 0) return 0
  return Math.max(0, Math.min(100, Math.round((a / t) * 100)))
}

/** `"0.75"` → `"₹0.75 / kg / day"` */
export function formatRatePerKgDay(value: string): string {
  return `${formatINR(value)} / kg / day`
}

/** `1` → `"1 night"`, `7` → `"7 nights"` (a half-open date range). */
export function formatNights(days: number): string {
  return `${days} ${days === 1 ? 'night' : 'nights'}`
}

/** `"2026-12-01"` + 7 → `"1 Dec – 8 Dec"` with the half-open rule spelled out. */
export function formatBookingRange(start: string, end: string): string {
  return `${formatDate(start)} → ${formatDate(end)}`
}

export function todayISO(): string {
  const d = new Date()
  return d.toISOString().slice(0, 10)
}

export function addDaysISO(iso: string, days: number): string {
  const d = new Date(`${iso}T00:00:00`)
  d.setDate(d.getDate() + days)
  return d.toISOString().slice(0, 10)
}

/** `"450.00"` → `"₹450.00 / day"` */
export function formatDailyRate(value: string): string {
  return `${formatINR(value)} / day`
}

/** Work dates for a half-open range, with the inclusive/exclusive rule made explicit. */
export function formatWorkDates(start: string, end: string): string {
  const nights = Math.round((Date.parse(end) - Date.parse(start)) / 86_400_000)
  return `${formatDate(start)} → ${formatDate(end)} (${nights} ${nights === 1 ? 'day' : 'days'})`
}

/** "harvesting" -> "Harvesting", "tractor_driving" -> "Tractor driving" */
export function formatSkill(s: string): string {
  return titleCase(s.replace(/_/g, ' '))
}

/** `"tractor"` → `"Tractor"`, `"seed_drill"` → `"Seed drill"` */
export function formatEquipmentType(t: string): string {
  return titleCase(t.replace(/_/g, ' '))
}

/** `3` → `"3 rental days"` (1 → "1 rental day"). */
export function formatRentalDays(days: number): string {
  return `${days} rental ${days === 1 ? 'day' : 'days'}`
}

/**
 * A pickup window as one line, both instants in India time.
 *
 * `2026-12-15T04:30:00Z` → `"15 Dec, 10:00 am – 1:00 pm IST"`. The zone marker is
 * printed once at the end because both ends are in the same zone.
 */
export function formatPickupWindow(from: string, to: string): string {
  const start = new Date(from)
  const end = new Date(to)
  const day = start.toLocaleDateString('en-IN', {
    timeZone: 'Asia/Kolkata',
    day: 'numeric',
    month: 'short',
  })
  const time = (d: Date) =>
    d
      .toLocaleTimeString('en-IN', {
        timeZone: 'Asia/Kolkata',
        hour: 'numeric',
        minute: '2-digit',
        hour12: true,
      })
      .toLowerCase()
  const endDay = end.toLocaleDateString('en-IN', {
    timeZone: 'Asia/Kolkata',
    day: 'numeric',
    month: 'short',
  })
  return day === endDay
    ? `${day}, ${time(start)} – ${time(end)} IST`
    : `${day}, ${time(start)} → ${formatDateTimeIST(to)}`
}

/**
 * A `datetime-local` input value for an instant, in India time.
 *
 * The farmer types a wall-clock time that means India time, so the form must both
 * display and submit in IST rather than the device's zone.
 */
export function toISTInputValue(iso: string | null | undefined): string {
  if (!iso) return ''
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Asia/Kolkata',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).formatToParts(new Date(iso))
  const get = (type: string) => parts.find((p) => p.type === type)?.value ?? '00'
  const hour = get('hour') === '24' ? '00' : get('hour')
  return `${get('year')}-${get('month')}-${get('day')}T${hour}:${get('minute')}`
}

/** A default `datetime-local` value a day from now, in India time. */
export function defaultPickupInput(hoursFromNow = 24): string {
  return toISTInputValue(new Date(Date.now() + hoursFromNow * 3_600_000).toISOString())
}

/**
 * Convert a `datetime-local` value the farmer typed (meaning India time) to a UTC
 * ISO instant. India is UTC+5:30 with no daylight saving, so this is a fixed offset.
 */
export function istInputToISO(value: string): string {
  if (!value) return ''
  return new Date(`${value}:00+05:30`).toISOString()
}
