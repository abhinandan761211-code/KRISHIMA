import { Navigate, Route, Routes, useLocation, useParams } from 'react-router-dom'
import type { ReactNode } from 'react'
import { AppShell } from './components/AppShell'
import { NotificationList } from './components/NotificationBell'
import { Button, EmptyState, Loading } from './components/ui'
import { useAuth } from './auth/useAuth'
import { api } from './api/client'
import { useQuery } from './lib/useQuery'
import { dashboardsFor, type Role } from './api/types'
import { useI18n } from './i18n/context'
import { useVocab } from './i18n/vocab'
import { LoginPage, RegisterPage } from './pages/AuthPages'
import { MarketplacePage, MyOrdersPage } from './pages/MarketPages'
import { BuyerWorkspacePage } from './pages/BuyerWorkspace'
import { FarmerPage } from './pages/FarmerPage'
import { OrderDetailSheet } from './components/OrderDetail'
import { TransporterPage } from './pages/TransporterPage'
import { AccountPage } from './pages/AccountPage'
import { StoragePage } from './pages/StoragePage'
import { WarehousePage } from './pages/WarehouseOperatorPage'
import { WorkerPage } from './pages/WorkerPage'
import { EquipmentRentalsPage } from './pages/EquipmentRentalsPage'
import { EquipmentOwnerPage } from './pages/EquipmentOwnerPage'
import { LearnFeedPage, MyPostsPage } from './pages/LearnPages'
import { ContentCreatorPage } from './pages/ContentCreatorPage'
import { MyFeedbackPage } from './components/Feedback'
import { ModerationPage } from './pages/ModerationPage'
import { SupportPage } from './pages/SupportPage'
import { StaffSchemesPage } from './pages/StaffSchemesPage'

function RequireAuth({ children }: { children: ReactNode }) {
  const { user, loading } = useAuth()
  const { t } = useI18n()
  const location = useLocation()
  if (loading) return <Loading label={t('common.loading')} />
  if (!user) return <Navigate to="/login" replace state={{ from: location.pathname }} />
  return <AppShell>{children}</AppShell>
}

/** Gate a route on roles, with a clear message when the account lacks them. */
function RequireRole({ anyOf, children }: { anyOf: Role[]; children: ReactNode }) {
  const { user } = useAuth()
  const { t } = useI18n()
  const { role: roleLabel } = useVocab()
  const has = anyOf.some((r) => user?.roles.includes(r))
  if (!has) {
    const available = dashboardsFor(user?.roles ?? [])
    return (
      <EmptyState
        title={t('shell.notAllowed')}
        description={t('shell.notAllowedBody', { need: anyOf.map(roleLabel).join(', ') })}
        action={
          available.length > 0 ? (
            <a className="font-semibold text-leaf-700 underline" href={available[0].path}>
              {t('shell.goTo', { role: roleLabel(available[0].role) })}
            </a>
          ) : undefined
        }
      />
    )
  }
  return <>{children}</>
}

function RequireSupportOperator({ children }: { children: ReactNode }) {
  // Presentation only: the API enforces the same rule for every support route.
  const { user } = useAuth()
  const { t } = useI18n()
  if (!user?.support?.is_operator) {
    return (
      <EmptyState
        title={t('support.forbidden')}
        description={t('support.forbiddenBody')}
        action={
          <a className="font-semibold text-leaf-700 underline" href="/">
            {t('shell.home')}
          </a>
        }
      />
    )
  }
  return <>{children}</>
}

function RequireModerator({ children }: { children: ReactNode }) {
  // Presentation only: the API checks MODERATOR_USER_IDS on every moderation route.
  const { user } = useAuth()
  if (!user?.support?.is_moderator) {
    return (
      <EmptyState
        title="Moderation is restricted"
        description="Only authorised moderators can review reports. Ask an administrator to add your account."
        action={
          <a className="font-semibold text-leaf-700 underline" href="/">
            Go to Learn
          </a>
        }
      />
    )
  }
  return <>{children}</>
}

/** Gate a staff-only page. Presentation only: every staff route re-checks on the server. */
function RequireStaff({ children }: { children: ReactNode }) {
  const staff = useQuery(() => api.myStaffRoles(), [])
  if (staff.loading) return <Loading />
  if (!staff.data?.is_staff) {
    return (
      <EmptyState
        title="Staff only"
        description="This page is for staff accounts. Ask an administrator if you need access."
        action={
          <a className="font-semibold text-leaf-700 underline" href="/">
            Go home
          </a>
        }
      />
    )
  }
  return <>{children}</>
}

/** Deep link into one order: `/orders/:orderId` opens the shared order sheet. */
function OrderDeepLink() {
  const { orderId } = useParams()
  const id = Number(orderId)
  const { t } = useI18n()
  if (!Number.isFinite(id) || id <= 0) {
    return <EmptyState title={t('order.loading')} description={t('net.failed')} />
  }
  return (
    <div className="py-2">
      <a href="/orders">
        <Button variant="secondary">{t('order.cancelBtn')}</Button>
      </a>
      {/* Inline, not an overlay: the app header (profile menu, Give feedback) must
          stay usable on a page that is its own route. */}
      <div className="mt-3">
        <OrderDetailSheet orderId={id} onClose={() => window.history.back()} inline />
      </div>
    </div>
  )
}

