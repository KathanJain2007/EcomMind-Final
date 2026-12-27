/**
 * Reorder plan: what to buy now, from whom and for how much.
 *
 * Reads /api/analytics/reorder-plan, which is the replenishment engine the
 * scheduled agent checks also use, so the plan matches what EcomMind would do
 * on its own. Every row carries the engine's "Why".
 */
import { useState } from 'react'
import { useNavigate } from 'react-router'
import { AlertTriangle, CalendarClock, ChevronDown, ClipboardList, Download, Factory, Hourglass, Loader2, Send } from 'lucide-react'
import { toast } from 'sonner'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { Button } from '@/components/ui/button'
import { useReorderPlan, type ReorderItem } from '@/hooks/useReorderPlan'
import { WhyPanel } from '@/components/why/WhyPanel'
import { cx, downloadCSV, formatNum, formatPaise, shortDate } from '@/lib/format'
import { coverText } from '@/lib/stock'
import { PanelError, ProductIcon, StatusBadge } from '@/components/common'

const URGENCY = {
  now: { label: 'Order now', tone: 'danger' as const },
  soon: { label: 'Order soon', tone: 'warning' as const },
  ok: { label: 'No order yet', tone: 'success' as const },
}

const shortSupplier = (name: string) => name.split('—')[0].trim()

