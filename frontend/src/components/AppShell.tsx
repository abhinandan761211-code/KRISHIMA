import { useEffect, useRef, useState } from 'react'
import { Link, NavLink, useLocation, useNavigate } from 'react-router-dom'
import { useAuth } from '../auth/useAuth'
import { api } from '../api/client'
import { dashboardsFor } from '../api/types'
import { useQuery } from '../lib/useQuery'
import { useI18n } from '../i18n/context'
import { LANGUAGE_CHOICES_ENABLED } from '../i18n/strings'
import type { MessageKey } from '../i18n/strings'
import { useVocab } from '../i18n/vocab'
import { NotificationBell } from './NotificationBell'
import { FeedbackSheet } from './Feedback'
import { activeRole } from '../lib/activeRole'

function RoleSwitcher() {
  const { user } = useAuth()
  const { t } = useI18n()
  const { role: roleLabel } = useVocab()
  const navigate = useNavigate()
  const location = useLocation()
  const [open, setOpen] = useState(false)
  const [feedbackOpen, setFeedbackOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  // Staff roles live in the database (not the token). The menu is read-only; the API still
  // refuses the catalog to anyone without a staff role.
  const staff = useQuery(() => api.myStaffRoles(), [])

  useEffect(() => {
    function onClick(e: MouseEvent) {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', onClick)
    return () => document.removeEventListener('mousedown', onClick)
  }, [])

  if (!user) return null
  const dashboards = dashboardsFor(user.roles)
  const current = activeRole(location.pathname, user.roles)
  const currentRole = current ? roleLabel(current) : user.name.split(' ')[0]

  return (
    <div className="relative" ref={ref}>
      <button
        onClick={() => setOpen((o) => !o)}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={t('shell.accountMenu')}
        title={`${user.name} · ${currentRole}`}
        data-testid="profile-menu"
        className="flex min-h-11 items-center gap-1.5 rounded-lg border border-leaf-300 bg-white px-2 py-1.5 text-sm font-semibold text-leaf-800"
      >
        <span
          aria-hidden
          className="grid h-7 w-7 shrink-0 place-items-center rounded-full bg-leaf-600 text-xs font-bold text-white"
        >
          {user.name.trim().charAt(0).toUpperCase()}
        </span>
        <span aria-hidden className="text-xs">
          ▾
        </span>
      </button>
      {open && (
        <div
          role="menu"
          className="absolute right-0 z-40 mt-2 w-[min(17rem,calc(100vw-1.5rem))] overflow-hidden rounded-xl border border-stone-200 bg-white shadow-lg"
        >
          <div className="border-b border-stone-100 px-4 py-3">
            <p className="truncate text-sm font-semibold text-stone-900">{user.name}</p>
            <p className="truncate text-xs text-stone-500">{user.email}</p>
          </div>
          <div className="py-1">
            <p className="px-4 pb-1 pt-1 text-[11px] font-semibold uppercase tracking-wide text-stone-400">
              {t('shell.switchRole')}
            </p>
            {dashboards.map((d) => {
              const isActive = current === d.role
              return (
                <button
                  key={d.path}
                  role="menuitem"
                  data-testid={`switch-${d.role}`}
                  className={`flex w-full items-center justify-between px-4 py-2.5 text-left text-sm ${isActive ? 'bg-leaf-50 font-semibold text-leaf-800' : 'text-stone-700 hover:bg-stone-50'
                    }`}
                  onClick={() => {
                    setOpen(false)
                    navigate(d.path)
                  }}
                >
                  <span>{roleLabel(d.role)}</span>
                  {isActive && <span aria-hidden className="text-leaf-600">✓</span>}
                </button>
              )
            })}
            {dashboards.length === 0 && (
              <p className="px-4 py-2 text-xs text-stone-500">{t('shell.noDashboard')}</p>
            )}
          </div>
          <div className="border-t border-stone-100 py-1">
            <button
              role="menuitem"
              data-testid="open-feedback"
              className="block w-full px-4 py-2.5 text-left text-sm font-medium text-stone-700 hover:bg-stone-50"
              onClick={() => {
                setOpen(false)
                setFeedbackOpen(true)
              }}
            >
              💬 {t('shell.giveFeedback')}
            </button>
            <button
              role="menuitem"
              data-testid="open-my-feedback"
              className="block w-full px-4 py-2.5 text-left text-sm text-stone-700 hover:bg-stone-50"
              onClick={() => {
                setOpen(false)
                navigate('/feedback')
              }}
            >
              {t('feedback.mineLink')}
            </button>
            {user.support?.is_moderator && (
              <button
                role="menuitem"
                data-testid="open-moderation"
                className="block w-full px-4 py-2.5 text-left text-sm font-medium text-stone-800 hover:bg-stone-50"
                onClick={() => {
                  setOpen(false)
                  navigate('/moderation')
                }}
              >
                🛡️ Moderation
              </button>
            )}
            {user.support?.is_operator && (
              <button
                role="menuitem"
                data-testid="open-support"
                className="block w-full px-4 py-2.5 text-left text-sm font-medium text-leaf-800 hover:bg-leaf-50"
                onClick={() => {
                  setOpen(false)
                  navigate('/support')
                }}
              >
                🛟 {t('support.nav')}
              </button>
            )}
              {staff.data?.is_staff && (
                <button
                  role="menuitem"
                  data-testid="open-staff-schemes"
                  className="block w-full px-4 py-2.5 text-left text-sm font-medium text-stone-800 hover:bg-stone-50"
                  onClick={() => {
                    setOpen(false)
                    navigate('/staff/schemes')
                  }}
                >
                  📋 Schemes catalog
                </button>
              )}
          </div>
          <LogoutButton />
        </div>
      )}

      <FeedbackSheet
        open={feedbackOpen}
        onClose={() => setFeedbackOpen(false)}
        currentPath={location.pathname}
      />
    </div>
  )
}

function LogoutButton() {
  const { logout } = useAuth()
  const { t } = useI18n()
  const navigate = useNavigate()
  return (
    <button
      role="menuitem"
      className="block w-full border-t border-stone-100 px-4 py-3 text-left text-sm font-medium text-red-700 hover:bg-red-50"
      onClick={() => {
        logout()
        navigate('/login', { replace: true })
      }}
    >
      {t('shell.signOut')}
    </button>
  )
}

/**
 * Language chooser. Rendered only when more than one interface language is enabled;
 * with English alone there is nothing to choose, so the control stays out of the
 * header entirely (rather than showing a single dead button).
 */
function LanguageToggle() {
  const { lang, setLang, t } = useI18n()
  if (!LANGUAGE_CHOICES_ENABLED) return null
  return (
    <div
      role="group"
      aria-label={t('shell.language')}
      className="flex overflow-hidden rounded-lg border border-stone-300 bg-white"
    >
      {(['en', 'hi'] as const).map((code) => (
        <button
          key={code}
          onClick={() => setLang(code)}
          aria-pressed={lang === code}
          data-testid={`lang-${code}`}
          className={`min-h-11 px-2.5 text-xs font-bold ${lang === code ? 'bg-stone-800 text-white' : 'text-stone-600'
            }`}
        >
          {code === 'en' ? 'EN' : 'हिं'}
        </button>
      ))}
    </div>
  )
}

/**
 * Primary navigation for the **active role only**.
 *
 * On a 360 px screen a row of twelve links is unusable, so each role gets its own
 * short set; anything else is reachable from the role menu.
 */
const NAV_BY_ROLE: Record<string, { to: string; labelKey: MessageKey }[]> = {
  farmer: [
    { to: '/farmer', labelKey: 'nav.farm' },
    { to: '/market', labelKey: 'nav.market' },
    { to: '/storage', labelKey: 'nav.storage' },
    { to: '/equipment-rentals', labelKey: 'nav.rent' },
    { to: '/learn', labelKey: 'nav.learn' },
  ],
  buyer: [
    { to: '/market', labelKey: 'nav.market' },
    { to: '/orders', labelKey: 'nav.myOrders' },
    { to: '/storage', labelKey: 'nav.storage' },
    { to: '/learn', labelKey: 'nav.learn' },
  ],
  retailer: [
    { to: '/market', labelKey: 'nav.market' },
    { to: '/orders', labelKey: 'nav.myOrders' },
    { to: '/storage', labelKey: 'nav.storage' },
    { to: '/learn', labelKey: 'nav.learn' },
  ],
  transporter: [
    { to: '/transporter', labelKey: 'nav.deliveries' },
    { to: '/learn', labelKey: 'nav.learn' },
  ],
  warehouse_operator: [
    { to: '/warehouse', labelKey: 'nav.warehouse' },
    { to: '/learn', labelKey: 'nav.learn' },
  ],
  worker: [
    { to: '/worker', labelKey: 'nav.work' },
    { to: '/learn', labelKey: 'nav.learn' },
  ],
  equipment_owner: [
    { to: '/equipment-owner', labelKey: 'nav.equipment' },
    { to: '/learn', labelKey: 'nav.learn' },
  ],
  content_creator: [
    { to: '/creator', labelKey: 'nav.studio' },
    { to: '/learn', labelKey: 'nav.learn' },
  ],
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const { user } = useAuth()
  const { t } = useI18n()
  const { role: roleLabel } = useVocab()
  const location = useLocation()
  const current = user ? activeRole(location.pathname, user.roles) : null
  const items = current ? NAV_BY_ROLE[current] ?? [] : []

  return (
    <div className="flex min-h-dvh flex-col bg-stone-50">
      <header className="sticky top-0 z-30 border-b border-stone-200 bg-white/95 backdrop-blur">
        <div className="mx-auto flex max-w-5xl items-center justify-between gap-2 px-3 py-2 sm:px-4">
          <Link to="/" className="flex min-w-0 items-center gap-2" aria-label="KRISHIMA">
            <span aria-hidden className="grid h-8 w-8 shrink-0 place-items-center rounded-lg bg-leaf-600 text-lg text-white">
              🌾
            </span>
            <span className="hidden text-base font-extrabold tracking-tight text-leaf-800 min-[430px]:inline">
              KRISHIMA
            </span>
          </Link>
          <div className="flex min-w-0 shrink-0 items-center gap-1.5">
            {current && (
              <span
                data-testid="active-role-chip"
                className="shrink-0 whitespace-nowrap rounded-full bg-leaf-50 px-2 py-1 text-[11px] font-semibold text-leaf-800 ring-1 ring-leaf-200"
              >
                {roleLabel(current)}
              </span>
            )}
            <LanguageToggle />
            <NotificationBell />
            <RoleSwitcher />
          </div>
        </div>
        {items.length > 0 && (
          <nav aria-label="Primary" className="mx-auto flex max-w-5xl gap-1 overflow-x-auto px-2 pb-2">
            {items.map((n) => (
              <NavLink
                key={n.to}
                to={n.to}
                className={({ isActive }) =>
                  `flex min-h-11 flex-1 shrink-0 items-center justify-center whitespace-nowrap rounded-lg px-2.5 text-sm font-semibold transition ${isActive
                    ? 'bg-leaf-600 text-white'
                    : 'text-stone-700 hover:bg-leaf-50'
                  }`
                }
              >
                {t(n.labelKey)}
              </NavLink>
            ))}
          </nav>
        )}
      </header>
      <main className="mx-auto w-full max-w-5xl flex-1 px-3 py-4 pb-16 sm:px-4">{children}</main>
      <footer className="border-t border-stone-200 px-3 py-4 text-center text-xs text-stone-500">
        {t('global.footer')}
      </footer>
    </div>
  )
}
