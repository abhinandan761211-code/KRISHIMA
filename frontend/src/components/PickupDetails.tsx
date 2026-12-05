import { useState } from 'react'
import { api, ApiError } from '../api/client'
import type { PickupDetails, Shipment } from '../api/types'
import { Button, ErrorBanner, Field, Input } from './ui'
import { defaultPickupInput, formatPickupWindow, istInputToISO, toISTInputValue } from '../lib/format'
import { useI18n } from '../i18n/context'

/**
 * Pickup details for one order (Phase 8A).
 *
 * - The owning farmer gets an editor, available until the goods are picked up.
 * - The assigned transporter and the buyer get a read-only card.
 *
 * The farmer types an India wall-clock window (`datetime-local`); it is converted to
 * an instant on submit and back to India time for display, so a phone set to another
 * zone can never shift the agreed window.
 */
export function PickupDetailsCard({
  orderId,
  details,
  orderStatus,
  shipment,
  isFarmer,
  onSaved,
}: {
  orderId: number
  details: PickupDetails | null
  orderStatus: string
  shipment: Shipment | null
  isFarmer: boolean
  onSaved: () => void
}) {
  const { t } = useI18n()
  const [editing, setEditing] = useState(false)

  if (orderStatus === 'cancelled') {
    return (
      <p className="rounded-lg bg-stone-100 p-3 text-sm text-stone-700">{t('pickup.cancelled')}</p>
    )
  }

  // The API only accepts edits for a confirmed order before pickup.
  const canEdit =
    isFarmer && orderStatus === 'confirmed' && (!shipment || shipment.status === 'assigned')

  if (editing && canEdit) {
    return (
      <PickupForm
        orderId={orderId}
        details={details}
        onCancel={() => setEditing(false)}
        onSaved={() => {
          setEditing(false)
          onSaved()
        }}
      />
    )
  }

  return (
    <div className="rounded-lg border border-leaf-200 bg-leaf-50/60 p-3" data-testid="pickup-card">
      <div className="flex items-start justify-between gap-2">
        <p className="text-sm font-bold text-stone-900">{t('pickup.title')}</p>
        {canEdit && (
          <button
            type="button"
            className="min-h-9 rounded-md px-2 text-xs font-semibold text-leaf-700 hover:bg-leaf-100"
            onClick={() => setEditing(true)}
            data-testid="pickup-edit"
          >
            {details ? t('pickup.editCta') : t('pickup.setCta')}
          </button>
        )}
      </div>

      {details ? (
        <dl className="mt-2 space-y-1.5 text-sm" data-testid="pickup-values">
          <div>
            <dt className="text-[11px] uppercase tracking-wide text-stone-500">{t('pickup.window')}</dt>
            <dd className="font-semibold text-stone-900" data-testid="pickup-window">
              {formatPickupWindow(details.pickup_from, details.pickup_to)}
            </dd>
          </div>
          <div>
            <dt className="text-[11px] uppercase tracking-wide text-stone-500">{t('pickup.address')}</dt>
            <dd className="font-medium text-stone-800" data-testid="pickup-address-value">
              {details.address}
            </dd>
          </div>
          {details.contact_note && (
            <div>
              <dt className="text-[11px] uppercase tracking-wide text-stone-500">{t('pickup.contact')}</dt>
              <dd className="font-medium text-stone-800" data-testid="pickup-contact-value">
                {details.contact_note}
              </dd>
            </div>
          )}
        </dl>
      ) : (
        <p className="mt-1 text-sm text-stone-600" data-testid="pickup-none">
          {isFarmer ? t('pickup.noneFarmer') : t('pickup.none')}
        </p>
      )}

      {isFarmer && !canEdit && shipment && shipment.status !== 'assigned' && (
        <p className="mt-2 text-xs text-stone-500">{t('pickup.locked')}</p>
      )}
    </div>
  )
}

/** The set/edit form. Used for the first write and every later edit. */
export function PickupForm({
  orderId,
  details,
  onSaved,
  onCancel,
}: {
  orderId: number
  details: PickupDetails | null
  onSaved: () => void
  onCancel?: () => void
}) {
  const { t } = useI18n()
  const [from, setFrom] = useState(() => toISTInputValue(details?.pickup_from) || defaultPickupInput())
  const [to, setTo] = useState(() => toISTInputValue(details?.pickup_to) || defaultPickupInput(27))
  const [address, setAddress] = useState(details?.address ?? '')
  const [contact, setContact] = useState(details?.contact_note ?? '')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function save(e: React.FormEvent) {
    e.preventDefault()
    if (busy) return // ignore a double tap while the first save is in flight
    setError(null)
    const pickupFrom = istInputToISO(from)
    const pickupTo = istInputToISO(to)
    if (!pickupFrom || !pickupTo || new Date(pickupTo) <= new Date(pickupFrom)) {
      setError(t('pickup.invalid'))
      return
    }
    if (address.trim().length < 3) {
      setError(t('pickup.addressRequired'))
      return
    }
    setBusy(true)
    try {
      await api.setPickupDetails(orderId, {
        pickup_from: pickupFrom,
        pickup_to: pickupTo,
        address: address.trim(),
        contact_note: contact.trim() || null,
      })
      onSaved()
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : t('net.failed'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <form onSubmit={save} className="space-y-3 rounded-lg border border-stone-200 p-3" data-testid="pickup-form">
      <p className="text-sm font-bold text-stone-900">{t('pickup.title')}</p>
      {error && <ErrorBanner message={error} />}
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
        <Field label={t('pickup.from')} hint="India time (IST)">
          <Input
            type="datetime-local"
            required
            value={from}
            onChange={(e) => setFrom(e.target.value)}
            data-testid="pickup-from"
          />
        </Field>
        <Field label={t('pickup.to')} hint="India time (IST)">
          <Input
            type="datetime-local"
            required
            value={to}
            onChange={(e) => setTo(e.target.value)}
            data-testid="pickup-to"
          />
        </Field>
      </div>
      <Field label={t('pickup.address')}>
        <Input
          required
          value={address}
          onChange={(e) => setAddress(e.target.value)}
          placeholder={t('pickup.addressPlaceholder')}
          data-testid="pickup-address"
        />
      </Field>
      <Field label={t('pickup.contact')}>
        <Input
          value={contact}
          onChange={(e) => setContact(e.target.value)}
          placeholder={t('pickup.contactPlaceholder')}
          data-testid="pickup-contact"
        />
      </Field>
      <div className="flex gap-2">
        {onCancel && (
          <Button type="button" variant="secondary" className="flex-1" onClick={onCancel}>
            {t('common.cancel')}
          </Button>
        )}
        <Button type="submit" className="min-h-12 flex-1" disabled={busy} data-testid="pickup-save">
          {busy ? t('pickup.saving') : t('common.save')}
        </Button>
      </div>
    </form>
  )
}
