import { useState } from 'react'
import { AlertTriangle, Send, Sparkles } from 'lucide-react'
import { useApp } from '@/store/AppContext'
import { useApiQuery } from '@/store/DataStore'
import type { ApiReplenishment, ApiSupplierPerformance, ApiSupplierScore } from '@/lib/api'
import { cx, formatDate, formatNum, formatPaise } from '@/lib/format'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Label } from '@/components/ui/label'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Badge } from '@/components/ui/badge'
import { Progress } from '@/components/ui/progress'
import { WhyPanel } from '@/components/why/WhyPanel'

/* Supplier relationship intelligence. Every number here is derived on the server from
   the seller's escrow-backed purchase orders and the replenishment engine. */

function usePerformance() {
  return useApiQuery<ApiSupplierPerformance>('/api/suppliers/performance', ['escrow', 'negotiations', 'suppliers'])
}

const SCORE_LABELS: [keyof ApiSupplierScore, string, string][] = [
  ['deliveryScore', 'Delivered on time', 'delivery'],
  ['fulfilmentScore', 'Orders fulfilled (not refunded)', 'fulfilment'],
  ['priceScore', 'Price vs best paid for the same product', 'price'],
  ['negotiationScore', 'Discount won in negotiation', 'negotiation'],
]

export function SupplierScores() {
  const { data, loading } = usePerformance()
  if (loading && !data) return <div className="card-surface p-12 text-center text-xs text-muted-foreground">Loading supplier history…</div>
  if (!data || data.purchaseOrders.length === 0) return <EmptyHistory />
  return (
    <div className="space-y-4">
      <p className="text-xs text-muted-foreground">{data.method}</p>
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        {data.suppliers.map((s) => (
          <Card key={s.supplierId} className="card-surface">
            <CardContent className="space-y-4 p-5">
              <div className="flex items-start justify-between gap-3">
                <div>
                  <h4 className="text-sm font-bold text-foreground">{s.name}</h4>
                  <p className="text-xs text-muted-foreground">
                    {s.location} · {s.orders} {s.orders === 1 ? 'order' : 'orders'} · {s.completedOrders} paid out
                  </p>
                  {!s.verified && <Badge variant="outline" className="mt-1.5 border-warning/40 text-[10px] text-warning">Unverified</Badge>}
                </div>
                <div className="rounded-xl border border-border bg-brand/10 p-2 text-center">
                  <span className="tabular text-xl font-extrabold text-brand-soft">{s.score?.overallScore ?? '—'}</span>
                  <span className="block text-[9px] font-semibold uppercase text-muted-foreground">Score / 100</span>
                </div>
              </div>
              {s.score ? (
                <div className="space-y-2 border-t border-border pt-2">
                  {SCORE_LABELS.map(([k, label, w]) => {
                    const v = s.score?.[k] as number | null
                    return (
                      <div key={k} className="space-y-1">
                        <div className="flex justify-between text-xs">
                          <span className="text-muted-foreground">{label} ({s.score?.weights[w]}%)</span>
                          <span className="font-semibold">{v === null ? 'No data yet' : `${v}%`}</span>
                        </div>
                        <Progress value={v ?? 0} className="h-1.5" />
                      </div>
                    )
                  })}
                  <p className="pt-1 text-[11px] text-muted-foreground">Based on {s.score.basedOn} purchase {s.score.basedOn === 1 ? 'order' : 'orders'}.</p>
                </div>
              ) : (
                <p className="border-t border-border pt-3 text-xs text-muted-foreground">No purchase orders yet, so there's nothing to score.</p>
              )}
              <dl className="grid grid-cols-3 gap-2 rounded-lg border border-border bg-secondary/30 p-3 text-center text-[11px]">
                <div><dt className="text-muted-foreground">Spend</dt><dd className="tabular font-semibold text-foreground">{formatPaise(s.spend)}</dd></div>
                <div><dt className="text-muted-foreground">Units</dt><dd className="tabular font-semibold text-foreground">{formatNum(s.unitsBought)}</dd></div>
                <div><dt className="text-muted-foreground">Saved</dt><dd className="tabular font-semibold text-success">{formatPaise(s.savings)}</dd></div>
              </dl>
            </CardContent>
          </Card>
        ))}
      </div>
    </div>
  )
}

