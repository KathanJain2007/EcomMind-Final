import { useApiQuery } from '@/store/DataStore'

import type { ApiPlannedQuote, ApiReplenishment } from '@/lib/api'

export type ReorderQuote = ApiPlannedQuote
export type ReorderItem = ApiReplenishment & { inProgress: string | null }
export interface ReorderPlanResponse {
  items: ReorderItem[]
  totals: { products: number; units: number; cost: number; dailyBudget: number; maxOrderValue: number }
  serviceLevelPct: number
  method: string
}

/** GET /api/analytics/reorder-plan: the replenishment engine's plan (inbound netted off, reorder point with
 *  safety stock, supplier chosen by landed cost plus the cost of running out). */
export function useReorderPlan() {
  return useApiQuery<ReorderPlanResponse>('/api/analytics/reorder-plan', ['products', 'analytics', 'suppliers', 'negotiations', 'escrow'])
}
