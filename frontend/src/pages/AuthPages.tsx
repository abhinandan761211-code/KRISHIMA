import { useState } from 'react'
import type { FormEvent } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { ApiError } from '../api/client'
import { ALL_ROLES, dashboardsFor, type Role } from '../api/types'
import { useAuth } from '../auth/useAuth'
import { Button, ErrorBanner, Field, Input } from '../components/ui'
import { titleCase } from '../lib/format'

/** Roles a person can self-select at sign-up; all eight are accepted by the API. */
const SIGNUP_ROLES = ALL_ROLES

/** Preselected so the form is valid on first paint. */
const DEFAULT_ROLE: Role = 'farmer'

function landingPath(roles: Role[]) {
  return dashboardsFor(roles)[0]?.path ?? '/account'
}

export function LoginPage() {
  const { login, sessionExpired, clearSessionNotice } = useAuth()
  const navigate = useNavigate()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function onSubmit(e: FormEvent) {
    e.preventDefault()
    setError(null)
    setBusy(true)
    clearSessionNotice()
    try {
      const user = await login(email.trim(), password)
      navigate(landingPath(user.roles), { replace: true })
    } catch (err) {
      setError(
        err instanceof ApiError && err.code === 'expired'
          ? 'Incorrect email or password.'
          : err instanceof ApiError
            ? err.userMessage
            : 'Something went wrong.',
      )
    } finally {
      setBusy(false)
    }
  }

  return (
    <AuthLayout
      title="Sign in"
      subtitle="Sell your harvest, source produce, or run deliveries."
      footer={
        <>
          New to KRISHIMA?{' '}
          <Link className="font-semibold text-leaf-700 underline" to="/register">
            Create an account
          </Link>
        </>
      }
    >
      {sessionExpired && (
        <ErrorBanner message="Your session expired. Please sign in again to continue." />
      )}
      {error && <ErrorBanner message={error} />}
      <form onSubmit={onSubmit} className="space-y-4" noValidate>
        <Field label="Email">
          <Input
            type="email"
            autoComplete="email"
            required
            inputMode="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            placeholder="you@example.com"
          />
        </Field>
        <Field label="Password">
          <Input
            type="password"
            autoComplete="current-password"
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            placeholder="••••••••"
          />
        </Field>
        <Button type="submit" disabled={busy} className="w-full">
          {busy ? 'Signing in…' : 'Sign in'}
        </Button>
      </form>
    </AuthLayout>
  )
}

export function RegisterPage() {
  const { register } = useAuth()
  const navigate = useNavigate()
  const [name, setName] = useState('')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [roles, setRoles] = useState<Role[]>([DEFAULT_ROLE])
  const [error, setError] = useState<string | null>(null)
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({})
  const [busy, setBusy] = useState(false)

  function toggleRole(role: Role) {
    setRoles((current) => {
      if (current.includes(role)) {
        // Never leave the form with zero roles: tapping the only selected role is a
        // no-op rather than a silent deselect that fails validation on submit.
        return current.length === 1 ? current : current.filter((r) => r !== role)
      }
      // Tapping a different role *while only the default remains* means "actually, me
      // as this role" — otherwise choosing Worker silently keeps Farmer selected too
      // and sends the user to the wrong dashboard.
      if (current.length === 1 && current[0] === DEFAULT_ROLE) return [role]
      return [...current, role]
    })
  }

  async function onSubmit(e: FormEvent) {
    e.preventDefault()
    const errs: Record<string, string> = {}
    if (!name.trim()) errs.name = 'Please enter your name.'
    if (!email.trim()) errs.email = 'Please enter your email.'
    if (password.length < 8) errs.password = 'Password must be at least 8 characters.'
    if (roles.length === 0) errs.roles = 'Choose at least one role.'
    setFieldErrors(errs)
    if (Object.keys(errs).length > 0) return

    setError(null)
    setBusy(true)
    try {
      const user = await register({ name: name.trim(), email: email.trim(), password, roles })
      navigate(landingPath(user.roles), { replace: true })
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setError('That email is already registered. Try signing in instead.')
      } else {
        setError(err instanceof ApiError ? err.userMessage : 'Something went wrong.')
      }
    } finally {
      setBusy(false)
    }
  }

  return (
    <AuthLayout
      title="Create account"
      subtitle="One account can hold several roles — you can switch between them later."
      footer={
        <>
          Already registered?{' '}
          <Link className="font-semibold text-leaf-700 underline" to="/login">
            Sign in
          </Link>
        </>
      }
    >
      {error && <ErrorBanner message={error} />}
      <form onSubmit={onSubmit} className="space-y-4" noValidate>
        <Field label="Full name" error={fieldErrors.name}>
          <Input
            autoComplete="name"
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="Ramesh Kumar"
          />
        </Field>
        <Field label="Email" error={fieldErrors.email}>
          <Input
            type="email"
            autoComplete="email"
            inputMode="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            placeholder="you@example.com"
          />
        </Field>
        <Field label="Password" hint="At least 8 characters." error={fieldErrors.password}>
          <Input
            type="password"
            autoComplete="new-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        </Field>
        <fieldset>
          <legend className="mb-2 text-sm font-medium text-stone-700">I want to…</legend>
          <div className="grid grid-cols-2 gap-2">
            {SIGNUP_ROLES.map((role) => {
              const active = roles.includes(role)
              return (
                <button
                  type="button"
                  key={role}
                  aria-pressed={active}
                  onClick={() => toggleRole(role)}
                  className={`min-h-11 rounded-lg border px-3 py-2 text-left text-sm font-medium transition ${active
                      ? 'border-leaf-600 bg-leaf-50 text-leaf-800 ring-1 ring-leaf-500'
                      : 'border-stone-300 bg-white text-stone-700'
                    }`}
                >
                  {titleCase(role)}
                </button>
              )
            })}
          </div>
          {fieldErrors.roles && (
            <p role="alert" className="mt-1 text-xs font-medium text-red-600">
              {fieldErrors.roles}
            </p>
          )}
        </fieldset>
        <Button type="submit" disabled={busy} className="w-full">
          {busy ? 'Creating account…' : 'Create account'}
        </Button>
      </form>
    </AuthLayout>
  )
}

function AuthLayout({
  title,
  subtitle,
  children,
  footer,
}: {
  title: string
  subtitle: string
  children: React.ReactNode
  footer: React.ReactNode
}) {
  return (
    <div className="flex min-h-dvh flex-col justify-center bg-gradient-to-b from-leaf-50 to-stone-50 px-4 py-8">
      <div className="mx-auto w-full max-w-sm">
        <div className="mb-6 text-center">
          <span aria-hidden className="mx-auto mb-2 grid h-12 w-12 place-items-center rounded-2xl bg-leaf-600 text-2xl text-white">
            🌾
          </span>
          <h1 className="text-xl font-extrabold tracking-tight text-leaf-800">KRISHIMA</h1>
          <p className="text-xs text-stone-500">Agriculture marketplace</p>
        </div>
        <div className="rounded-2xl border border-stone-200 bg-white p-5 shadow-sm">
          <h2 className="text-xl font-bold text-stone-900">{title}</h2>
          <p className="mb-4 mt-1 text-sm text-stone-500">{subtitle}</p>
          {children}
        </div>
        <p className="mt-4 text-center text-sm text-stone-600">{footer}</p>
      </div>
    </div>
  )
}