/** The replenishment engine's supplier choice for one product, with every quote it weighed. */
export function AiProcurementSelector({ onRequestRfq }: { onRequestRfq: (supplierId: string, sku: string) => void }) {
  const { catalog } = useApp()
  const [sku, setSku] = useState(catalog[0]?.sku ?? '')
  const active = sku || catalog[0]?.sku || ''
  const { data: item, loading } = useApiQuery<ApiReplenishment>(active ? `/api/analytics/replenishment/${active}` : null, ['products', 'suppliers', 'escrow', 'mandate'])
  const pick = item?.quote ?? item?.bestQuote ?? null
  return (
    <Card className="card-surface">
      <CardContent className="space-y-5 p-5">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border pb-3">
          <div className="flex items-center gap-2">
            <Sparkles className="h-4 w-4 text-brand-soft" aria-hidden />
            <h3 className="text-sm font-semibold text-foreground">Supplier choice from the replenishment engine</h3>
          </div>
          <div className="flex items-center gap-2">
            <Label className="text-xs text-muted-foreground">Product</Label>
            <Select value={active} onValueChange={setSku}>
              <SelectTrigger className="h-9 w-64 text-xs"><SelectValue placeholder="Choose a product" /></SelectTrigger>
              <SelectContent>
                {catalog.map((p) => <SelectItem key={p.sku} value={p.sku}>{p.name} ({p.sku})</SelectItem>)}
              </SelectContent>
            </Select>
          </div>
        </div>

        {loading && !item && <p className="text-xs text-muted-foreground">Working out the order…</p>}
        {item && (
          <>
            <div className="grid grid-cols-2 gap-3 text-xs sm:grid-cols-4">
              <Stat label="Stock + inbound" value={`${formatNum(item.stock)} + ${formatNum(item.inbound)}`} />
              <Stat label="Reorder point" value={formatNum(item.reorderPoint)} />
              <Stat label="Safety stock" value={`${formatNum(item.safetyStock)} (${item.serviceLevelPct}% service)`} />
              <Stat label="Order now" value={item.reorderQty ? `${formatNum(item.reorderQty)} units` : item.plannedQty ? `Plan ${formatNum(item.plannedQty)}` : 'Nothing'} />
            </div>

            <div className="rounded-xl border border-brand/40 bg-brand/5 p-4 space-y-3">
              {pick ? (
                <div className="flex flex-wrap items-center gap-2">
                  <Badge className="bg-brand text-xs text-white">Engine's pick</Badge>
                  <span className="text-sm font-bold text-foreground">{pick.supplierName}</span>
                  <span className="text-xs text-muted-foreground">
                    {formatPaise(pick.unitPrice)}/unit · {pick.deliveryDays} days · MOQ {formatNum(pick.moq)}
                  </span>
                  {!pick.verified && (
                    <Badge variant="outline" className="gap-1 border-warning/40 text-[10px] text-warning">
                      <AlertTriangle className="h-3 w-3" aria-hidden /> Unverified: always needs your approval
                    </Badge>
                  )}
                </div>
              ) : (
                <p className="text-xs text-muted-foreground">No valid quote for this product. Ask suppliers for a fresh one.</p>
              )}
              <WhyPanel why={item.why} defaultOpen />

              <div>
                <p className="mb-2 text-[11px] font-semibold uppercase text-muted-foreground">
                  Every quote compared at {formatNum(item.referenceQuantity)} units (landed cost + cost of running out)
                </p>
                <div className="divide-y divide-border rounded-lg border border-border bg-card/50 text-xs">
                  {item.alternatives.map((a) => (
                    <div key={a.quoteId} className={cx('flex flex-wrap items-center justify-between gap-2 p-3', a.chosen && 'bg-brand/10 font-medium')}>
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-semibold">{a.supplierShort}</span>
                        <span className="text-muted-foreground">· {formatPaise(a.unitPrice)}/unit</span>
                        <span className="text-muted-foreground">· {a.deliveryDays} days</span>
                        <span className="text-muted-foreground">· valid till {formatDate(a.validTill)}</span>
                      </div>
                      <div className="flex flex-wrap items-center gap-2">
                        {a.eligible && <span className="tabular text-[11px] text-muted-foreground">Expected {formatPaise(a.expectedCost)}</span>}
                        {a.expired ? (
                          <Badge variant="destructive" className="text-[10px]">Expired</Badge>
                        ) : a.chosen ? (
                          <Badge className="text-[10px]">Chosen</Badge>
                        ) : (
                          <Badge variant="secondary" className="text-[10px]">{a.rejectedBecause[0] ?? (a.arrivesInTime ? 'Costs more' : 'Arrives too late')}</Badge>
                        )}
                      </div>
                    </div>
                  ))}
                  {item.alternatives.length === 0 && <p className="p-3 text-muted-foreground">No supplier quotes for this product.</p>}
                </div>
              </div>

              {pick && (
                <div className="flex justify-end pt-1">
                  <Button size="sm" className="btn-glow gap-1.5 border-0 text-xs text-white" onClick={() => onRequestRfq(pick.supplierId, item.sku)}>
                    <Send className="h-3.5 w-3.5" aria-hidden /> Request a quote from {pick.supplierName.split('—')[0].trim()}
                  </Button>
                </div>
              )}
            </div>
          </>
        )}
      </CardContent>
    </Card>
  )
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-lg border border-border bg-secondary/30 p-3">
      <p className="text-[11px] text-muted-foreground">{label}</p>
      <p className="tabular mt-0.5 font-semibold text-foreground">{value}</p>
    </div>
  )
}

