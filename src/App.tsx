import { lazy, Suspense, type ReactNode } from 'react'
import { MotionConfig } from 'framer-motion'
import { Navigate, Route, Routes, useLocation } from 'react-router'
import { Loader2 } from 'lucide-react'
import { ThemeProvider } from '@/store/ThemeContext'
import { AppProvider, useApp } from '@/store/AppContext'
import { DataProvider } from '@/store/DataStore'
import Landing from '@/pages/landing/Landing'
import NotFound from '@/pages/NotFound'
import { desktopBridge } from '@/lib/desktop'
import { hasSessionHint } from '@/lib/sessionHint'
import { Skeleton } from '@/components/ui/skeleton'

// Only the landing page ships in the first download; the app shell and the auth forms load when needed.
const AppLayout = lazy(() => import('@/components/layout/AppLayout'))
const Login = lazy(() => import('@/pages/auth/Login'))
const Register = lazy(() => import('@/pages/auth/Register'))
const Onboarding = lazy(() => import('@/pages/auth/Onboarding'))
const VerifyEmail = lazy(() => import('@/pages/auth/VerifyEmail'))
// Overview pulls in the charts library, so it's split out too: landing-page visitors never download it.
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
const ProfitLoss = lazy(() => import('@/pages/ProfitLoss'))
const Payouts = lazy(() => import('@/pages/Payouts'))
const CodReturns = lazy(() => import('@/pages/CodReturns'))
const AdminUsers = lazy(() => import('@/pages/AdminUsers'))
// Public information pages: their own chunk, so the landing page doesn't carry their text.
const InfoPage = lazy(() => import('@/pages/public/InfoPage'))
// Where the desktop app sends the browser to sign in with Google.
const DesktopLogin = lazy(() => import('@/pages/public/DesktopLogin'))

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

function FormLoader() {
  return (
    <div className="flex min-h-64 items-center justify-center text-sm text-muted-foreground" role="status">
      <Loader2 className="mr-2 h-4 w-4 animate-spin" aria-hidden /> Loading…
    </div>
  )
}

function RequireAuth({ children }: { children: ReactNode }) {
  const { auth } = useApp()
  const location = useLocation()
  if (auth.status === 'loading') return <SessionLoader />
  if (!auth.loggedIn) return <Navigate to={desktopBridge() ? '/login' : '/'} replace />
  if (auth.needsVerification) return <Navigate to="/verify-email" replace />
  if (!auth.onboarded && location.pathname !== '/onboarding') return <Navigate to="/onboarding" replace />
  return <>{children}</>
}

/** The main page is the same for everyone. Only its sign-in and sign-up forms step aside, for sellers
 *  who are signed in and set up. Someone who left setup unfinished can still use them, so they can
 *  open the demo or pick another account instead of being sent back to the setup form. */
function PublicOnly({ children }: { children: ReactNode }) {
  const { auth } = useApp()
  const { pathname } = useLocation()
  if (pathname === '/') return <>{children}</>
  if (auth.status === 'loading') return hasSessionHint() ? <SessionLoader /> : <>{children}</>
  if (auth.loggedIn && auth.onboarded) return <Navigate to="/overview" replace />
  return <>{children}</>
}

const INFO_PAGES = ['pricing', 'about', 'contact', 'privacy', 'terms', 'security', 'download', 'help'] as const

function AppRoutes() {
  const { auth } = useApp()
  return (
    <Routes>
      {/* The landing page stays mounted; /login and /register open their forms in its dialog. */}
      <Route element={<PublicOnly><Landing /></PublicOnly>}>
        <Route index element={null} />
        <Route path="/login" element={<Suspense fallback={<FormLoader />}><Login /></Suspense>} />
        <Route path="/register" element={<Suspense fallback={<FormLoader />}><Register /></Suspense>} />
      </Route>
      {/* Old landing address (and old #/welcome links). */}
      <Route path="/welcome" element={<Navigate to="/" replace />} />
      {INFO_PAGES.map((page) => (
        <Route key={page} path={`/${page}`} element={<Suspense fallback={<SessionLoader />}><InfoPage page={page} /></Suspense>} />
      ))}
      <Route path="/desktop-login" element={<Suspense fallback={<SessionLoader />}><DesktopLogin /></Suspense>} />
      <Route path="/verify-email" element={auth.status === 'loading' ? <SessionLoader /> : !auth.loggedIn ? <Navigate to="/login" replace /> : auth.needsVerification ? <Suspense fallback={<SessionLoader />}><VerifyEmail /></Suspense> : <Navigate to={auth.onboarded ? '/overview' : '/onboarding'} replace />} />
      <Route path="/onboarding" element={auth.status === 'loading' ? <SessionLoader /> : !auth.loggedIn ? <Navigate to="/login" replace /> : auth.needsVerification ? <Navigate to="/verify-email" replace /> : auth.onboarded ? <Navigate to="/overview" replace /> : <Suspense fallback={<SessionLoader />}><Onboarding /></Suspense>} />
      <Route element={<RequireAuth><Suspense fallback={<SessionLoader />}><AppLayout /></Suspense></RequireAuth>}>
        <Route path="overview" element={<Suspense fallback={<PageLoader />}><Overview /></Suspense>} />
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
        <Route path="profit" element={<Suspense fallback={<PageLoader />}><ProfitLoss /></Suspense>} />
        <Route path="cod" element={<Suspense fallback={<PageLoader />}><CodReturns /></Suspense>} />
        <Route path="payouts" element={<Suspense fallback={<PageLoader />}><Payouts /></Suspense>} />
        <Route path="wallet" element={<Suspense fallback={<PageLoader />}><Wallet /></Suspense>} />
        <Route path="escrow" element={<Suspense fallback={<PageLoader />}><Escrow /></Suspense>} />
        {/* Reports now lives inside Agent Activity; keep old links working. */}
        <Route path="reports" element={<Navigate to="/activity?tab=reports" replace />} />
        <Route path="settings" element={<Suspense fallback={<PageLoader />}><Settings /></Suspense>} />
        <Route path="import" element={<Suspense fallback={<PageLoader />}><ImportData /></Suspense>} />
        {auth.isAdmin && <Route path="admin" element={<Suspense fallback={<PageLoader />}><AdminUsers /></Suspense>} />}
      </Route>
      {/* The owner's Users page exists only once we know who is signed in; everyone else gets the 404. */}
      {auth.status === 'loading' && <Route path="/admin" element={<SessionLoader />} />}
      <Route path="*" element={<NotFound />} />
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
