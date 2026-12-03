import { lazy, Suspense, type ReactNode } from 'react'
import { MotionConfig } from 'framer-motion'
import { Navigate, Route, Routes, useLocation } from 'react-router'
import { Loader2 } from 'lucide-react'
import { ThemeProvider } from '@/store/ThemeContext'
import { AppProvider, useApp } from '@/store/AppContext'
import { DataProvider } from '@/store/DataStore'
import AppLayout from '@/components/layout/AppLayout'
import Login from '@/pages/auth/Login'
import Register from '@/pages/auth/Register'
import Onboarding from '@/pages/auth/Onboarding'
import VerifyEmail from '@/pages/auth/VerifyEmail'
import Landing from '@/pages/landing/Landing'
import { Skeleton } from '@/components/ui/skeleton'

// Overview loads its charts library, so it's split out too: visitors on the landing page never download it.
const Overview = lazy(() => import('@/pages/Overview'))
const Inventory = lazy(() => import('@/pages/Inventory'))
const Analytics = lazy(() => import('@/pages/Analytics'))
const Insights = lazy(() => import('@/pages/Insights'))
const Selling = lazy(() => import('@/pages/Selling'))
const Festivals = lazy(() => import('@/pages/Festivals'))
const AgentMarketplace = lazy(() => import('@/pages/AgentMarketplace'))
const SupplierMarketplace = lazy(() => import('@/pages/SupplierMarketplace'))
const Negotiations = lazy(() => import('@/pages/Negotiations'))
const Activity = lazy(() => import('@/pages/Activity'))
const Wallet = lazy(() => import('@/pages/Wallet'))
const Escrow = lazy(() => import('@/pages/Escrow'))
const Settings = lazy(() => import('@/pages/Settings'))
const ImportData = lazy(() => import('@/pages/ImportData'))

function PageLoader() {
  return (
    <div className="space-y-4" aria-label="Loading page">
      <Skeleton className="h-8 w-56" />
      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
        {Array.from({ length: 6 }).map((_, i) => <Skeleton key={i} className="h-24" />)}
      </div>
      <Skeleton className="h-72" />
    </div>
  )
}

function SessionLoader() {
  return (
    <div className="flex min-h-dvh items-center justify-center text-sm text-muted-foreground" role="status">
      <Loader2 className="mr-2 h-4 w-4 animate-spin" aria-hidden /> Checking your session…
    </div>
  )
}

function RequireAuth({ children }: { children: ReactNode }) {
  const { auth } = useApp()
  const location = useLocation()
  if (auth.status === 'loading') return <SessionLoader />
  if (!auth.loggedIn) return <Navigate to="/welcome" replace />
  if (auth.needsVerification) return <Navigate to="/verify-email" replace />
  if (!auth.onboarded && location.pathname !== '/onboarding') return <Navigate to="/onboarding" replace />
  return <>{children}</>
}

function PublicOnly({ children }: { children: ReactNode }) {
  const { auth } = useApp()
  if (auth.status === 'loading') return <SessionLoader />
  if (auth.loggedIn) return <Navigate to={auth.needsVerification ? '/verify-email' : auth.onboarded ? '/' : '/onboarding'} replace />
  return <>{children}</>
}

function AppRoutes() {
  const { auth } = useApp()
  return (
    <Routes>
      {/* The landing page stays mounted; /login and /register open their forms in its dialog. */}
      <Route element={<PublicOnly><Landing /></PublicOnly>}>
        <Route path="/welcome" element={null} />
        <Route path="/login" element={<Login />} />
        <Route path="/register" element={<Register />} />
      </Route>
      <Route path="/verify-email" element={auth.status === 'loading' ? <SessionLoader /> : !auth.loggedIn ? <Navigate to="/login" replace /> : auth.needsVerification ? <VerifyEmail /> : <Navigate to={auth.onboarded ? '/' : '/onboarding'} replace />} />
      <Route path="/onboarding" element={auth.status === 'loading' ? <SessionLoader /> : !auth.loggedIn ? <Navigate to="/login" replace /> : auth.needsVerification ? <Navigate to="/verify-email" replace /> : auth.onboarded ? <Navigate to="/" replace /> : <Onboarding />} />
      <Route element={<RequireAuth><AppLayout /></RequireAuth>}>
        <Route index element={<Suspense fallback={<PageLoader />}><Overview /></Suspense>} />
        <Route path="inventory" element={<Suspense fallback={<PageLoader />}><Inventory /></Suspense>} />
        <Route path="selling" element={<Suspense fallback={<PageLoader />}><Selling /></Suspense>} />
        <Route path="festivals" element={<Suspense fallback={<PageLoader />}><Festivals /></Suspense>} />
        <Route path="analytics" element={<Suspense fallback={<PageLoader />}><Analytics /></Suspense>} />
        <Route path="insights" element={<Suspense fallback={<PageLoader />}><Insights /></Suspense>} />
        <Route path="agents" element={<Suspense fallback={<PageLoader />}><AgentMarketplace /></Suspense>} />
        <Route path="suppliers" element={<Suspense fallback={<PageLoader />}><SupplierMarketplace /></Suspense>} />
        <Route path="negotiations" element={<Suspense fallback={<PageLoader />}><Negotiations /></Suspense>} />
        <Route path="negotiations/:negotiationId" element={<Suspense fallback={<PageLoader />}><Negotiations /></Suspense>} />
        <Route path="activity" element={<Suspense fallback={<PageLoader />}><Activity /></Suspense>} />
        <Route path="wallet" element={<Suspense fallback={<PageLoader />}><Wallet /></Suspense>} />
        <Route path="escrow" element={<Suspense fallback={<PageLoader />}><Escrow /></Suspense>} />
        {/* Reports now lives inside Agent Activity; keep old links working. */}
        <Route path="reports" element={<Navigate to="/activity?tab=reports" replace />} />
        <Route path="settings" element={<Suspense fallback={<PageLoader />}><Settings /></Suspense>} />
        <Route path="import" element={<Suspense fallback={<PageLoader />}><ImportData /></Suspense>} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  )
}

export default function App() {
  return (
    <MotionConfig reducedMotion="user">
    <ThemeProvider>
      <DataProvider>
        <AppProvider>
          <AppRoutes />
        </AppProvider>
      </DataProvider>
    </ThemeProvider>
    </MotionConfig>
  )
}
