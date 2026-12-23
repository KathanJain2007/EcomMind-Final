import type { ApiForecastAccuracy } from '@/lib/api'
import { useApiQuery } from '@/store/DataStore'
import { formatNum } from '@/lib/format'
import { ChartCard, PanelError, ProductIcon, StatusBadge } from '@/components/common'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'

/** How well the forecast predicted the last two weeks, per product. */
export function ForecastAccuracy() {
  const q = useApiQuery<ApiForecastAccuracy>('/api/analytics/forecast-accuracy', ['analytics', 'products', 'festivals'])
  const a = q.data
  return (
    <ChartCard
      title="Forecast accuracy by product"
      subtitle="The last 14 days, predicted using only the days before them, against what sold"
      action={a?.accuracyPct != null ? <StatusBadge label={`${a.accuracyPct}% average daily accuracy`} tone="info" /> : undefined}
    >
      {q.error && <PanelError message={q.error.message} onRetry={q.reload} />}
      {q.loading && <Skeleton className="h-40" />}
      {a && (
        <>
          <div className="overflow-x-auto rounded-lg border border-border">
            <Table>
              <TableHeader>
                <TableRow className="border-border hover:bg-transparent">
                  {['Product', 'Predicted', 'Sold', 'Daily accuracy', '14-day total', 'Days in range', 'Next 30 days'].map((h) => (
                    <TableHead key={h} className="whitespace-nowrap text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">{h}</TableHead>
                  ))}
                </TableRow>
              </TableHeader>
              <TableBody>
                {a.products.map((p) => (
                  <TableRow key={p.sku} className="border-border">
                    <TableCell>
                      <div className="flex items-center gap-2.5">
                        <ProductIcon icon={p.icon} />
                        <div><p className="whitespace-nowrap text-sm font-medium">{p.name}</p><p className="text-[11px] text-muted-foreground">{p.basisNote}</p></div>
                      </div>
                    </TableCell>
                    {p.backtest ? (
                      <>
                        <TableCell className="tabular">{formatNum(p.backtest.predicted)}</TableCell>
                        <TableCell className="tabular">{formatNum(p.backtest.sold)}</TableCell>
                        <TableCell className="tabular font-semibold">{p.backtest.accuracyPct}%</TableCell>
                        <TableCell className="tabular">{p.backtest.totalAccuracyPct}%</TableCell>
                        <TableCell className="tabular">{p.backtest.inRangePct}%</TableCell>
                      </>
                    ) : <TableCell colSpan={5} className="text-xs text-muted-foreground">Needs 6 weeks of sales before it can be tested</TableCell>}
                    <TableCell className="tabular whitespace-nowrap">{p.basis === 'none' ? <span className="text-muted-foreground">No sales yet</span> : <>{formatNum(p.range30.p10)} to {formatNum(p.range30.p90)} <span className="text-muted-foreground">units</span></>}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
          <p className="mt-3 text-xs text-muted-foreground">{a.method}</p>
        </>
      )}
    </ChartCard>
  )
}