export function ReorderPlanSheet({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const navigate = useNavigate()
  const plan = useReorderPlan()
  const [showCovered, setShowCovered] = useState(false)
  const items = plan.data?.items ?? []
  const toOrder = items.filter((i) => i.urgency !== 'ok')
  const covered = items.filter((i) => i.urgency === 'ok')
  const t = plan.data?.totals

  const exportCsv = () => {
    downloadCSV('reorder_plan.csv',
      ['SKU', 'Product', 'Urgency', 'Stock', 'Inbound', 'Reorder point', 'Safety stock', 'Forecast per day', 'Days on hand', 'Days including inbound', 'Runs out', 'Reorder qty', 'Supplier', 'Unit price (₹)', 'Order qty', 'Order total (₹)', 'Delivery days', 'Quote valid till', 'Restock under way'],
      items.map((i) => [i.sku, i.name, URGENCY[i.urgency].label, i.stock, i.inbound, i.reorderPoint, i.safetyStock, i.forecastDaily, i.onHandCoverDays ?? '', i.coverDays ?? '', i.stockoutDate ?? '', i.reorderQty,
        i.quote ? shortSupplier(i.quote.supplierName) : '', i.quote ? i.quote.unitPrice / 100 : '', i.quote?.quantity ?? '',
        i.quote ? i.quote.total / 100 : '', i.quote?.deliveryDays ?? '', i.quote?.validTill ?? '', i.inProgress ?? '']))
    toast.success('Reorder plan exported as CSV')
  }

  const request = (i: ReorderItem) => {
    const q = i.quote ?? i.bestQuote
    if (!q) return
    onOpenChange(false)
    navigate(`/suppliers?rfq=${encodeURIComponent(q.supplierId)}&sku=${encodeURIComponent(i.sku)}&qty=${q.quantity}`)
  }

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent className="w-full overflow-y-auto border-border bg-popover sm:max-w-2xl">
        <SheetHeader className="pb-2">
          <SheetTitle className="flex items-center gap-2 text-lg"><ClipboardList className="h-5 w-5 text-brand-soft" aria-hidden /> Reorder plan</SheetTitle>
          <SheetDescription className="text-xs">{plan.data?.method ?? 'Forecast demand, stock on hand and your supplier quotes.'}</SheetDescription>
        </SheetHeader>

        <div className="space-y-4 px-4 pb-6">
          {plan.error && !plan.data ? <PanelError message={plan.error.message} onRetry={plan.reload} /> : plan.loading ? (
            <div className="flex items-center justify-center py-16 text-sm text-muted-foreground"><Loader2 className="mr-2 h-4 w-4 animate-spin" aria-hidden /> Working out what to reorder…</div>
          ) : (
            <>
              <div className="grid grid-cols-3 gap-3">
                {[
                  { l: 'Products to order now', v: formatNum(t?.products ?? 0) },
                  { l: 'Units, best quotes', v: formatNum(t?.units ?? 0) },
                  { l: 'Estimated spend', v: formatPaise(t?.cost ?? 0) },
                ].map((s) => (
                  <div key={s.l} className="rounded-xl border border-border bg-card/70 p-3">
                    <p className="text-[10px] text-muted-foreground">{s.l}</p>
                    <p className="tabular mt-0.5 text-base font-semibold">{s.v}</p>
                  </div>
                ))}
              </div>
              {t && t.cost > t.dailyBudget && (
                <p className="flex items-start gap-2 rounded-lg border border-warning/30 bg-warning/10 px-3 py-2 text-xs text-warning">
                  <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden />
                  The full plan is above today’s {formatPaise(t.dailyBudget)} mandate budget. Spread it over a few days, or orders above your limits will wait for your approval.
                </p>
              )}

              {toOrder.length === 0 ? (
                <p className="rounded-xl border border-dashed border-border px-4 py-8 text-center text-sm text-muted-foreground">
                  No product needs ordering yet.
                </p>
              ) : (
                <ul className="space-y-3">
                  {toOrder.map((i) => <PlanRow key={i.sku} item={i} maxOrderValue={t?.maxOrderValue ?? 0} onRequest={() => request(i)} onOpenNegotiations={() => { onOpenChange(false); navigate(i.inProgress?.startsWith('ESC') ? `/escrow?id=${i.inProgress}` : `/negotiations/${i.inProgress}`) }} />)}
                </ul>
              )}

              {covered.length > 0 && (
                <div className="rounded-xl border border-border">
                  <button className="flex w-full items-center justify-between px-3 py-2.5 text-left text-xs font-medium" onClick={() => setShowCovered((v) => !v)} aria-expanded={showCovered}>
                    <span>{covered.length} {covered.length === 1 ? 'product doesn’t' : 'products don’t'} need ordering yet</span>
                    <ChevronDown className={cx('h-4 w-4 text-muted-foreground transition-transform', showCovered && 'rotate-180')} aria-hidden />
                  </button>
                  {showCovered && (
                    <ul className="divide-y divide-border border-t border-border">
                      {covered.map((i) => (
                        <li key={i.sku} className="flex items-center gap-3 px-3 py-2 text-xs">
                          <ProductIcon icon={i.icon} className="h-7 w-7" />
                          <span className="min-w-0 flex-1">
                            <span className="block truncate font-medium">{i.name}</span>
                            <span className="tabular block text-muted-foreground">{formatNum(i.stock)} in stock · {formatNum(i.inbound)} on the way · {coverText(i)}</span>
                          </span>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              )}

              <div className="flex justify-end">
                <Button variant="outline" size="sm" onClick={exportCsv} disabled={!items.length}><Download className="h-3.5 w-3.5" aria-hidden /> Export CSV</Button>
              </div>
            </>
          )}
        </div>
      </SheetContent>
    </Sheet>
  )
}

function PlanRow({ item: i, maxOrderValue, onRequest, onOpenNegotiations }: { item: ReorderItem; maxOrderValue: number; onRequest: () => void; onOpenNegotiations: () => void }) {
  const q = i.quote
  return (
    <li className={cx('rounded-xl border bg-card/60 p-3.5', i.urgency === 'now' ? 'border-danger/30' : 'border-border')}>
      <div className="flex items-start gap-3">
        <ProductIcon icon={i.icon} />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <p className="truncate text-sm font-semibold">{i.name}</p>
            <span className="font-mono text-[11px] text-muted-foreground">{i.sku}</span>
            <StatusBadge label={URGENCY[i.urgency].label} tone={URGENCY[i.urgency].tone} pulse={i.urgency === 'now'} />
          </div>
          <p className="mt-1 text-xs text-muted-foreground">
            {formatNum(i.stock)} in stock · {formatNum(i.inbound)} on the way · reorder point {formatNum(i.reorderPoint)} · selling ~{i.forecastDaily}/day
            {' · '}{coverText(i)}
            {i.stockoutDate && <> · <span className={cx(i.urgency === 'now' && 'font-medium text-danger')}>runs out around {shortDate(i.stockoutDate)}</span></>}
          </p>
        </div>
        <div className="text-right">
          <p className="tabular text-lg font-semibold">{formatNum(i.reorderQty || i.plannedQty)}</p>
          <p className="text-[10px] text-muted-foreground">{i.reorderQty ? 'units to order now' : i.plannedQty ? 'units to plan' : 'units needed'}</p>
        </div>
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-3 rounded-lg border border-border bg-secondary/40 px-3 py-2.5">
        {i.inProgress ? (
          <>
            <Hourglass className="h-4 w-4 text-brand-soft" aria-hidden />
            <p className="min-w-0 flex-1 text-xs">A restock is already under way (<span className="font-mono">{i.inProgress}</span>), so it isn’t in the total.</p>
            <Button size="sm" variant="outline" onClick={onOpenNegotiations}>Open</Button>
          </>
        ) : (q ?? i.bestQuote) ? (
          <>
            <Factory className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden />
            <div className="min-w-[12rem] flex-1 text-xs">
              {(() => { const q = (i.quote ?? i.bestQuote)!; return (<>
              <p className="font-medium">{shortSupplier(q.supplierName)} · {formatPaise(q.unitPrice)}/unit × {formatNum(q.quantity)} = <span className="tabular">{formatPaise(q.total)}</span></p>
              <p className="mt-0.5 flex flex-wrap items-center gap-x-2 text-[11px] text-muted-foreground">
                <span>{q.deliveryDays}-day delivery</span>
                <span className="flex items-center gap-1"><CalendarClock className="h-3 w-3" aria-hidden /> quote valid till {shortDate(q.validTill)}</span>
                {q.quantity > i.reorderQty && <span>rounded up to the {formatNum(q.moq)}-unit minimum</span>}
                {maxOrderValue > 0 && q.total > maxOrderValue && <span className="font-medium text-warning">above your {formatPaise(maxOrderValue)} order limit, needs approval</span>}
                {!q.verified && <span className="font-medium text-warning">unverified supplier, always needs your approval</span>}
              </p>
              </>) })()}
            </div>
            <Button size="sm" className="btn-glow border-0 text-white" onClick={onRequest}><Send className="h-3.5 w-3.5" aria-hidden /> Request quotation</Button>
          </>
        ) : (
          <p className="text-xs text-muted-foreground">No valid supplier quote covers this product. Import supplier quotes or request one from the Supplier Marketplace.</p>
        )}
      </div>
      <WhyPanel why={i.why} className="mt-2" />
    </li>
  )
}
