import { useI18n } from '../i18n/context'
import type { MessageKey } from '../i18n/strings'
import type { Role } from '../api/types'

/**
 * Localised vocabulary for API values.
 *
 * The API sends stable machine values (`requested`, `assign_transporter`,
 * `farmer`). These helpers map them to labels in the chosen language and fall
 * back to a humanised form for anything new, so an added status shows up as
 * readable text instead of a blank or a raw key.
 */
export function useVocab() {
  const { t } = useI18n()

  const role = (value: string): string => {
    const key = `role.${value}` as MessageKey
    const label = t(key)
    return label === key ? humanise(value) : label
  }

  const status = (value: string): string => {
    const key = `status.${value}` as MessageKey
    const label = t(key)
    return label === key ? humanise(value) : label
  }

  const action = (value: string | null | undefined): string => {
    if (!value) return t('action.none')
    const key = `action.${value}` as MessageKey
    const label = t(key)
    return label === key ? humanise(value) : label
  }

  const step = (value: string): string => {
    const key = `step.${value}` as MessageKey
    const label = t(key)
    return label === key ? humanise(value) : label
  }

  const dashboard = (value: Role): string => role(value)

  /** Issue categories (`delay`, `short_quantity`, `quality`, `other`). */
  const issueCategory = (value: string): string => {
    const key = ISSUE_CATEGORY_KEYS[value as keyof typeof ISSUE_CATEGORY_KEYS] ?? `issue.cat.${value}`
    const label = t(key as MessageKey)
    return label === (key as string) ? humanise(value) : label
  }

  /** Issue statuses (`open`, `responded`, `closed`). */
  const issueStatus = (value: string): string => {
    const key = ISSUE_STATUS_KEYS[value as keyof typeof ISSUE_STATUS_KEYS] ?? `issue.status.${value}`
    const label = t(key as MessageKey)
    return label === (key as string) ? humanise(value) : label
  }

  return { role, status, action, step, dashboard, issueCategory, issueStatus }
}

/** Stable API values to message keys, so no call site has to build a key string. */
const ISSUE_CATEGORY_KEYS = {
  delay: 'issue.cat.delay',
  short_quantity: 'issue.cat.short_quantity',
  quality: 'issue.cat.quality',
  other: 'issue.cat.other',
} as const satisfies Record<string, MessageKey>

const ISSUE_STATUS_KEYS = {
  open: 'issue.status.open',
  responded: 'issue.status.responded',
  closed: 'issue.status.closed',
} as const satisfies Record<string, MessageKey>

export const ISSUE_CATEGORIES = Object.keys(ISSUE_CATEGORY_KEYS) as (keyof typeof ISSUE_CATEGORY_KEYS)[]

/** `in_transit` → `In transit` — the fallback when a key has no translation yet. */
export function humanise(value: string): string {
  const s = value.replace(/_/g, ' ')
  return s.charAt(0).toUpperCase() + s.slice(1)
}
