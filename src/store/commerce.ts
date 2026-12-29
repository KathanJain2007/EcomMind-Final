/**
 * Commerce subsystems from the "full-stack enhancements" work: multi-marketplace
 * selling, AI pricing with safeguards, festival campaigns, supplier scoring,
 * autonomy levels, the approval queue and report history.
 *
 * Backend-backed so far: product prices and price history (/api/products/{sku}/price,
 * /api/price-history), pricing rules (stored in the seller's mandate), the
 * catalogue, the autonomy level and the approval queue (/api/approvals),
 * activity logging, the emergency kill switch and the festival calendar
 * (/api/festivals). Marketplace listings, orders, stock movements and supplier
 * history (/api/suppliers/performance) are read by their pages directly. Only
 * the list of reports this browser exported is kept locally.
 */
import { useCallback, useMemo, useState } from 'react'
import { toast } from 'sonner'
import { type ActivityEvent, type Product } from '@/data/demo'
import { api, ApiError, type ApiApproval, type ApiFestivalEvent, type ApiMandate, type ApiPriceChange } from '@/lib/api'
import { useApiQuery, useDataStore } from '@/store/DataStore'
import {
  type PricingRuleConfig, type PriceChangeLog,
  type AutonomyLevel, type SignedMandate, type ApprovalQueueItem, type GeneratedReportRecord,
  DEFAULT_PRICING_RULES, INITIAL_SIGNED_MANDATE,
} from '@/data/models'

const REPORT_HISTORY_KEY = 'ecommind.report_history'

export interface CommerceDeps {
  auth: { sellerName: string; storeName: string }
  catalog: Product[]
  addActivity: (e: Omit<ActivityEvent, 'id' | 'time'>) => void
  pauseAgents: () => Promise<void>
  /** Signed in with a business: backend reads are allowed. */
  enabled: boolean
}

export interface RepriceResult { success: boolean; queuedForApproval?: boolean; error?: string }

const rupees = (paise: number) => Math.round(paise) / 100
const toPaise = (rupee: number) => Math.round(rupee * 100)

