/** Response types and labels for Profit & Loss, payouts, channel prices and agent results. Money in paise. */
import type { MetricWindow } from '@/lib/api'
import { formatPaise } from '@/lib/format'

export const CHANNEL_OPTIONS = [
  { id: 'amazon', name: 'Amazon India' }, { id: 'flipkart', name: 'Flipkart' }, { id: 'meesho', name: 'Meesho' },
  { id: 'shopify', name: 'Shopify Storefront' }, { id: 'instagram', name: 'Instagram Shopping' },
] as const

export const COST_LINES = [
  { key: 'gst', label: 'GST', note: '18%, included in the selling price' },
  { key: 'commission', label: 'Commission', note: 'Each channel’s % of the sale, or none where the price qualifies' },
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
/** No commission on a unit sold at zeroCommissionUpTo (paise) or less; null = the channel has no such limit. */
export interface CommissionRule { commissionPct: number; zeroCommissionUpTo: number | null }
export interface FeeRates extends CommissionRule { fixedFee: number; shippingPerUnit: number }
/** reviewedOn: when the estimated commission was last checked against the channel's published fees. */
export interface ChannelFeeRow extends FeeRates { channel: string; name: string; custom: boolean; estimate: FeeRates; reviewedOn: string | null }

const whole = (paise: number) => formatPaise(paise, { decimals: paise % 100 ? 2 : 0 })
/** "up to ₹1,000", or "below ₹1,000" when the limit is one paisa under a whole rupee. */
export const limitText = (paise: number) => ((paise + 1) % 100 === 0 ? `below ${whole(paise + 1)}` : `up to ${whole(paise)}`)
export const commissionText = (r: CommissionRule) => (r.zeroCommissionUpTo && r.commissionPct ? `0% ${limitText(r.zeroCommissionUpTo)}, then ${r.commissionPct}%` : `${r.commissionPct}%`)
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

/** Prices in paise that keep the net margin floor. Commission limits can split them into two ranges. */
export interface PriceRange { from: number; to: number | null }
export const inRanges = (price: number, ranges: PriceRange[]) => ranges.some((r) => price >= r.from && (r.to == null || price <= r.to))
export const rangesText = (ranges: PriceRange[]) => ranges
  .map((r) => ({ from: Math.ceil(r.from / 100) * 100, to: r.to == null ? null : Math.floor(r.to / 100) * 100 }))
  .filter((r) => r.to == null || r.from <= r.to)
  .map((r) => (r.to == null ? `${whole(r.from)} or more` : r.from === r.to ? whole(r.from) : `${whole(r.from)} to ${whole(r.to)}`)).join(', or ')

export interface ChannelEconomics { net: number; netMarginPct: number }
export type PricingMode = 'single' | 'custom' | 'equal_margin'
export interface ChannelPriceRow {
  listingId: string; channel: string; name: string; status: 'active' | 'paused'; price: number; ownPrice: boolean; mrp: number | null
  economics: ChannelEconomics; okPrices: PriceRange[]; targetPrice: number | null; targetEconomics: ChannelEconomics | null; onTarget: boolean | null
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
