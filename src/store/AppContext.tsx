import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { toast } from 'sonner'
import { type ActivityEvent, type AppNotification, type Product } from '@/data/demo'
import type { GoogleProof } from '@/components/auth/GoogleButton'
import { api, ApiError, type ApiBusiness, type ApiEvent, type ApiProduct, type MeResponse } from '@/lib/api'
import { useApiQuery, useDataStore } from '@/store/DataStore'
import { useCommerce, type CommerceState } from '@/store/commerce'
import { CORE_AGENT } from '@/lib/agentRegistry'
import { setSessionHint } from '@/lib/sessionHint'

/* ------------------------------------------------------------------ */
/* Session, business, agent status, escrow and notifications come from */
/* the backend. Only which notifications were read is kept locally.    */
/* ------------------------------------------------------------------ */

const READ_KEY = 'ecommind.read_notifications'

export type AgentStatus = 'active' | 'idle' | 'paused'

export interface AuthState {
  status: 'loading' | 'signed_out' | 'signed_in'
  loggedIn: boolean
  onboarded: boolean
  sellerName: string
  storeName: string
  email: string
  plan: string
  emailVerified: boolean
  /** The server requires a verified email address and this account hasn't entered its code yet. */
  needsVerification: boolean
  isDemo: boolean
  /** The site owner. Only decides whether links are shown; the server checks every request itself. */
  isAdmin: boolean
  /** Masked GSTIN (full value only on the owner-only profile endpoint). */
  gstin?: string
  state?: string
  businessType?: string
}

interface AppState {
  auth: AuthState
  me: MeResponse | null
  business: ApiBusiness | null
  demoLoaded: boolean
  agentStatus: AgentStatus
  notifications: AppNotification[]
  importedDatasets: string[]
  /** Recent backend activity events in the legacy shape (rupees) used by reports. */
  activity: ActivityEvent[]
  /** The seller's catalogue from the backend (prices in rupees), the single source for prices and stock. */
  catalog: Product[]
}

/** The account's email, plus its password or a fresh Google confirmation. */
type DeleteProof = { email: string; password?: string; googleCredential?: string; appCode?: string; appVerifier?: string }

interface AppActions {
  refreshMe: () => Promise<MeResponse | null>
  login: (email: string, password: string, remember?: boolean) => Promise<MeResponse>
  googleLogin: (proof: GoogleProof, remember?: boolean) => Promise<MeResponse>
  resetPassword: (input: { email: string; code: string; password: string; confirmPassword: string; remember?: boolean }) => Promise<MeResponse>
  demoLogin: () => Promise<MeResponse>
  register: (input: RegisterInput) => Promise<MeResponse>
  logout: () => Promise<void>
  /** Erases the account on the server, then signs out here. Throws if the server refuses. */
  deleteAccount: (proof: DeleteProof) => Promise<void>
  setMe: (me: MeResponse) => void
  loadDemoBusiness: (silent?: boolean) => Promise<void>
  setAgentStatus: (s: 'active' | 'paused') => Promise<void>
  markNotificationsRead: () => void
  setAnalysisRun: () => void
  markDatasetImported: (key: string) => void
  resetImported: () => void
  /** Log an event from a browser-side feature into the backend activity log. */
  addActivity: (e: Omit<ActivityEvent, 'id' | 'time'>) => void
}

const AppContext = createContext<(AppState & AppActions & CommerceState) | null>(null)

interface RegisterInput {
  name: string; business: string; email: string; password: string; confirmPassword: string; category: string; location: string; gstin?: string
}

const SIGNED_OUT: AuthState = { status: 'signed_out', loggedIn: false, onboarded: false, sellerName: '', storeName: '', email: '', plan: 'Growth Plan', emailVerified: false, needsVerification: false, isDemo: false, isAdmin: false }

function authFrom(me: MeResponse | null, loading = false): AuthState {
  if (loading) return { ...SIGNED_OUT, status: 'loading' }
  if (!me) return SIGNED_OUT
  return {
    status: 'signed_in', loggedIn: true, onboarded: !!me.business?.onboarded,
    sellerName: me.user.name, storeName: me.business?.name ?? '', email: me.user.email,
    plan: me.business?.plan ?? 'Growth Plan', emailVerified: me.user.emailVerified, isDemo: me.user.isDemo, isAdmin: !!me.user.isAdmin,
    needsVerification: !!me.user.needsVerification,
    gstin: me.business?.gstinMasked ?? undefined, state: me.business?.location?.state ?? undefined,
    businessType: me.business?.businessType ?? undefined,
  }
}

