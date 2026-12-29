import { useRef, useState } from 'react'
import { Link } from 'react-router'
import { AlertTriangle, CalendarClock, ChevronDown, Download, HandCoins, IndianRupee, Info, Loader2, Receipt, Upload } from 'lucide-react'
import { toast } from 'sonner'
import { useApp } from '@/store/AppContext'
import { buildUrl, useApiQuery, useDataStore } from '@/store/DataStore'
import { ApiError } from '@/lib/api'
import { CHANNEL_OPTIONS, type PayoutReport, type PayoutRow, type PayoutStatus } from '@/lib/finance'
import { summarize, uploadImport } from '@/lib/imports'
import { cx, downloadCSV, formatDate, formatNum, formatPaise } from '@/lib/format'
import { ChartCard, EmptyState, MetricCard, PageHeader, PanelError, StatusBadge } from '@/components/common'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'

const STATUS: Record<PayoutStatus, { label: string; tone: 'success' | 'warning' | 'danger' | 'neutral' }> = {
  review: { label: 'Check this', tone: 'warning' }, missing: { label: 'Overdue', tone: 'danger' },
  matched: { label: 'Matches', tone: 'success' }, not_due: { label: 'Not due yet', tone: 'neutral' },
}
const LINES = [
  { key: 'sale', label: 'Sale value' }, { key: 'commission', label: 'Commission and fixed fee' }, { key: 'shipping', label: 'Shipping' },
  { key: 'other', label: 'Other charges' }, { key: 'gstOnFees', label: 'GST on fees' }, { key: 'tcs', label: 'TCS (GST)' },
  { key: 'tds', label: 'TDS (income tax)' }, { key: 'net', label: 'Payout' },
] as const
const money = (p: number) => formatPaise(p, { decimals: p % 100 ? 2 : 0 })

