import { formatNum } from '@/lib/format'

/** How long stock lasts, as the replenishment engine works it out (backend/app/services/replenishment.py). */
export interface StockCover { onHandCoverDays: number | null; coverDays: number | null; inbound: number }

const days = (n: number) => `${n} ${n === 1 ? 'day' : 'days'}`

export const onHandText = (s: StockCover) => (s.onHandCoverDays == null ? null : `${days(s.onHandCoverDays)} on hand`)

/** The second fact, when stock is on the way. A bundle's own count of units on the way is 0: they belong to its products. */
export const withInboundText = (s: StockCover) =>
  s.coverDays == null || s.coverDays === s.onHandCoverDays ? null
    : `${days(s.coverDays)} including ${s.inbound ? `${formatNum(s.inbound)} on the way` : 'stock on the way'}`

export const coverText = (s: StockCover) => [onHandText(s), withInboundText(s)].filter(Boolean).join(' · ') || 'no sales expected'

export const needsAttention = (status: string) => status === 'Critical' || status === 'Low Stock' || status === 'Out of Stock'
