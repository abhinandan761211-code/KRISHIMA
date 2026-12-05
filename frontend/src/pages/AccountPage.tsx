import { Link } from 'react-router-dom'
import { useAuth } from '../auth/useAuth'
import { dashboardsFor } from '../api/types'
import { Card, SectionTitle } from '../components/ui'
import { formatDate, titleCase } from '../lib/format'

export function AccountPage() {
  const { user } = useAuth()
  if (!user) return null
  const dashboards = dashboardsFor(user.roles)

  return (
    <div className="space-y-4">
      <SectionTitle>Profile</SectionTitle>
      <Card>
        <p className="text-lg font-bold text-stone-900">{user.name}</p>
        <p className="text-sm text-stone-500">{user.email}</p>
        <p className="mt-1 text-xs text-stone-400">Member since {formatDate(user.created_at)}</p>
        <div className="mt-3">
          <p className="text-[11px] uppercase tracking-wide text-stone-400">Roles</p>
          <div className="mt-1 flex flex-wrap gap-1">
            {user.roles.map((r) => (
              <span key={r} className="rounded bg-leaf-50 px-2 py-0.5 text-xs font-medium text-leaf-800">
                {titleCase(r)}
              </span>
            ))}
          </div>
        </div>
        <p className="mt-3 text-xs text-stone-500">
          Your account ID is <span className="font-mono font-semibold text-stone-700">#{user.id}</span>. Share it
          with a farmer if they need to assign you a delivery.
        </p>
      </Card>

      <Card>
        <p className="mb-2 text-sm font-semibold text-stone-800">Your dashboards</p>
        {dashboards.length === 0 ? (
          <p className="text-sm text-stone-500">No dashboards for your roles in this phase.</p>
        ) : (
          <ul className="divide-y divide-stone-100">
            {dashboards.map((d) => (
              <li key={d.path}>
                <Link to={d.path} className="flex min-h-11 items-center justify-between py-2 text-sm">
                  <span className="font-medium text-stone-800">{d.label} dashboard</span>
                  <span aria-hidden className="text-leaf-600">→</span>
                </Link>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  )
}