export default function Payouts() {
  const store = useDataStore()
  const { demoLoaded } = useApp()
  const [days, setDays] = useState('90')
  const [channel, setChannel] = useState('all')
  const [status, setStatus] = useState<'all' | PayoutStatus>('all')
  const [open, setOpen] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const fileRef = useRef<HTMLInputElement>(null)
  const q = useApiQuery<PayoutReport>(buildUrl('/api/settlements', { days, channel: channel === 'all' ? undefined : channel }), ['orders', 'products', 'analytics'])
  const r = q.data
  const t = r?.totals
  const rows = (r?.rows ?? []).filter((x) => status === 'all' || x.status === status)
  const claims = (r?.rows ?? []).filter((x) => x.claim > 0)

  const upload = async (files: FileList) => {
    setBusy(true)
    try {
      for (const file of Array.from(files)) {
        try {
          for (const b of await uploadImport(file, { dataset: 'settlements' })) {
            const failed = b.status === 'failed'
            ;(b.duplicate ? toast.info : failed ? toast.error : b.failed ? toast.warning : toast.success)(
              b.duplicate ? 'Already imported' : failed ? `${file.name}: nothing imported` : `${file.name} imported`,
              { description: failed ? b.errors[0]?.message ?? 'No valid rows.' : b.failed ? `${summarize(b)} First problem: ${b.errors[0]?.message ?? ''}` : summarize(b) })
          }
        } catch (e) {
          toast.error(`${file.name} wasn’t imported`, { description: e instanceof ApiError ? e.message : undefined })
        }
      }
    } finally {
      setBusy(false)
      store.invalidate('orders', 'products', 'analytics', 'activity')
    }
  }

  const exportClaims = () => downloadCSV('payout-claims.csv',
    ['Channel', 'Marketplace order', 'EcomMind order', 'Product', 'Sale date', 'Expected payout', 'Received', 'Amount to claim', 'Why'],
    claims.map((x) => [x.channelName, x.externalOrderId ?? '', x.orderId, x.productName, x.saleDay, (x.expected.net / 100).toFixed(2), x.actual ? (x.actual.net / 100).toFixed(2) : 'Not received', (x.claim / 100).toFixed(2), x.flags.map((f) => f.why).join(' ')]))

  const importButton = (
    <Button size="sm" className="btn-glow border-0 text-white" onClick={() => fileRef.current?.click()} disabled={busy}>
      {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden /> : <Upload className="h-3.5 w-3.5" aria-hidden />} Import payout report
    </Button>
  )

  return (
    <div>
      <PageHeader title="Payouts" subtitle="Compare what each marketplace paid you with what it should have paid, order by order."
        actions={<><Button variant="outline" size="sm" onClick={exportClaims} disabled={!claims.length}><Download className="h-3.5 w-3.5" aria-hidden /> Export claims</Button>{importButton}</>} />
      <input ref={fileRef} type="file" accept=".csv,.xlsx,.txt,.tsv" multiple className="sr-only" tabIndex={-1} aria-label="Upload payout reports" onChange={(e) => { if (e.target.files?.length) void upload(e.target.files); e.target.value = '' }} />

      {q.error && <div className="mb-4"><PanelError message={q.error.message} onRetry={q.reload} /></div>}

      {r && !r.rows.length && !r.hasReports && days === '90' && channel === 'all' ? (
        <EmptyState title="No payouts to check yet"
          body="Record your orders with the marketplace’s order number, then import the payout report you download from the marketplace. A CSV template is on the Import Data page."
          action={<div className="flex flex-wrap justify-center gap-2"><Button variant="outline" size="sm" asChild><Link to="/selling?tab=orders">Record orders</Link></Button><Button variant="outline" size="sm" asChild><Link to="/import">Get the template</Link></Button></div>} />
      ) : (
        <>
          <div className="mb-4 flex flex-wrap items-center gap-2">
            <Select value={days} onValueChange={setDays}>
              <SelectTrigger className="w-40" aria-label="Period"><SelectValue /></SelectTrigger>
              <SelectContent>{['30', '90', '180', '365'].map((d) => <SelectItem key={d} value={d}>Last {d} days</SelectItem>)}</SelectContent>
            </Select>
            <Select value={channel} onValueChange={setChannel}>
              <SelectTrigger className="w-44" aria-label="Channel"><SelectValue /></SelectTrigger>
              <SelectContent><SelectItem value="all">All channels</SelectItem>{CHANNEL_OPTIONS.map((c) => <SelectItem key={c.id} value={c.id}>{c.name}</SelectItem>)}</SelectContent>
            </Select>
            {demoLoaded && <span className="text-[11px] text-muted-foreground">Demo data: these orders and payout reports are samples.</span>}
          </div>

          <div className="mb-4 grid grid-cols-2 gap-3 xl:grid-cols-4">
            <MetricCard loading={q.loading} label="To Claim Back" value={money(t?.claim ?? 0)} hint={t ? `${claims.length} order${claims.length === 1 ? '' : 's'}` : undefined} icon={<HandCoins className="h-4 w-4" aria-hidden />} />
            <MetricCard loading={q.loading} label="Received" value={money(t?.received ?? 0)} hint={t ? `${money(t.expected)} expected` : undefined} icon={<IndianRupee className="h-4 w-4" aria-hidden />} />
            <MetricCard loading={q.loading} label="Overdue Payouts" value={money(t?.missing ?? 0)} hint={t ? `${formatNum(t.missingOrders)} order${t.missingOrders === 1 ? '' : 's'}` : undefined} icon={<AlertTriangle className="h-4 w-4" aria-hidden />} />
            <MetricCard loading={q.loading} label="Not Due Yet" value={money(t?.notDue ?? 0)} hint="delivered recently" icon={<CalendarClock className="h-4 w-4" aria-hidden />} />
          </div>

          <div className="mb-4 grid gap-4 xl:grid-cols-3">
            <ChartCard title="What’s wrong" subtitle="Before the 18% GST charged on fees">
              <ul className="divide-y divide-border">
                {(r?.byFlag ?? []).map((f) => (
                  <li key={f.kind} className="flex items-baseline justify-between gap-3 py-2 text-sm">
                    <span>{f.label}<span className="block text-[11px] text-muted-foreground">{f.orders} order{f.orders === 1 ? '' : 's'}</span></span>
                    <span className="tabular whitespace-nowrap font-semibold">{money(f.amount)}</span>
                  </li>
                ))}
                {r && !r.byFlag.length && <li className="py-6 text-center text-xs text-muted-foreground">Nothing to query in this period.</li>}
              </ul>
            </ChartCard>
            <ChartCard title="Fee rate by channel" subtitle="Commission and fixed fee as a share of sales">
              <table className="w-full text-xs">
                <thead><tr className="text-left text-[11px] text-muted-foreground"><th className="pb-1.5 font-medium">Channel</th><th className="pb-1.5 text-right font-medium">Agreed</th><th className="pb-1.5 text-right font-medium">Charged</th><th className="pb-1.5 text-right font-medium">To claim</th></tr></thead>
                <tbody>
                  {(r?.byChannel ?? []).map((c) => {
                    const over = c.feePctCharged != null && c.feePctExpected != null && c.feePctCharged - c.feePctExpected >= 0.1
                    return (
                      <tr key={c.channel} className="border-t border-border">
                        <th scope="row" className="py-2 text-left font-medium">{c.name}</th>
                        <td className="tabular py-2 text-right text-muted-foreground">{c.feePctExpected != null ? `${c.feePctExpected}%` : '—'}</td>
                        <td className={cx('tabular py-2 text-right', over && 'font-semibold text-warning')}>{c.feePctCharged != null ? `${c.feePctCharged}%${over ? ' ↑' : ''}` : '—'}</td>
                        <td className="tabular py-2 text-right font-semibold">{money(c.claim)}</td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </ChartCard>
            <ChartCard title="Tax deducted" subtitle="Claim these as credits in your returns, not from the marketplace">
              <table className="w-full text-xs">
                <thead><tr className="text-left text-[11px] text-muted-foreground"><th className="pb-1.5 font-medium">Tax</th><th className="pb-1.5 text-right font-medium">Expected</th><th className="pb-1.5 text-right font-medium">Deducted</th></tr></thead>
                <tbody>
                  {([['tcs', 'TCS', '0.5% of the value before GST'], ['tds', 'TDS', '0.1% of the sale value']] as const).map(([k, label, note]) => (
                    <tr key={k} className="border-t border-border">
                      <th scope="row" className="py-2 text-left font-medium">{label}<span className="block text-[11px] font-normal text-muted-foreground">{note}</span></th>
                      <td className="tabular py-2 text-right text-muted-foreground">{money(t?.tax[k].expected ?? 0)}</td>
                      <td className="tabular py-2 text-right font-semibold">{money(t?.tax[k].deducted ?? 0)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </ChartCard>
          </div>

          <Card className="card-surface mb-4 gap-0 overflow-hidden py-0">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border px-5 py-3.5">
              <h2 className="text-[15px] font-semibold">Orders</h2>
              <Select value={status} onValueChange={(v) => setStatus(v as typeof status)}>
                <SelectTrigger className="w-44" aria-label="Payout status"><SelectValue /></SelectTrigger>
                <SelectContent><SelectItem value="all">All ({r?.rows.length ?? 0})</SelectItem>{(Object.keys(STATUS) as PayoutStatus[]).map((s) => <SelectItem key={s} value={s}>{STATUS[s].label} ({(r?.rows ?? []).filter((x) => x.status === s).length})</SelectItem>)}</SelectContent>
              </Select>
            </div>
            <Table>
              <TableHeader>
                <TableRow className="border-border hover:bg-transparent">
                  {['Order', 'Channel', 'Product', 'Expected', 'Received', 'To claim', 'Status', ''].map((h, i) => <TableHead key={i} className={cx('whitespace-nowrap text-[11px] font-semibold uppercase tracking-wide text-muted-foreground', i >= 3 && i <= 5 && 'text-right')}>{h}</TableHead>)}
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.flatMap((x) => [
                    <TableRow key={x.orderId} className="border-border">
                      <TableCell className="whitespace-nowrap font-mono text-xs">{x.externalOrderId ?? x.orderId}<span className="block font-sans text-[11px] text-muted-foreground">{formatDate(x.saleDay)}</span></TableCell>
                      <TableCell className="whitespace-nowrap text-xs font-medium">{x.channelName}</TableCell>
                      <TableCell className="min-w-40 text-xs">{x.productName}<span className="block text-[11px] text-muted-foreground">{x.quantity} unit{x.quantity === 1 ? '' : 's'}{x.orderStatus === 'returned' ? ' · returned' : x.orderStatus === 'rto' ? ' · sent back undelivered' : ''}</span></TableCell>
                      <TableCell className="tabular whitespace-nowrap text-right text-xs">{money(x.expected.net)}</TableCell>
                      <TableCell className="tabular whitespace-nowrap text-right text-xs">{x.actual ? money(x.actual.net) : '—'}</TableCell>
                      <TableCell className="tabular whitespace-nowrap text-right text-sm font-semibold">{x.claim ? money(x.claim) : '—'}</TableCell>
                      <TableCell><StatusBadge label={STATUS[x.status].label} tone={STATUS[x.status].tone} /></TableCell>
                      <TableCell className="text-right"><button onClick={() => setOpen(open === x.orderId ? null : x.orderId)} aria-expanded={open === x.orderId} aria-label={`Payout details for ${x.externalOrderId ?? x.orderId}`} className="rounded-md p-1.5 text-muted-foreground hover:bg-secondary hover:text-foreground"><ChevronDown className={cx('h-4 w-4 transition-transform', open === x.orderId && 'rotate-180')} aria-hidden /></button></TableCell>
                    </TableRow>,
                  open === x.orderId && <TableRow key={`${x.orderId}-details`} className="border-border bg-secondary/30 hover:bg-secondary/30"><TableCell colSpan={8} className="whitespace-normal px-5 py-4"><Details row={x} /></TableCell></TableRow>,
                ])}
                {!rows.length && <TableRow className="hover:bg-transparent"><TableCell colSpan={8} className="py-12 text-center text-sm text-muted-foreground">{q.loading ? 'Loading…' : 'No orders match these filters.'}</TableCell></TableRow>}
              </TableBody>
            </Table>
          </Card>

          {!!r?.unmatched.length && (
            <Card className="card-surface mb-4 gap-0 overflow-hidden py-0">
              <div className="border-b border-border px-5 py-3.5"><h2 className="flex items-center gap-2 text-[15px] font-semibold"><Receipt className="h-4 w-4 text-muted-foreground" aria-hidden /> Payouts with no matching order</h2><p className="text-xs text-muted-foreground">These order numbers aren’t in EcomMind, so their fees can’t be checked. Record the orders with these numbers to match them.</p></div>
              <ul className="max-h-72 divide-y divide-border overflow-y-auto">
                {r.unmatched.map((u, i) => <li key={`${u.orderRef}-${i}`} className="flex flex-wrap items-center justify-between gap-2 px-5 py-2.5 text-xs"><span className="font-mono">{u.orderRef}</span><span className="text-muted-foreground">{u.channelName}{u.settledOn ? ` · ${formatDate(u.settledOn)}` : ''}</span><span className="tabular font-semibold">{money(u.netPayout)}</span></li>)}
              </ul>
            </Card>
          )}
        </>
      )}
      {r && <p className="mt-4 flex items-start gap-2 text-[11px] leading-relaxed text-muted-foreground"><Info className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden /><span>{r.method} Reports come from the files you upload. A connected Amazon account also sends its settlement reports by itself. Flipkart and Shopify don’t, so keep uploading Flipkart’s file.</span></p>}
    </div>
  )
}

function Details({ row }: { row: PayoutRow }) {
  return (
    <div className="grid gap-4 md:grid-cols-2">
      <table className="w-full text-xs">
        <thead><tr className="text-left text-[11px] text-muted-foreground"><th className="pb-1 font-medium">Line</th><th className="pb-1 text-right font-medium">Expected</th><th className="pb-1 text-right font-medium">In the report</th></tr></thead>
        <tbody>
          {LINES.map(({ key, label }) => {
            const exp = key === 'other' ? 0 : row.expected[key]
            const act = row.actual?.[key]
            const sign = (v: number) => (key === 'sale' || key === 'net' || v === 0 ? money(v) : money(-v))
            return (
              <tr key={key} className={cx('border-t border-border', key === 'net' && 'font-semibold')}>
                <th scope="row" className={cx('py-1.5 text-left', key !== 'net' && 'font-normal')}>{label}</th>
                <td className="tabular py-1.5 text-right">{sign(exp)}</td>
                <td className="tabular py-1.5 text-right">{act == null ? <span className="font-normal text-muted-foreground">{row.actual ? 'Not stated' : '—'}</span> : sign(act)}</td>
              </tr>
            )
          })}
        </tbody>
      </table>
      <div className="space-y-2 text-xs">
        {row.flags.map((f) => <p key={f.kind} className="flex items-start gap-2"><AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-warning" aria-hidden /><span><span className="font-semibold">{f.label}.</span> <span className="text-muted-foreground">{f.why}</span></span></p>)}
        {!row.flags.length && <p className="text-muted-foreground">{row.status === 'not_due' ? `The payout is due by ${row.dueOn ? formatDate(row.dueOn) : '—'}.` : 'The payout matches what was expected.'}</p>}
        <p className="text-muted-foreground">{row.settledOn ? `Paid ${formatDate(row.settledOn)}` : ''}{row.settlementRef ? `${row.settledOn ? ' · ' : ''}Settlement ${row.settlementRef}` : ''}</p>
        <p className="font-mono text-[11px] text-muted-foreground">{row.orderId}</p>
      </div>
    </div>
  )
}
