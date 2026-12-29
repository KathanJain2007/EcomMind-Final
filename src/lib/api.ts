/**
 * Typed client for the EcomMind FastAPI backend.
 *
 * Requests go to /api/* on the same origin (Vite proxies them to the backend in
 * development), so the httpOnly session cookie travels automatically.
 * Errors come back as {error: {code, message, field?}} and are thrown as ApiError.
 */

export class ApiError extends Error {
  status: number
  code: string
  field?: string
  details?: unknown

  constructor(status: number, code: string, message: string, field?: string, details?: unknown) {
    super(message)
    this.status = status
    this.code = code
    this.field = field
    this.details = details
  }

  /** True when the request never got a response (backend down, offline). */
  get isNetwork() {
    return this.status === 0
  }
}

type Query = Record<string, string | number | boolean | null | undefined>

function withQuery(path: string, query?: Query) {
  if (!query) return path
  const params = new URLSearchParams()
  for (const [k, v] of Object.entries(query)) {
    if (v !== undefined && v !== null && v !== '') params.set(k, String(v))
  }
  const qs = params.toString()
  return qs ? `${path}?${qs}` : path
}

interface RequestOpts {
  method?: string
  body?: unknown
  query?: Query
  idempotencyKey?: string
  signal?: AbortSignal
}

export async function api<T>(path: string, opts: RequestOpts = {}): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' }
  if (opts.body !== undefined) headers['Content-Type'] = 'application/json'
  if (opts.idempotencyKey) headers['Idempotency-Key'] = opts.idempotencyKey

  let res: Response
  try {
    res = await fetch(withQuery(path, opts.query), {
      method: opts.method ?? (opts.body !== undefined ? 'POST' : 'GET'),
      headers,
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
      credentials: 'same-origin',
      signal: opts.signal,
    })
  } catch (e) {
    if ((e as Error).name === 'AbortError') throw e
    throw new ApiError(0, 'network_error', 'Can’t reach the EcomMind server. Check that the backend is running and try again.')
  }

  if (res.status === 204) return undefined as T
  const text = await res.text()
  let data: unknown = undefined
  try { data = text ? JSON.parse(text) : undefined } catch { /* non-JSON body */ }

  if (!res.ok) {
    // Session ended elsewhere (expired, logged out in another tab): tell the app.
    if (res.status === 401 && !path.startsWith('/api/auth/')) window.dispatchEvent(new Event('ecommind:unauthorized'))
    const d = data as { error?: { code?: string; message?: string; field?: string; details?: unknown }; detail?: string } | undefined
    const err = d?.error
    // A 5xx with no JSON body comes from a proxy, not the API (e.g. the backend isn't running).
    const fallbackMsg = typeof d?.detail === 'string' ? d.detail
      : res.status >= 500 && !d ? 'Can’t reach the EcomMind server right now. Try again in a moment.'
      : res.status >= 500 ? 'The server had a problem. Try again in a moment.' : 'Request failed.'
    throw new ApiError(
      res.status,
      err?.code ?? 'http_error',
      err?.message ?? fallbackMsg,
      err?.field,
      err?.details,
    )
  }
  return data as T
}

/** Send a file (multipart). Text fields go in ``fields``; empty ones are left out. */
export async function upload<T>(path: string, file: File | Blob, opts: { method?: string; name?: string; fields?: Record<string, string | null | undefined> } = {}): Promise<T> {
  const form = new FormData()
  form.append('file', file, opts.name ?? (file instanceof File ? file.name : 'file'))
  for (const [k, v] of Object.entries(opts.fields ?? {})) if (v) form.append(k, v)
  let res: Response
  try {
    res = await fetch(path, { method: opts.method ?? 'POST', body: form, credentials: 'same-origin', headers: { Accept: 'application/json' } })
  } catch {
    throw new ApiError(0, 'network_error', 'Can’t reach the EcomMind server. Check that the backend is running and try again.')
  }
  const data = await res.json().catch(() => undefined) as { error?: { code?: string; message?: string; field?: string } } | undefined
  if (!res.ok) {
    if (res.status === 401) window.dispatchEvent(new Event('ecommind:unauthorized'))
    throw new ApiError(res.status, data?.error?.code ?? 'http_error', data?.error?.message ?? (res.status === 413 ? 'That file is too large to upload.' : 'The upload failed.'), data?.error?.field)
  }
  return data as T
}

