import { createContext, useContext } from 'react'
import type { Lang, MessageKey } from './strings'

export interface I18nState {
  lang: Lang
  /** Translate a key, with `{name}` placeholders substituted. */
  t: (key: MessageKey, vars?: Record<string, string | number>) => string
  setLang: (lang: Lang) => void
}

export const I18nContext = createContext<I18nState | null>(null)

/** Text for the current language. Must be used inside <I18nProvider>. */
export function useI18n(): I18nState {
  const ctx = useContext(I18nContext)
  if (!ctx) throw new Error('useI18n must be used inside <I18nProvider>')
  return ctx
}
