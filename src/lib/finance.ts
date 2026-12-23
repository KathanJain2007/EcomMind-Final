/** Response types and labels for Profit & Loss, payouts, channel prices and agent results. Money in paise. */
import type { MetricWindow } from '@/lib/api'

export const CHANNEL_OPTIONS = [
  { id: 'amazon', name: 'Amazon India' }, { id: 'flipkart', name: 'Flipkart' }, { id: 'meesho', name: 'Meesho' },
  { id: 'shopify', name: 'Shopify Storefront' }, { id: 'instagram', name: 'Instagram Shopping' },
] as const

export const COST_LINES = [
  { key: 'gst', label: 'GST', note: '18%, included in the selling price' },
  { key: 'commission', label: 'Commission', note: 'Each channel’s % of the sale' },
  { key: 'fixedFees', label: 'Fixed fees', note: 'Each channel’s fee per order' },
  { key: 'shipping', label: 'Shipping', note: 'Each channel’s rate per unit' },
  { key: 'packaging', label: 'Packaging', note: '₹15 per unit' },
  { key: 'returns', label: 'Returns and failed deliveries', note: 'Expected, from each product’s return rate' },
  { key: 'cogs', label: 'Product cost', note: 'Units sold × unit cost' },
] as const
export type CostKey = (typeof COST_LINES)[number]['key']

export interface PnlLines extends Record<CostKey, number> {
  units: number; orders: number; revenue: number; grossProfit: number; netProfit: number
  grossMarginPct: number | null; netMarginPct: number | null
}
export interface FeeRates { commissionPct: number; fixedFee: number; shippingPerUnit: number }
export interface ChannelFeeRow extends FeeRates { channel: string; name: string; custom: boolean; estimate: FeeRates }
export interface PnlMonth extends PnlLines { month: string; partial: boolean }
export interface PnlReport {
  window: MetricWindow; month: string | null; totals: PnlLines
  deltas: { revenue: number | null; grossProfit: number | null; netProfit: number | null }
  byChannel: (PnlLines & { channel: string; name: string })[]
  byProduct: (PnlLines & { sku: string; name: string; icon: string })[]
  byMonth: PnlMonth[]
  months: string[]; fees: ChannelFeeRow[]; method: string
}

export interface PayoutLines { sale: number; commission: number; shipping: number; gstOnFees: number; tcs: number; tds: number; net: number }
export type PayoutActual = { [K in keyof PayoutLines]: K extends 'net' ? number : number | null } & { other: number | null }
export type PayoutStatus = 'review' | 'missing' | 'matched' | 'not_due'
export interface PayoutRow {
  orderId: string; externalOrderId: string | null; channel: string; channelName: string; productName: string; quantity: number
  orderStatus: string; saleDay: string; dueOn: string | null; status: PayoutStatus; expected: PayoutLines; actual: PayoutActual | null
  flags: { kind: string; label: string; amount: number; why: string }[]; claim: number; settledOn: string | null; settlementRef: string | null
}
export interface PayoutReport {
  since: string; days: number; rows: PayoutRow[]; hasReports: boolean; method: string
  unmatched: { orderRef: string; channel: string; channelName: string; settlementRef: string | null; settledOn: string | null; netPayout: number }[]
  byChannel: { channel: string; name: string; orders: number; expected: number; received: number; claim: number; feePctExpected: number | null; feePctCharged: number | null }[]
  byFlag: { kind: string; label: string; orders: number; amount: number }[]
  totals: {
    settledOrders: number; expected: number; received: number; claim: number; overcharged: number; missing: number; missingOrders: number
    reviewOrders: number; notDue: number; tax: Record<'tcs' | 'tds', { deducted: number; expected: number }>
  }
}

export interface ChannelEconomics { net: number; netMarginPct: number }
export type PricingMode = 'single' | 'custom' | 'equal_margin'
export interface ChannelPriceRow {
  listingId: string; channel: string; name: string; status: 'active' | 'paused'; price: number; ownPrice: boolean; mrp: number | null
  economics: ChannelEconomics; floorPrice: number | null; targetPrice: number | null; targetEconomics: ChannelEconomics | null; onTarget: boolean | null
}
export interface ChannelPrices {
  sku: string; productName: string; mode: PricingMode; targetNetMarginPct: number | null; cataloguePrice: number; cost: number
  minNetMarginPct: number; maxPriceChangePct: number; channels: ChannelPriceRow[]
}
export interface ChannelPriceResult {
  channel: string; oldPrice: number; newPrice: number | null; status: 'applied' | 'queued' | 'unchanged' | 'blocked'; message: string | null; approvalId: string | null
}

export interface AgentOutcomeRow {
  id: number; kind: 'negotiation' | 'restock' | 'reprice'; label: string; ref: string; sku: string; productName: string
  channelName: string | null; actor: string; credited: boolean; status: 'measuring' | 'final' | 'void'; basis: 'recorded' | 'estimated'
  value: number; projected: number | null; why: string; executedAt: string
}
export interface AgentRoi {
  days: number; since: string; method: string
  totals: { value: number; recorded: number; estimated: number; spend: number; net: number; multiple: number | null; actions: number; measuring: number }
  byKind: { kind: AgentOutcomeRow['kind']; label: string; basis: 'recorded' | 'estimated'; actions: number; measuring: number; value: number; projected: number }[]
  outcomes: AgentOutcomeRow[]
  spendByAgent: { agent: string; calls: number; spend: number }[]
}

/** "2026-11" → "Nov 2026". */
export function monthLabel(month: string, style: 'short' | 'long' = 'short'): string {
  const [y, m] = month.split('-').map(Number)
  return new Date(y, m - 1, 1).toLocaleDateString('en-IN', { month: style, year: 'numeric' })
}

/** One line describing how a channel pricing save went. */
export function summarizePriceResults(results: ChannelPriceResult[]): string {
  const count = (s: ChannelPriceResult['status']) => results.filter((r) => r.status === s).length
  const parts = [
    count('applied') && `${count('applied')} updated`, count('queued') && `${count('queued')} waiting for your approval`,
    count('unchanged') && `${count('unchanged')} already right`, count('blocked') && `${count('blocked')} not changed`,
  ].filter(Boolean)
  return parts.length ? parts.join(' · ') : 'No channel prices needed to change.'
}