export function PurchaseHistory() {
  const { data, loading } = usePerformance()
  if (loading && !data) return <div className="card-surface p-12 text-center text-xs text-muted-foreground">Loading purchase orders…</div>
  if (!data || data.purchaseOrders.length === 0) return <EmptyHistory />
  return (
    <Card className="card-surface overflow-hidden">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-5 py-3.5">
        <h4 className="text-sm font-semibold text-foreground">Purchase orders (from your escrow ledger)</h4>
        <span className="text-xs text-muted-foreground">
          {data.totals.orders} orders · {formatPaise(data.totals.spend)} spent · {formatPaise(data.totals.savings)} saved in negotiation
        </span>
      </div>
      <Table>
        <TableHeader>
          <TableRow className="border-border hover:bg-transparent">
            {['Escrow', 'Date', 'Supplier', 'Product & qty', 'First quote', 'Agreed', 'Total', 'Delivery', 'Status'].map((h) => (
              <TableHead key={h} className="text-[11px] font-semibold uppercase text-muted-foreground">{h}</TableHead>
            ))}
          </TableRow>
        </TableHeader>
        <TableBody>
          {data.purchaseOrders.map((p) => (
            <TableRow key={p.id} className="border-border text-xs hover:bg-secondary/40">
              <TableCell className="font-mono font-medium">{p.id}</TableCell>
              <TableCell className="whitespace-nowrap text-muted-foreground">{formatDate(p.orderDate)}</TableCell>
              <TableCell className="font-medium">{p.supplierName}</TableCell>
              <TableCell>{formatNum(p.quantity)} × {p.productName}</TableCell>
              <TableCell className="tabular text-muted-foreground">{formatPaise(p.quotedPrice)}</TableCell>
              <TableCell className="tabular font-bold text-success">{formatPaise(p.finalPrice)}</TableCell>
              <TableCell className="tabular font-semibold">{formatPaise(p.total)}</TableCell>
              <TableCell className="whitespace-nowrap text-muted-foreground">
                {p.actualDays !== null ? `${p.actualDays} of ${p.promisedDays ?? '—'} days${p.onTime === false ? ' (late)' : ''}` : p.promisedDays ? `${p.promisedDays} days promised` : '—'}
              </TableCell>
              <TableCell><Badge variant="outline" className="text-[10px] uppercase">{p.statusLabel}</Badge></TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </Card>
  )
}

function EmptyHistory() {
  return <div className="card-surface p-12 text-center text-xs text-muted-foreground">No purchase orders yet. Agree a deal with a supplier and fund its escrow, and its history and score show up here.</div>
}