export function AppProvider({ children }: { children: ReactNode }) {
  const data = useDataStore()
  const [me, setMeState] = useState<MeResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [readIds, setReadIds] = useState<string[]>(() => {
    try { return JSON.parse(localStorage.getItem(READ_KEY) ?? '[]') as string[] } catch { return [] }
  })
  const [importedDatasets, setImportedDatasets] = useState<string[]>([])
  const signedIn = !!me
  // Alerts derived on the server from purchase orders, reorder points, approvals and returns.
  const notesQ = useApiQuery<{ notifications: { id: string; title: string; body: string; time: string | null; route: string; tone: AppNotification['tone'] }[] }>(
    signedIn && me?.business ? '/api/analytics/notifications' : null, ['products', 'escrow', 'approvals', 'negotiations'])
  const notifications = useMemo<AppNotification[]>(() => (notesQ.data?.notifications ?? []).map((n) => ({
    id: n.id, title: n.title, body: n.body, time: n.time ?? new Date().toISOString(), route: n.route, tone: n.tone,
    read: readIds.includes(n.id),
  })), [notesQ.data, readIds])

  // Shared reads for the browser-side commerce features.
  const productsQ = useApiQuery<{ products: ApiProduct[] }>(signedIn && me?.business ? '/api/products' : null, ['products'])
  const eventsQ = useApiQuery<{ items: ApiEvent[] }>(signedIn && me?.business ? '/api/activity/events?pageSize=200' : null, ['activity'])
  const catalog = useMemo<Product[]>(() => {
    return (productsQ.data?.products ?? []).map((p) => ({
      sku: p.sku, name: p.name, category: p.category, price: p.price / 100, cost: p.cost / 100, stock: p.stock,
      avgDailySales: p.avgDailySales, normalDaily: p.normalDaily, ownDemand30: p.ownDemand30, returnRate: p.returnRate, icon: p.icon, paused: p.paused, gstRate: p.gstRate,
    }))
  }, [productsQ.data])
  const activity = useMemo<ActivityEvent[]>(() => (eventsQ.data?.items ?? []).map((e) => ({
    id: String(e.id), time: e.time, agent: e.agent, action: e.action, product: e.product ?? undefined,
    amount: e.amount === null ? undefined : e.amount / 100, status: e.status, detail: e.detail ?? undefined,
  })), [eventsQ.data])

  const addActivity = useCallback((e: Omit<ActivityEvent, 'id' | 'time'>) => {
    api('/api/activity/events', { body: {
      agent: e.agent.slice(0, 80), action: e.action.slice(0, 200), status: e.status,
      product: e.product?.slice(0, 160) ?? null,
      amount: typeof e.amount === 'number' ? Math.round(e.amount * 100) : null,
      detail: e.detail?.slice(0, 2000) ?? null,
    } })
      .then(() => data.invalidate('activity'))
      .catch(() => { /* logging must never break the action that triggered it */ })
  }, [data])

  const pauseAgents = useCallback(async () => {
    try {
      await api('/api/agent/status', { method: 'PUT', body: { status: 'paused' } })
      const m = await api<MeResponse>('/api/auth/me')
      setMeState(m)
      data.invalidate('analytics', 'activity', 'agents')
    } catch (e) {
      toast.error('Couldn’t pause agents on the server', { description: e instanceof ApiError ? e.message : undefined })
    }
  }, [data])

  const commerce = useCommerce({
    auth: { sellerName: me?.user.name ?? '', storeName: me?.business?.name ?? '' },
    catalog, addActivity, pauseAgents, enabled: signedIn && !!me?.business,
  })
  const { seedCommerceDemo, resetCommerce } = commerce

  // Commerce demo data follows the backend's demo flag (e.g. after Demo Login or a reload).
  const demoFlag = !!me?.business?.demoLoaded
  const seededFor = useRef<number | null>(null)
  useEffect(() => {
    const bid = me?.business?.id ?? null
    if (bid === null) seededFor.current = null
    if (demoFlag && bid !== null && seededFor.current !== bid) {
      seededFor.current = bid
      seedCommerceDemo()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [demoFlag, me?.business?.id])

  // Lets the landing page decide, before the session check returns, whether to show itself.
  useEffect(() => { if (!loading) setSessionHint(!!me) }, [me, loading])
  const setMe = useCallback((m: MeResponse) => setMeState(m), [])

  const refreshMe = useCallback(async () => {
    try {
      const m = await api<MeResponse>('/api/auth/me')
      setMeState(m)
      return m
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) { setMeState(null); return null }
      throw e
    }
  }, [])

  useEffect(() => {
    const onUnauthorized = () => { data.clear(); setMeState(null) }
    window.addEventListener('ecommind:unauthorized', onUnauthorized)
    return () => window.removeEventListener('ecommind:unauthorized', onUnauthorized)
  }, [data])

  useEffect(() => {
    let alive = true
    api<{ authenticated: boolean } & Partial<MeResponse>>('/api/auth/session')
      .then((s) => { if (alive) setMeState(s.authenticated ? (s as MeResponse) : null) })
      .catch(() => {
        toast.error('Can’t reach the EcomMind server', { description: 'Start the backend (see backend/README.md) and reload.' })
      })
      .finally(() => { if (alive) setLoading(false) })
    return () => { alive = false }
  }, [])

  const afterSignIn = useCallback((m: MeResponse) => {
    data.clear()
    setMeState(m)
    return m
  }, [data])

  const login = useCallback(async (email: string, password: string, remember = true) => {
    const m = await api<MeResponse>('/api/auth/login', { body: { email, password, remember } })
    return afterSignIn(m)
  }, [afterSignIn])

  const googleLogin = useCallback(async (proof: GoogleProof, remember = true) => {
    const m = 'credential' in proof
      ? await api<MeResponse>('/api/auth/google', { body: { credential: proof.credential, remember } })
      : await api<MeResponse>('/api/auth/desktop/session', { body: { code: proof.appCode, verifier: proof.appVerifier, remember } })
    return afterSignIn(m)
  }, [afterSignIn])

  const resetPassword = useCallback(async (input: { email: string; code: string; password: string; confirmPassword: string; remember?: boolean }) => {
    const m = await api<MeResponse>('/api/auth/password/reset', { body: input })
    return afterSignIn(m)
  }, [afterSignIn])

  const demoLogin = useCallback(async () => {
    const m = await api<MeResponse>('/api/auth/demo', { method: 'POST' })
    toast.success(`Welcome back, ${m.user.name.split(' ')[0]}`, { description: 'Demo business loaded.' })
    return afterSignIn(m)
  }, [afterSignIn])

  const register = useCallback(async (input: RegisterInput) => {
    const m = await api<MeResponse>('/api/auth/register', { body: input })
    toast.success('Account created', { description: 'Let’s set up your business in under a minute.' })
    return afterSignIn(m)
  }, [afterSignIn])

  const signOutHere = useCallback(() => {
    data.clear()
    setMeState(null)
    setImportedDatasets([])
    resetCommerce()
  }, [data, resetCommerce])

  const logout = useCallback(async () => {
    try { await api('/api/auth/logout', { method: 'POST' }) } catch { /* session may already be gone */ }
    signOutHere()
  }, [signOutHere])

  const deleteAccount = useCallback(async (proof: DeleteProof) => {
    await api('/api/auth/account/delete', { body: proof })
    signOutHere()
    setReadIds([])
    // What this browser remembered about the account goes too; the theme is the person's, not the account's.
    try {
      Object.keys(localStorage).filter((k) => k.startsWith('ecommind.') && k !== 'ecommind.theme').forEach((k) => localStorage.removeItem(k))
    } catch { /* private mode */ }
  }, [signOutHere])

  const loadDemoBusiness = useCallback(async (silent = false) => {
    try {
      await api('/api/demo/load', { method: 'POST' })
      await refreshMe()
      seedCommerceDemo()
      data.invalidate('products', 'analytics', 'wallet', 'agents', 'activity', 'negotiations', 'mandate', 'escrow')
      if (!silent) toast.success('Demo business loaded', { description: '5 products, 90 days of sales, suppliers and agent activity. This is sample data.' })
    } catch (e) {
      toast.error('Couldn’t load the demo business', { description: e instanceof ApiError ? e.message : undefined })
    }
  }, [refreshMe, data, seedCommerceDemo])

  const setAgentStatus = useCallback(async (s: 'active' | 'paused') => {
    try {
      await api('/api/agent/status', { method: 'PUT', body: { status: s } })
      await refreshMe()
      data.invalidate('analytics', 'activity')
      if (s === 'paused') toast.warning('EcomMind paused', { description: 'All autonomous actions are on hold.' })
      else toast.success('EcomMind started', { description: `Agent ${CORE_AGENT.id} is working within your mandate.` })
    } catch (e) {
      toast.error('Couldn’t change agent status', { description: e instanceof ApiError ? e.message : undefined })
    }
  }, [refreshMe, data])

  const markNotificationsRead = useCallback(() => {
    const ids = Array.from(new Set([...readIds, ...notifications.map((n) => n.id)])).slice(-200)
    setReadIds(ids)
    try { localStorage.setItem(READ_KEY, JSON.stringify(ids)) } catch { /* private mode */ }
  }, [readIds, notifications])
  const setAnalysisRun = useCallback(() => data.invalidate('analytics'), [data])
  const markDatasetImported = useCallback((key: string) => setImportedDatasets((d) => (d.includes(key) ? d : [...d, key])), [])
  const resetImported = useCallback(() => setImportedDatasets([]), [])

  const business = me?.business ?? null
  const value = useMemo(() => ({
    ...commerce,
    activity, catalog, addActivity,
    auth: authFrom(me, loading), me, business,
    demoLoaded: !!business?.demoLoaded,
    agentStatus: (business?.agentStatus ?? 'active') as AgentStatus,
    notifications, importedDatasets,
    refreshMe, login, googleLogin, resetPassword, demoLogin, register, logout, deleteAccount, setMe, loadDemoBusiness, setAgentStatus,
    markNotificationsRead, setAnalysisRun, markDatasetImported, resetImported,
  }), [commerce, activity, catalog, addActivity, me, loading, business, notifications, importedDatasets, refreshMe, login, googleLogin, resetPassword, demoLogin, register,
    logout, deleteAccount, setMe, loadDemoBusiness, setAgentStatus, markNotificationsRead, setAnalysisRun, markDatasetImported, resetImported])

  return <AppContext.Provider value={value}>{children}</AppContext.Provider>
}

export function useApp() {
  const ctx = useContext(AppContext)
  if (!ctx) throw new Error('useApp must be used within AppProvider')
  return ctx
}