/** A fresh key per logical request; reuse it when retrying that same request. */
export function newIdempotencyKey(prefix = 'req'): string {
  const rand = typeof crypto !== 'undefined' && 'randomUUID' in crypto
    ? crypto.randomUUID()
    : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`
  return `${prefix}-${rand}`
}

/** Download a CSV (or any file) served by the API, keeping the session cookie. */
export async function downloadFile(path: string, query: Query | undefined, fallbackName: string): Promise<void> {
  const res = await fetch(withQuery(path, query), { credentials: 'same-origin' })
  if (!res.ok) throw new ApiError(res.status, 'download_failed', 'Couldn’t generate that export. Try again.')
  const blob = await res.blob()
  const match = /filename="([^"]+)"/.exec(res.headers.get('Content-Disposition') ?? '')
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = match?.[1] ?? fallbackName
  document.body.appendChild(a)
  a.click()
  a.remove()
  URL.revokeObjectURL(url)
}

/* ------------------------------------------------------------------ */
/* Response types (money is integer paise: ₹1 = 100)                   */
/* ------------------------------------------------------------------ */

export interface ApiBusiness {
  id: number
  name: string
  category: string | null
  currency: string
  channel: string | null
  businessType?: string | null
  onboarded: boolean
  demoLoaded: boolean
  agentStatus: 'active' | 'paused'
  plan: string
  location: { text: string; city: string | null; state: string | null; country: string | null; verified: boolean } | null
  gstinMasked: string | null
  gstinStatus: string | null
}

export interface MeResponse {
  user: { id: number; name: string; email: string; emailVerified: boolean; isDemo: boolean; googleLinked?: boolean; needsVerification?: boolean; isAdmin?: boolean }
  business: ApiBusiness | null
  /** Sign-up: a verification code was emailed. Google sign-in: a new account was made. */
  verificationSent?: boolean
  created?: boolean
  verification: { mode: 'off' | 'optional' | 'required'; providerConfigured: boolean }
}

export interface ApiAdminUsers {
  summary: { total: number; google: number; verified: number; last7Days: number }
  total: number
  page: number
  pageSize: number
  users: { id: number; name: string; email: string; emailVerified: boolean; googleLinked: boolean; business: string | null; onboarded: boolean; createdAt: string }[]
}

export interface ApiProduct {
  sku: string
  name: string
  category: string
  price: number
  cost: number
  stock: number
  avgDailySales: number
  returnRate: number
  icon: string
  paused: boolean
  /** Expected sales a day, cover and run-out date all come from the replenishment engine, like the status. */
  forecastDaily: number
  /** Forecast sales on a day with no festival. */
  normalDaily: number
  /** Forecast sales over the next 30 days, without units sold inside bundles. */
  ownDemand30: number
  inbound: number
  onHandCoverDays: number | null
  coverDays: number | null
  stockoutDate: string | null
  status: 'In Stock' | 'Low Stock' | 'Critical' | 'Out of Stock' | 'Paused'
  marginPct: number | null
  /** A bundle's stock and cost come from its components. */
  kind: 'simple' | 'bundle'
  variantGroup: string | null
  variantOptions: Record<string, string> | null
  hsnCode: string | null
  gstRate: number
  imageUrl: string | null
  /** One unit, packed for a courier. */
  weightG: number | null; lengthCm: number | null; widthCm: number | null; heightCm: number | null
}

export interface ApiBundleItem { sku: string; name: string; icon: string; quantity: number; stock: number; cost: number; makes: number }
export interface ApiBundle extends ApiProduct { items: ApiBundleItem[] }

export interface ApiStockLocation { id: number | null; name: string; kind: 'main' | 'own' | 'fba' | 'flipkart'; kindLabel: string; servesOnly: string | null; units: number }
export interface ApiStockByLocation {
  locations: ApiStockLocation[]
  products: { sku: string; name: string; icon: string; total: number; byLocation: { locationId: number | null; quantity: number }[] }[]
  rule: string
}

/* ------------------------------------------------------------------ cash on delivery and failed deliveries */

export interface OrderRisk {
  score: number; level: 'low' | 'medium' | 'high'; reasons: { points: number; text: string }[]
  /** The order waits for the customer's yes; blocked = this pincode takes prepaid orders only. */
  confirm: boolean; confirmReason: string | null; blocked: boolean
}
export interface ApiCodOrder {
  id: string; channelName: string; sku: string; productName: string; quantity: number; grossAmount: number; status: string
  customerCity: string | null; customerPincode: string | null; externalOrderId: string | null; createdAt: string
  paymentMethod: 'cod' | 'prepaid' | null; riskScore: number | null; riskLevel: OrderRisk['level'] | null; riskReasons: OrderRisk['reasons']
  confirmation: 'needed' | 'confirmed' | null
  /** The question sent to the customer on WhatsApp, if there is one. */
  ask: ApiAsk | null
}
export interface ApiAsk {
  state: 'looking' | 'waiting' | 'asked' | 'reminded' | 'confirmed' | 'cancel_asked' | 'cancelled' | 'back' | 'closed'
  why: string | null; answer: 'confirm' | 'cancel' | null; agreed: boolean; agreedHow: string | null; last4: string | null
  askedAt: string | null; nextAt: string | null; answeredAt: string | null
}
export interface ApiWhatsApp {
  available: boolean; openToAll: boolean; enabled: boolean; language: 'en' | 'hi'; autoCancel: boolean
  sendFrom: number; sendTo: number; dailyLimit: number; monthlyLimit: number
  paused: boolean; bounds: { from: number; to: number; daily: number; monthly: number }
  shopifyConnected: boolean; shopifyReady: boolean; notOurs: string[]
  rate: number; ratesChecked: string; used: { today: number; month: number; monthCost: number }; how: Record<string, string>
  preview: Record<'en' | 'hi', { body: string; footer: string; confirm: string; cancel: string }>
  test: { status: string; answer: 'confirm' | 'cancel' | null; at: string } | null
  results: { asked: number; messages: number; cost: number; confirmed: number; cancelled: number; unanswered: number; waiting: number; notAsked: number }
  compare: { needed: number; confirmed: number; unconfirmed: number; confirmedPct: number | null; unconfirmedPct: number | null }
}
export interface ApiDeliveryIssue {
  id: number; attempt: number; maxAttempts: number; reason: string; reasonLabel: string; note: string | null
  status: 'open' | 'reattempt'; nextAttemptOn: string | null; due: boolean; advice: { action: 'reattempt' | 'rto'; text: string }; order: ApiCodOrder
}
export interface ApiCod {
  summary: { since: string; orders: number; codOrders: number; paymentKnown: number; codSharePct: number | null; codFinished: number; rtoOrders: number; codRtoPct: number | null
    waitingConfirmation: number; highRiskOpen: number; openIssues: number; confirmScore: number; method: string }
  orders: ApiCodOrder[]; issues: ApiDeliveryIssue[]
  rules: { id: number; prefix: string; action: 'prepaid_only' | 'confirm'; note: string | null }[]
  suggestions: { prefix: string; city: string; orders: number; returns: number; returnRatePct: number; action: 'prepaid_only' | 'confirm' }[]
  reasons: Record<string, string>
}

/* ------------------------------------------------------------------ forecasting */

export interface ForecastRange { p10: number; p50: number; p90: number }
export interface ForecastBacktest { days: number; accuracyPct: number; totalAccuracyPct: number; inRangePct: number; sold: number; predicted: number }
export interface ApiForecast {
  sku: string; productName: string
  series: { date: string; actual?: number; predicted?: number; low?: number; high?: number; festival?: number }[]
  demand7: number; demand30: number; range7: ForecastRange; range30: ForecastRange
  reorderQty: number; confidencePct: number | null; backtest: ForecastBacktest | null
  basis: 'history' | 'new' | 'none'; basisNote: string
  festival: { days: number; extraUnits: number; responsePct: number } | null
  method: string
}
export interface ApiForecastAccuracy {
  products: { sku: string; name: string; icon: string; basis: ApiForecast['basis']; basisNote: string; demand30: number; range30: ForecastRange; backtest: ForecastBacktest | null }[]
  tested: number; accuracyPct: number | null; totalAccuracyPct: number | null; inRangePct: number | null; days: number; method: string
}

export interface ApiMandate {
  dailyBudget: number
  maxOrderValue: number
  maxPerCallCost: number
  walletDailyLimit: number
  maxPriceChangePct: number
  minGrossMarginPct: number
  autoPauseReturnPct: number
  autoPurchasing: boolean
  autoNegotiation: boolean
  autoRepricing: boolean
  approvalAboveLimit: boolean
  agentsPaused: boolean
  maxDiscountPct: number
  pricingMode: 'manual' | 'recommendation' | 'autonomous'
  autonomyLevel: 1 | 2 | 3
  /** Pricing guardrail on channel net margin (after GST, fees, shipping, packaging and returns). */
  minNetMarginPct: number
  /** Replenishment service level (sets safety stock). */
  serviceLevelPct: number
  /** Suggested prices end in 9. */
  charmPricing: boolean
}

/** One reason line in a "Why" panel. */
export interface WhyInput { label: string; value: string }
export interface Why { inputs: WhyInput[]; rule: string; decision: string }

/** The shared window every sales metric uses. */
export interface MetricWindow { start: string; end: string; days: number; label: string }

export interface LimitLine { limit: number; used: number; remaining: number; label: string; covers: string }
export interface ApiLimits { dailyBudget: LimitLine; walletMicro: LimitLine; perCall: number; maxOrderValue: number; resetsAt: string }

export interface ApiPriceChange {
  id: string
  sku: string
  productName: string
  /** null = the catalogue price */
  channel: string | null
  channelName: string | null
  oldPrice: number
  newPrice: number
  pctChange: number
  marginPct: number
  reason: string
  source: 'seller' | 'agent' | 'festival' | 'approval'
  actor: string
  sellerOverride: boolean
  safeguards: { minMarginMet: boolean; maxChangeMet: boolean; maxDiscountMet: boolean; modeAllows: boolean; marginPct: number; pctChange: number }
  ref: string | null
  createdAt: string
}

/** details of a 409 needs_approval price change */
export interface ApiPriceApprovalNeeded {
  sku: string
  productName: string
  oldPrice: number
  newPrice: number
  violations: string[]
  safeguards: ApiPriceChange['safeguards']
  monthlyImpact: number
}

export interface ApiApproval {
  id: string
  actionType: 'price_change' | 'bulk_price_change' | 'purchase' | 'restock' | 'escrow_lock' | 'cancel_order' | 'book_courier'
  title: string
  description: string
  agentName: string
  payload: Record<string, unknown>
  reasons: string[]
  financialImpact: number
  status: 'pending' | 'approved' | 'rejected'
  createdAt: string
  decidedAt: string | null
  decidedBy: string | null
  rejectionReason: string | null
  executedAt: string | null
  result: Record<string, unknown> | null
  lastError: string | null
}

export interface ApiServiceAgent {
  id: string
  name: string
  type: 'Compute' | 'Data' | 'Service'
  operation: string
  pricePerCall: number
  unit: string
  rating: number
  callsServed: number
  availability: 'Online' | 'Busy' | 'Offline'
  latency: string
  capabilities: string[]
  description: string
  icon: string
}

export interface ApiAgentCall {
  id: string
  agentId: string
  agentName: string | null
  operation: string
  sku: string | null
  productName: string | null
  status: 'pending' | 'success' | 'failed' | 'rejected' | 'timed_out'
  cost: number
  chargedAmount?: number
  charged?: number
  errorMessage: string | null
  txnId: string | null
  createdAt: string | null
  completedAt: string | null
}

export interface AgentCallResponse {
  call: ApiAgentCall
  agent: ApiServiceAgent
  result: Record<string, unknown> | null
  receipt: { txnId: string; amount: number; signature: string; timestamp: string } | null
  wallet: { balance: number }
  replayed: boolean
}

export interface ApiTxn {
  id: string
  time: string
  counterparty: string
  kind: string
  amount: number
  /** Money moved when it differs from the wallet effect (an escrow release moves 0 from the wallet). */
  grossAmount?: number | null
  status: string
  signature: string
  memo: string
  ref: string | null
}

export interface ApiEvent {
  id: number
  time: string
  agent: string
  action: string
  product: string | null
  amount: number | null
  status: 'success' | 'info' | 'warning' | 'pending'
  detail: string | null
  ref: string | null
}

export interface ApiSupplierQuote {
  imported?: boolean
  id: string
  supplierId: string
  sku: string
  unitPrice: number
  deliveryDays: number
  moq: number
  available: number
  validTill: string
  /** Past its valid-till date: shown as Expired and never marked best. */
  expired?: boolean
}

export interface ApiSupplier {
  id: string
  name: string
  agentId: string
  location: string
  rating: number
  reviews: number
  verified: boolean
  autoRespond: boolean
  catalogue: string[]
  quotes: ApiSupplierQuote[]
}

export interface ApiRFQ {
  id: string
  supplierId: string
  supplierName: string
  sku: string
  productName: string
  quantity: number
  targetUnitPrice: number | null
  deliveryLocation: string
  deliveryDays: number
  status: string
  statusLabel: string
  createdAt: string
}

export interface ApiNegotiationMessage {
  id: number
  sender: 'ecommind' | 'seller' | 'supplier' | 'system'
  kind: 'rfq' | 'offer' | 'counter' | 'accept' | 'decline' | 'info'
  unitPrice: number | null
  text: string
  createdAt: string
}

export interface ApiNegotiationStrategy {
  offer: number; target: number; opening: number; walkAway: number; steps: number[]; quantity: number; summary: string
  competing: { supplierId: string; supplierName: string; unitPrice: number; deliveryDays: number; validTill: string; verified: boolean }[]
}

export interface ApiNegotiation {
  id: string
  rfqId: string
  supplierId: string
  supplierName: string
  sku: string
  productName: string
  quantity: number
  status: string
  statusLabel: string
  latestSupplierPrice: number | null
  latestBuyerPrice: number | null
  agreedUnitPrice: number | null
  supplierDeliveryDays: number | null
  rounds: number
  strategy: ApiNegotiationStrategy | null
  strategyStatus: 'none' | 'proposed' | 'pending_approval' | 'approved' | 'running' | 'done' | 'rejected'
  createdAt: string
  updatedAt: string
  rfq: ApiRFQ
  messages?: ApiNegotiationMessage[]
  escrow: { id: string; status: EscrowStatus; statusLabel: string; amount: number; statusNote: string | null } | null
}

export type EscrowStatus = 'pending' | 'locked' | 'dispatched' | 'delivered' | 'disputed' | 'released' | 'refunded' | 'cancelled'

export interface ApiEscrowLedgerEntry {
  id: string
  time: string
  kind: string
  amount: number
  grossAmount: number | null
  status: string
  memo: string | null
  signature: string
}

export interface ApiEscrow {
  id: string
  negotiationId: string
  rfqId: string
  buyerUserId: number
  supplierId: string
  supplierName: string
  sku: string
  productName: string
  quantity: number
  unitPrice: number
  amount: number
  status: EscrowStatus
  statusLabel: string
  statusNote: string | null
  courier: string | null
  trackingId: string | null
  refundReason: string | null
  createdAt: string
  lockedAt: string | null
  dispatchedAt: string | null
  deliveredAt: string | null
  releasedAt: string | null
  refundedAt: string | null
  cancelledAt: string | null
  /** Goods receipt: units that arrived, and how many passed the quality check. */
  receivedQty: number | null
  passedQty: number | null
  receiptNote: string | null
  /** When the supplier is paid automatically, unless a dispute is raised first. */
  autoReleaseAt: string | null
  paidAmount: number | null
  refundedAmount: number | null
  dueToSupplier?: number
  dueToWallet?: number
  ledger?: ApiEscrowLedgerEntry[]
  evidence?: ApiFile[]
  dispute?: { reason: string; reasonLabel: string; detail: string; claimAmount: number; agreedAmount: number | null; resolutionNote: string | null; openedAt: string; resolvedAt: string | null } | null
}

export interface ApiFile { id: string; fileName: string; contentType: string; size: number; url: string; createdAt: string }

export interface ApiEscrowSummary {
  byStatus: Record<EscrowStatus, { count: number; amount: number }>
  held: number
  heldCount: number
  awaitingFunds: number
  released: number
  refunded: number
  total: number
  autoReleaseDays: number
}

export interface Paged<T> {
  items: T[]
  total: number
  page: number
  pageSize: number
}

export type AgentRunOutcome = 'recommended' | 'queued' | 'waiting' | 'rfq_sent' | 'purchased' | 'applied' | 'skipped' | 'blocked' | 'error'

export interface ApiAgentRunAction {
  kind: 'restock' | 'price'
  sku: string
  productName: string
  outcome: AgentRunOutcome
  detail: string
  ref: string | null
}

export interface ApiAgentRun {
  id: string
  trigger: 'schedule' | 'manual'
  status: 'completed' | 'skipped' | 'failed'
  summary: string
  actions: ApiAgentRunAction[]
  startedAt: string
  finishedAt: string | null
}

export interface ApiAgentRunsResponse {
  runs: ApiAgentRun[]
  schedule: { cron: string; label: string; enabled: boolean }
}

/* ------------------------------------------------------------------ replenishment engine */

export interface ApiQuoteOption {
  quoteId: string; supplierId: string; supplierName: string; supplierShort: string; verified: boolean
  unitPrice: number; deliveryDays: number; moq: number; available: number | null; validTill: string; expired: boolean
  quantity: number; landedCost: number; stockoutCost: number; expectedCost: number; arrivesInTime: boolean
  shortfallDays: number; eligible: boolean; chosen: boolean; rejectedBecause: string[]
}

export interface ApiPlannedQuote {
  quoteId: string; supplierId: string; supplierName: string; verified: boolean; unitPrice: number; quantity: number
  moq: number; deliveryDays: number; total: number; validTill: string; stockoutCost: number
}

export interface ApiReplenishment {
  sku: string; name: string; category: string; icon: string; status: string
  stock: number; inbound: number; inboundOrders: { escrowId: string; quantity: number; status: string; supplierName: string }[]
  position: number; forecastDaily: number; demand30: number; onHandCoverDays: number | null; coverDays: number | null; stockoutDate: string | null
  leadTimeDays: number; safetyStock: number; reorderPoint: number; orderUpTo: number; serviceLevelPct: number
  reorderQty: number; plannedQty: number; daysToReorderPoint: number | null; urgency: 'now' | 'soon' | 'ok'; paused: boolean
  quote: ApiPlannedQuote | null; bestQuote: ApiPlannedQuote | null; unverifiedSupplier: boolean
  alternatives: ApiQuoteOption[]; referenceQuantity: number; why: Why
  inProgress?: string | null
}

/* ------------------------------------------------------------------ ledger-derived supplier history */

export interface ApiPurchaseOrder {
  id: string; negotiationId: string; rfqId: string; orderDate: string; supplierId: string; supplierName: string
  sku: string; productName: string; quantity: number; quotedPrice: number; finalPrice: number; total: number; savings: number
  status: string; statusLabel: string; promisedDays: number | null; actualDays: number | null; onTime: boolean | null
  rounds: number; deliveredAt: string | null
}

export interface ApiSupplierScore {
  deliveryScore: number | null; fulfilmentScore: number | null; priceScore: number | null; negotiationScore: number | null
  overallScore: number | null; basedOn: number; weights: Record<string, number>; missing: string[]
}

export interface ApiSupplierPerformance {
  purchaseOrders: ApiPurchaseOrder[]
  suppliers: { supplierId: string; name: string; location: string; verified: boolean; orders: number; completedOrders: number
    openOrders: number; spend: number; unitsBought: number; savings: number; lastOrderAt: string | null; score: ApiSupplierScore | null }[]
  notifications: { id: string; kind: string; title: string; body: string; ref: string; time: string }[]
  totals: { spend: number; savings: number; orders: number; units: number }
  method: string
}

/* ------------------------------------------------------------------ festival calendar */

export interface ApiFestivalEvent {
  id: string; dbId: number; name: string; kind: 'festival' | 'sale' | 'season' | 'occasion'
  category: 'Major Festival' | 'Mega Sale Event' | 'Seasonal Promotion'
  startDate: string; endDate: string; regions: string[]; categories: string[]; expectedDemandMultiplier: number
  impactRating: 'Extreme' | 'High' | 'Medium'; source: string; confirmed: boolean; dateStatus: 'Confirmed' | 'Estimated'
  editedBySeller: boolean; status: 'Upcoming' | 'Active' | 'Completed'; daysUntil: number; durationDays: number
  suggestedSkus: string[]; suggestedDiscountPct: number; stockBufferNeeded: number; aiRecommendation: string
  description: string; campaignAppliedAt: string | null
}
