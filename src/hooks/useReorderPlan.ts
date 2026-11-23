import { useApiQuery } from '@/store/DataStore'

export interface ReorderQuote {
  quoteId: string; supplierId: string; supplierName: string; unitPrice: number; quantity: number; moq: number
  deliveryDays: number; total: number; validTill: string
}
export interface ReorderItem {
  sku: string; name: string; category: string; icon: string; stock: number; status: string
  forecastDaily: number; coverDays: number | null; stockoutDate: string | null; demand30: number; reorderQty: number
  urgency: 'now' | 'soon' | 'ok'; inProgress: string | null; quote: ReorderQuote | null
}
export interface ReorderPlanResponse {
  items: ReorderItem[]
  totals: { products: number; units: number; cost: number; dailyBudget: number; maxOrderValue: number }
  method: string
}

/** GET /api/analytics/reorder-plan: forecast need per product priced at the cheapest valid quote. */
export function useReorderPlan() {
  return useApiQuery<ReorderPlanResponse>('/api/analytics/reorder-plan', ['products', 'analytics', 'suppliers', 'negotiations', 'escrow'])
}
