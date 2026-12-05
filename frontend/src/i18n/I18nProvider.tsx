import { useCallback, useEffect, useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import { I18nContext, type I18nState } from './context'
import {
  ENABLED_LANGUAGES,
  persistLang,
  storedLang,
  translate,
  type EnabledLang,
  type Lang,
} from './strings'

/**
 * Holds the interface language and keeps `<html lang>` in sync so screen readers and
 * the browser use the right language.
 *
 * English is currently the only enabled language: `storedLang()` always answers
 * `'en'` and `setLang` ignores anything that is not enabled, so an account that saved
 * Hindi sees the English UI without having its saved preference rewritten.
 */
export function I18nProvider({ children }: { children: ReactNode }) {
  const [lang, setLangState] = useState<Lang>(() => storedLang())
  useEffect(() => {
    document.documentElement.lang = lang
  }, [lang])
  const setLang = useCallback((next: Lang) => {
    // Ignore anything not currently enabled (English is the only one right now).
    if (!(ENABLED_LANGUAGES as readonly Lang[]).includes(next)) return
    persistLang(next as EnabledLang)
    setLangState(next)
  }, [])
  const t = useCallback<I18nState['t']>((key, vars) => translate(lang, key, vars), [lang])
  const value = useMemo<I18nState>(() => ({ lang, t, setLang }), [lang, t, setLang])
  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>
}