function Home() {
  const { user } = useAuth()
  const { t } = useI18n()
  const dashboards = dashboardsFor(user?.roles ?? [])
  if (dashboards.length > 0) return <Navigate to={dashboards[0].path} replace />
  return <EmptyState title="KRISHIMA" description={t('shell.noDashboard')} />
}

export function AppRoutes() {
  const { user } = useAuth()
  return (
    <Routes>
      <Route path="/login" element={user ? <Navigate to="/" replace /> : <LoginPage />} />
      <Route path="/register" element={user ? <Navigate to="/" replace /> : <RegisterPage />} />

      <Route
        path="/"
        element={
          <RequireAuth>
            <Home />
          </RequireAuth>
        }
      />
      <Route
        path="/account"
        element={
          <RequireAuth>
            <AccountPage />
          </RequireAuth>
        }
      />
      <Route
        path="/buyer"
        element={
          <RequireAuth>
            <RequireRole anyOf={['buyer', 'retailer']}>
              <BuyerWorkspacePage />
            </RequireRole>
          </RequireAuth>
        }
      />
      <Route
        path="/market"
        element={
          <RequireAuth>
            <RequireRole anyOf={['buyer', 'retailer']}>
              <MarketplacePage />
            </RequireRole>
          </RequireAuth>
        }
      />
      <Route
        path="/orders"
        element={
          <RequireAuth>
            <RequireRole anyOf={['buyer', 'retailer']}>
              <MyOrdersPage />
            </RequireRole>
          </RequireAuth>
        }
      />
      <Route
        path="/orders/:orderId"
        element={
          <RequireAuth>
            <RequireRole anyOf={['buyer', 'retailer', 'farmer']}>
              <OrderDeepLink />
            </RequireRole>
          </RequireAuth>
        }
      />
      <Route
        path="/notifications"
        element={
          <RequireAuth>
            <NotificationList />
          </RequireAuth>
        }
      />
      <Route
        path="/feedback"
        element={
          <RequireAuth>
            <MyFeedbackPage />
          </RequireAuth>
        }
      />
      <Route
        path="/moderation"
        element={
          <RequireAuth>
            <RequireModerator>
              <ModerationPage />
            </RequireModerator>
          </RequireAuth>
        }
      />
      <Route
        path="/support"
        element={
          <RequireAuth>
            <RequireSupportOperator>
              <SupportPage />
            </RequireSupportOperator>
          </RequireAuth>
        }
      />
      <Route
        path="/staff/schemes"
        element={
          <RequireAuth>
            <RequireStaff>
              <StaffSchemesPage />
            </RequireStaff>
          </RequireAuth>
        }
      />
      <Route
        path="/farmer"
        element={
          <RequireAuth>
            <RequireRole anyOf={['farmer']}>
              <FarmerPage />
            </RequireRole>
          </RequireAuth>
        }
      />
      <Route
        path="/storage"
        element={
          <RequireAuth>
            <RequireRole anyOf={['farmer', 'buyer', 'retailer']}>
              <StoragePage />
            </RequireRole>
          </RequireAuth>
        }
      />
      <Route
        path="/warehouse"
        element={
          <RequireAuth>
            <RequireRole anyOf={['warehouse_operator']}>
              <WarehousePage />
            </RequireRole>
          </RequireAuth>
        }
      />
      <Route
        path="/worker"
        element={
          <RequireAuth>
            <RequireRole anyOf={['worker']}>
              <WorkerPage />
            </RequireRole>
          </RequireAuth>
        }
      />
      <Route
        path="/equipment-owner"
        element={
          <RequireAuth>
            <RequireRole anyOf={['equipment_owner']}>
              <EquipmentOwnerPage />
            </RequireRole>
          </RequireAuth>
        }
      />
      <Route
        path="/equipment-rentals"
        element={
          <RequireAuth>
            <RequireRole anyOf={['farmer']}>
              <EquipmentRentalsPage />
            </RequireRole>
          </RequireAuth>
        }
      />
      <Route
        path="/learn"
        element={
          <RequireAuth>
            <LearnFeedPage />
          </RequireAuth>
        }
      />
      <Route
        path="/posts"
        element={
          <RequireAuth>
            <MyPostsPage />
          </RequireAuth>
        }
      />
      <Route
        path="/creator"
        element={
          <RequireAuth>
            <RequireRole anyOf={['content_creator']}>
              <ContentCreatorPage />
            </RequireRole>
          </RequireAuth>
        }
      />
      <Route
        path="/transporter"
        element={
          <RequireAuth>
            <RequireRole anyOf={['transporter']}>
              <TransporterPage />
            </RequireRole>
          </RequireAuth>
        }
      />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  )
}
