import { useI18n } from '../i18n/context'
import type { DeliveryProofType } from '../api/types'
import { formatDateTimeIST } from '../lib/format'

/**
 * Delivery proof (Phase 11): the optional note and photo the assigned transporter
 * attached when marking the shipment delivered.
 *
 * The photo is served from a **private** bucket through a short-lived signed URL, which
 * the API only issues to the farmer, the buyer and the assigned transporter on this
 * order. The buyer's receipt below is a separate action and is shown separately.
 */
export function DeliveryProofCard({ proof }: { proof: DeliveryProofType | null }) {
  const { t } = useI18n()
  if (!proof) return null
  return (
    <section
      className="rounded-lg border border-stone-200 bg-white p-3"
      data-testid="delivery-proof"
      data-proof-kind={proof.proof_kind}
    >
      <h4 className="mb-2 text-sm font-bold text-stone-800">{t('proof.title')}</h4>
      {proof.note && (
        <div className="mb-2">
          <p className="text-[11px] font-semibold uppercase tracking-wide text-stone-500">
            {t('proof.note')}
          </p>
          <p className="whitespace-pre-wrap text-sm text-stone-800" data-testid="proof-note">
            {proof.note}
          </p>
        </div>
      )}
      {proof.has_photo && (
        <div>
          <p className="mb-1 text-[11px] font-semibold uppercase tracking-wide text-stone-500">
            {t('proof.photo')}
          </p>
          {proof.photo_url ? (
            <a href={proof.photo_url} target="_blank" rel="noreferrer">
              <img
                src={proof.photo_url}
                alt={t('proof.photo')}
                data-testid="proof-photo"
                className="max-h-56 max-w-full rounded-lg border border-stone-200 object-contain"
              />
            </a>
          ) : (
            <p className="text-xs text-stone-500">{t('proof.none')}</p>
          )}
        </div>
      )}
      <p className="mt-2 text-xs text-stone-500">
        {formatDateTimeIST(proof.created_at)}
      </p>
    </section>
  )
}