export function useCommerce({ catalog, addActivity, pauseAgents, enabled }: CommerceDeps) {
  const store = useDataStore()
  // Enhanced Sub-Systems State
  // Pricing rules are the seller's mandate; price history is the backend's record of applied changes.
  const mandateQ = useApiQuery<{ mandate: ApiMandate }>(enabled ? '/api/mandate' : null, ['mandate'])
  const historyQ = useApiQuery<{ changes: ApiPriceChange[] }>(enabled ? '/api/price-history?limit=200' : null, ['products'])
  const pricingRules = useMemo<PricingRuleConfig>(() => {
    const m = mandateQ.data?.mandate
    if (!m) return DEFAULT_PRICING_RULES
    return { mode: m.pricingMode, minGrossMarginPct: m.minGrossMarginPct, minNetMarginPct: m.minNetMarginPct,
      serviceLevelPct: m.serviceLevelPct, charmPricing: m.charmPricing, maxDiscountPct: m.maxDiscountPct,
      maxPriceChangePct: m.maxPriceChangePct, enabled: !m.agentsPaused, autoApproveWithinBand: m.pricingMode === 'autonomous' }
  }, [mandateQ.data])
  const priceHistory = useMemo<PriceChangeLog[]>(() => (historyQ.data?.changes ?? []).map((c) => {
    const p = catalog.find((x) => x.sku === c.sku)
    const monthly = Math.round(rupees(c.newPrice - c.oldPrice) * (p?.ownDemand30 ?? 0))
    return {
      id: c.id, timestamp: c.createdAt, sku: c.sku, productName: c.productName, oldPrice: rupees(c.oldPrice), newPrice: rupees(c.newPrice),
      pctChange: c.pctChange, agentResponsible: c.actor, reason: c.reason, status: c.sellerOverride ? 'approved' : 'executed',
      // Channel changes have no monthly figure: the forecast isn't split by channel here.
      expectedProfitImpact: c.channel ? '' : `${monthly >= 0 ? '+' : '−'}₹${Math.abs(monthly).toLocaleString('en-IN')}/month`,
      safeguardsChecked: { minMarginMet: c.safeguards.minMarginMet, maxDiscountMet: c.safeguards.maxDiscountMet, maxChangeMet: c.safeguards.maxChangeMet, commissionsIncluded: true },
      marginPct: c.marginPct, sellerOverride: c.sellerOverride, source: c.source, channelName: c.channelName,
    }
  }), [historyQ.data, catalog])
  // Festival calendar: dated events stored per seller (confirmed or estimated, editable).
  const festivalsQ = useApiQuery<{ events: ApiFestivalEvent[] }>(enabled ? '/api/festivals' : null, ['festivals', 'products', 'mandate'])
  const festivalEvents = useMemo(() => festivalsQ.data?.events ?? [], [festivalsQ.data])

  // Autonomy level lives in the mandate; the approval queue lives on the server.
  const autonomyLevel = (mandateQ.data?.mandate.autonomyLevel ?? 2) as AutonomyLevel
  // The mandate the agents work under, as stored on the server (limits in rupees).
  const signedMandate = useMemo<SignedMandate>(() => {
    const m = mandateQ.data?.mandate
    if (!m) return INITIAL_SIGNED_MANDATE
    return {
      ...INITIAL_SIGNED_MANDATE, autonomyLevel: m.autonomyLevel as AutonomyLevel, revoked: m.agentsPaused,
      spendingLimits: { maxPerTransaction: rupees(m.maxOrderValue), maxDailyBudget: rupees(m.dailyBudget), maxPerCallCost: rupees(m.maxPerCallCost),
        minGrossMarginPct: m.minNetMarginPct, maxDiscountPct: m.maxDiscountPct, maxPriceChangePct: m.maxPriceChangePct },
    }
  }, [mandateQ.data])
  const approvalsQ = useApiQuery<{ approvals: ApiApproval[]; pendingCount: number }>(enabled ? '/api/approvals?limit=200' : null, ['approvals'])
  const approvalQueue = useMemo<ApprovalQueueItem[]>(() => (approvalsQ.data?.approvals ?? []).map((a) => {
    const details: Record<string, unknown> = {}
    for (const [k, v] of Object.entries(a.payload ?? {})) {
      if (v === null || typeof v === 'object' || k === 'followCatalogue' || k === 'manual') continue
      details[k] = /price|amount|total/i.test(k) && typeof v === 'number' ? `₹${rupees(v).toLocaleString('en-IN')}` : v
    }
    if (a.reasons.length) details.needsApprovalBecause = a.reasons.join(', ')
    return {
      id: a.id, createdAt: a.createdAt, agentName: a.agentName, actionType: a.actionType, title: a.title, description: a.description,
      details, financialImpact: rupees(a.financialImpact), status: a.status, reviewedAt: a.decidedAt ?? undefined,
      reviewedBy: a.decidedBy ?? undefined, rejectionReason: a.rejectionReason ?? undefined, lastError: a.lastError ?? undefined,
    }
  }), [approvalsQ.data])

  const [reportHistory, setReportHistory] = useState<GeneratedReportRecord[]>(() => {
    try {
      const raw = localStorage.getItem(REPORT_HISTORY_KEY)
      if (raw) return JSON.parse(raw)
    } catch { /* ignore */ }
    return []
  })

  /** Refresh server-backed commerce data after the demo business loads. */
  const seedCommerceDemo = useCallback(() => {
    store.invalidate('festivals', 'mandate', 'approvals')
  }, [store])

  /** Clear this browser's exported-report list on sign-out. */
  const resetCommerce = useCallback(() => {
    setReportHistory([])
  }, [])

  // Feature 4: AI Dynamic Pricing with strict financial safeguards
  const updatePricingRules = useCallback(async (rules: Partial<PricingRuleConfig>) => {
    const body: Partial<ApiMandate> = {}
    if (rules.mode) body.pricingMode = rules.mode
    if (rules.minGrossMarginPct !== undefined) body.minGrossMarginPct = rules.minGrossMarginPct
    if (rules.minNetMarginPct !== undefined) body.minNetMarginPct = rules.minNetMarginPct
    if (rules.charmPricing !== undefined) body.charmPricing = rules.charmPricing
    if (rules.maxDiscountPct !== undefined) body.maxDiscountPct = rules.maxDiscountPct
    if (rules.maxPriceChangePct !== undefined) body.maxPriceChangePct = rules.maxPriceChangePct
    try {
      const res = await api<{ mandate: ApiMandate }>('/api/mandate', { method: 'PATCH', body })
      store.setData('/api/mandate', { ...(mandateQ.data ?? {}), mandate: res.mandate })
      store.invalidate('mandate')
      if (rules.mode) toast.success('Pricing mode saved', { description: `Stored in your mandate: ${rules.mode}.` })
    } catch (e) {
      toast.error('Couldn’t save pricing rules', { description: e instanceof ApiError ? e.message : undefined })
      store.invalidate('mandate')
    }
  }, [store, mandateQ.data])

  /** Change a product's price through the backend. Prices in rupees. Changes outside the mandate go to the approval queue. */
  const executeReprice = useCallback(async (sku: string, newPrice: number, agentName: string, reason: string, channel?: string): Promise<RepriceResult> => {
    const seller = agentName.toLowerCase().startsWith('seller')
    try {
      const res = await api<{ change: ApiPriceChange | null; approval: ApiApproval | null }>(`/api/products/${encodeURIComponent(sku)}/price`, {
        body: { newPrice: toPaise(newPrice), reason, source: seller ? 'seller' : 'agent', actor: seller ? undefined : agentName, channel },
      })
      if (res.approval) {
        store.invalidate('approvals', 'activity')
        toast.warning('Price change sent for approval', { description: `${res.approval.description} Review it in Agent Activity → Approval queue.` })
        return { success: false, queuedForApproval: true }
      }
      const c = res.change!
      store.invalidate('products', 'analytics', 'activity', 'orders')
      toast.success(`Repriced ${c.productName}${c.channelName ? ` on ${c.channelName}` : ''}`, {
        description: `₹${rupees(c.oldPrice)} → ₹${rupees(c.newPrice)} · net margin ${c.marginPct}%${c.channel ? '' : ' on the channel that earns least'}.`,
      })
      return { success: true }
    } catch (e) {
      const msg = e instanceof ApiError ? e.message : 'The price wasn’t changed. Try again.'
      toast.error('Price not changed', { description: msg })
      return { success: false, error: msg }
    }
  }, [store])

  // Feature 5: Festival Intelligence & Campaign Execution
  const applyFestivalCampaign = useCallback(async (festivalId: string, discountPct: number, skus: string[]) => {
    const fest = festivalEvents.find((f) => f.id === festivalId)
    if (!fest) return { success: false, message: 'Festival not found' }
    const items = skus.map((sku) => catalog.find((p) => p.sku === sku)).filter((p): p is Product => !!p)
    if (!items.length) return { success: false, message: 'None of the campaign products are in your catalogue.' }
    const changes = items.map((p) => ({ sku: p.sku, newPrice: toPaise(Math.round(p.price * (1 - discountPct / 100))), expectedPrice: toPaise(p.price) }))
    const reason = `${fest.name} campaign · ${discountPct}% festive discount`
    try {
      const res = await api<{ approval: ApiApproval | null }>('/api/products/prices', { body: { changes, reason, source: 'festival', actor: 'Festival Intelligence Agent', ref: festivalId.slice(0, 40) } })
      if (res.approval) {
        store.invalidate('approvals', 'activity')
        toast.warning('Campaign sent for approval', { description: res.approval.description })
        return { success: true, queued: true, message: 'Queued for seller authorization.' }
      }
      store.invalidate('products', 'analytics', 'activity', 'orders', 'festivals')
      toast.success(`Campaign Activated: ${fest.name}`, { description: `${discountPct}% festive pricing applied to ${items.length} SKUs in your catalogue.` })
      return { success: true, message: 'Campaign activated successfully.' }
    } catch (e) {
      const msg = e instanceof ApiError ? e.message : 'The campaign wasn’t applied. Try again.'
      toast.error('Campaign not applied', { description: msg })
      return { success: false, message: msg }
    }
  }, [festivalEvents, catalog, store])

  // Feature 7 & 10: AI Autonomy & Approval Queue
  const setAutonomyLevel = useCallback(async (lvl: AutonomyLevel) => {
    const labels: Record<AutonomyLevel, string> = {
      1: 'Level 1 – Advisory Mode',
      2: 'Level 2 – Approval-Based Execution',
      3: 'Level 3 – Restricted Autonomous Execution',
    }
    try {
      const res = await api<{ mandate: ApiMandate }>('/api/mandate', { method: 'PATCH', body: { autonomyLevel: lvl } })
      store.setData('/api/mandate', { ...(mandateQ.data ?? {}), mandate: res.mandate })
      store.invalidate('mandate', 'activity')
      toast.success(`Autonomy updated: ${labels[lvl]}`, { description: 'Saved to your mandate on the server.' })
    } catch (e) {
      toast.error('Autonomy level not saved', { description: e instanceof ApiError ? e.message : undefined })
    }
  }, [store, mandateQ.data])

  /** Approve on the server: it executes the action exactly once and records who approved it. */
  const approveQueuedAction = useCallback(async (id: string) => {
    try {
      const a = await api<ApiApproval>(`/api/approvals/${id}/approve`, { method: 'POST' })
      store.invalidate('approvals', 'products', 'analytics', 'activity', 'orders', 'negotiations', 'escrow', 'wallet')
      if (a.actionType === 'bulk_price_change') store.invalidate('festivals')
      if (a.actionType === 'book_courier') toast.success('Approved', { description: 'The booking has started. See the result under Selling → Shipping.' })
      else toast.success('Approved and executed', { description: a.title })
    } catch (e) {
      store.invalidate('approvals')
      toast.error('Approval couldn’t be executed', { description: e instanceof ApiError ? `${e.message} The request is still pending.` : undefined })
    }
  }, [store])

  const rejectQueuedAction = useCallback(async (id: string, reason = 'Declined by the seller') => {
    try {
      await api(`/api/approvals/${id}/reject`, { method: 'POST', body: { reason } })
      store.invalidate('approvals', 'activity', 'escrow', 'orders')
      toast.info('Request declined', { description: reason })
    } catch (e) {
      toast.error('Couldn’t decline', { description: e instanceof ApiError ? e.message : undefined })
    }
  }, [store])

  const emergencyKillSwitch = useCallback(() => {
    void pauseAgents() // server-side pause: the backend then refuses every agent call
    addActivity({
      agent: 'Security System',
      action: 'EMERGENCY AI KILL-SWITCH TRIGGERED',
      status: 'warning',
      detail: 'All autonomous operations halted and agents paused on the server. Mandate token revoked.',
    })
    toast.error('EMERGENCY KILL-SWITCH ACTIVE', { description: 'All AI agent operations halted across your business.' })
  }, [addActivity, pauseAgents])

  // Feature 1: Report History Persistence
  const saveGeneratedReport = useCallback((recordData: Omit<GeneratedReportRecord, 'id' | 'generatedAt'>) => {
    const newRecord: GeneratedReportRecord = {
      ...recordData,
      id: `RPT-${Date.now().toString().slice(-6)}`,
      generatedAt: new Date().toISOString(),
    }
    setReportHistory((prev) => {
      const next = [newRecord, ...prev]
      localStorage.setItem(REPORT_HISTORY_KEY, JSON.stringify(next.slice(0, 50)))
      return next
    })
    return newRecord
  }, [])


  return {
    pricingRules, priceHistory, festivalEvents, autonomyLevel, signedMandate, approvalQueue, reportHistory,
    executeReprice, updatePricingRules, applyFestivalCampaign, setAutonomyLevel, approveQueuedAction,
    rejectQueuedAction, emergencyKillSwitch, saveGeneratedReport,
    seedCommerceDemo, resetCommerce,
  }
}

export type CommerceState = ReturnType<typeof useCommerce>
