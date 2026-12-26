import { useState, type ReactNode } from 'react'
import { useNavigate } from 'react-router'
import { Bar, BarChart, CartesianGrid, Cell, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { Download, IndianRupee, Info, Loader2, Pencil, Percent, PiggyBank, Wallet } from 'lucide-react'
import { toast } from 'sonner'
import { useApp } from '@/store/AppContext'
import { buildUrl, useApiQuery, useDataStore } from '@/store/DataStore'
import { api, ApiError, type ApiProduct } from '@/lib/api'
import { COST_LINES, commissionText, limitText, monthLabel, type ChannelFeeRow, type PnlLines, type PnlReport } from '@/lib/finance'
import { CHART_ANIMATE, GRID_STROKE, tooltipStyle } from '@/lib/chartTheme'
import { cx, downloadCSV, formatNum, formatPaise, signedDelta } from '@/lib/format'
import { ChartCard, ChartEmpty, ChartSkeleton, EmptyState, MetricCard, PageHeader, PanelError, StatusBadge } from '@/components/common'
import { CountUp } from '@/components/CountUp'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'

const PERIODS = [{ id: '7', label: 'Last 7 days' }, { id: '30', label: 'Last 30 days' }, { id: '90', label: 'Last 90 days' }, { id: '365', label: 'Last 365 days' }]
const TAGS = ['analytics', 'products', 'orders'] as const
type Split = 'channel' | 'product' | 'month'
type SplitRow = PnlLines & { id: string; label: string; sub?: string }

/** A cost: shown with a minus sign, in the normal text colour. */
const cost = (paise: number) => (paise > 0 ? `−${formatPaise(paise)}` : paise < 0 ? formatPaise(-paise) : '₹0')
const pct = (v: number | null) => (v == null ? '—' : `${v}%`)
const profitTone = (v: number) => (v < 0 ? 'text-danger' : 'text-foreground')

export default function ProfitLoss() {
  const { demoLoaded, loadDemoBusiness } = useApp()
  const navigate = useNavigate()
  const [period, setPeriod] = useState('30')
  const [channel, setChannel] = useState('all')
  const [sku, setSku] = useState('all')
  const [split, setSplit] = useState<Split>('channel')
  const [editing, setEditing] = useState<ChannelFeeRow | null>(null)

  const filters = { channel: channel === 'all' ? undefined : channel, sku: sku === 'all' ? undefined : sku }
  const isMonth = period.includes('-')
  const q = useApiQuery<PnlReport>(buildUrl('/api/profit', { ...(isMonth ? { month: period } : { days: period }), ...filters }), [...TAGS])
  // The month-by-month view always covers the last year, whichever period is picked above.
  const yearQ = useApiQuery<PnlReport>(buildUrl('/api/profit', { days: 365, ...filters }), [...TAGS])
  const productsQ = useApiQuery<{ products: ApiProduct[] }>('/api/products', ['products'])

  const r = q.data
  const t = r?.totals
  const months = yearQ.data?.byMonth ?? []

  if (!demoLoaded && r && !r.months.length) {
    return (
      <>
        <PageHeader title="Profit & Loss" subtitle="What you keep after GST, marketplace fees, shipping, returns and product cost." />
        <EmptyState title="No sales to work from yet" body="Import your sales history or record an order, and your profit after every fee appears here."
          action={<div className="flex flex-wrap justify-center gap-2"><Button className="btn-glow border-0 text-white" onClick={() => navigate('/import')}>Import my data</Button><Button variant="outline" onClick={() => loadDemoBusiness()}>Load Demo Business</Button></div>} />
      </>
    )
  }

  const rows: SplitRow[] = split === 'channel' ? (r?.byChannel ?? []).map((c) => ({ ...c, id: c.channel, label: c.name }))
    : split === 'product' ? (r?.byProduct ?? []).map((p) => ({ ...p, id: p.sku, label: p.name, sub: p.sku }))
      : [...months].reverse().map((m) => ({ ...m, id: m.month, label: monthLabel(m.month), sub: m.partial ? 'Part of the month' : undefined }))
  const splitTotals = split === 'month' ? yearQ.data?.totals : t
  const periodLabel = isMonth ? monthLabel(period, 'long') : PERIODS.find((p) => p.id === period)?.label ?? ''

  const exportCsv = () => {
    const rupees = (p: number) => (p / 100).toFixed(2)
    const line = (label: string, v: PnlLines) => [label, v.orders, v.units, rupees(v.revenue), ...COST_LINES.map((c) => rupees(v[c.key])), rupees(v.grossProfit), rupees(v.netProfit), v.netMarginPct ?? '']
    downloadCSV(`profit-by-${split}-${split === 'month' ? 'last-365-days' : isMonth ? period : `${period}d`}.csv`,
      [split === 'channel' ? 'Channel' : split === 'product' ? 'Product' : 'Month', 'Orders', 'Units', 'Revenue', ...COST_LINES.map((c) => c.label), 'Gross profit', 'Net profit', 'Net margin %'],
      [...rows.map((x) => line(x.sub && split === 'product' ? `${x.label} (${x.sub})` : x.label, x)), ...(splitTotals ? [line('Total', splitTotals)] : [])])
  }

  return (
    <div>
      <PageHeader title="Profit & Loss" subtitle="What you keep after GST, marketplace fees, shipping, returns and product cost."
        actions={
          <>
            <Select value={period} onValueChange={setPeriod}>
              <SelectTrigger className="w-40" aria-label="Period"><SelectValue /></SelectTrigger>
              <SelectContent>
                {PERIODS.map((p) => <SelectItem key={p.id} value={p.id}>{p.label}</SelectItem>)}
                {(r?.months ?? []).map((m) => <SelectItem key={m} value={m}>{monthLabel(m, 'long')}</SelectItem>)}
              </SelectContent>
            </Select>
            <Select value={channel} onValueChange={setChannel}>
              <SelectTrigger className="w-44" aria-label="Channel"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="all">All channels</SelectItem>
                {(r?.fees ?? []).map((f) => <SelectItem key={f.channel} value={f.channel}>{f.name}</SelectItem>)}
                <SelectItem value="unassigned">Unassigned</SelectItem>
              </SelectContent>
            </Select>
            <Select value={sku} onValueChange={setSku}>
              <SelectTrigger className="w-48" aria-label="Product"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="all">All products</SelectItem>
                {(productsQ.data?.products ?? []).map((p) => <SelectItem key={p.sku} value={p.sku}>{p.name}</SelectItem>)}
              </SelectContent>
            </Select>
          </>
        } />

      {q.error && <div className="mb-4"><PanelError message={q.error.message} onRetry={q.reload} /></div>}

      <div className="mb-3 grid grid-cols-2 gap-3 xl:grid-cols-4">
        <MetricCard loading={q.loading} label="Net Profit" value={<CountUp value={(t?.netProfit ?? 0) / 100} format="inr" />} {...delta(r?.deltas.netProfit)} hint="after every fee" icon={<PiggyBank className="h-4 w-4" aria-hidden />} />
        <MetricCard loading={q.loading} label="Net Margin" value={<CountUp value={t?.netMarginPct ?? 0} format="percent" decimals={1} />} hint="of revenue" icon={<Percent className="h-4 w-4" aria-hidden />} />
        <MetricCard loading={q.loading} label="Gross Profit" value={<CountUp value={(t?.grossProfit ?? 0) / 100} format="inr" />} {...delta(r?.deltas.grossProfit)} hint="before fees and GST" icon={<Wallet className="h-4 w-4" aria-hidden />} />
        <MetricCard loading={q.loading} label="Revenue" value={<CountUp value={(t?.revenue ?? 0) / 100} format="inr" />} {...delta(r?.deltas.revenue)} hint={t ? `${formatNum(t.orders)} orders` : undefined} icon={<IndianRupee className="h-4 w-4" aria-hidden />} />
      </div>
      {r && <p className="mb-4 text-[11px] text-muted-foreground">{r.window.label} Changes compare with the {isMonth ? 'month' : 'same number of days'} before.</p>}

      <div className="mb-4 grid gap-4 xl:grid-cols-2">
        <ChartCard title="From revenue to net profit" subtitle={periodLabel}>
          {!t ? <div className="h-72"><ChartSkeleton /></div> : (
            <table className="w-full text-sm">
              <thead className="sr-only"><tr><th>Line</th><th>Amount</th><th>Share of revenue</th></tr></thead>
              <tbody>
                <StatementRow label="Revenue" note={`${formatNum(t.units)} units`} value={formatPaise(t.revenue)} share={t.revenue ? 100 : null} strong />
                {COST_LINES.map((c) => <StatementRow key={c.key} label={c.label} note={c.note} value={cost(t[c.key])} share={t.revenue ? (t[c.key] / t.revenue) * 100 : null} />)}
                <StatementRow label="Net profit" note="Before ads, overheads and income tax" value={formatPaise(t.netProfit)} share={t.revenue ? (t.netProfit / t.revenue) * 100 : null} strong total tone={profitTone(t.netProfit)} />
              </tbody>
            </table>
          )}
        </ChartCard>

        <ChartCard title="Net profit by month" subtitle="Last 365 days, for the channel and product picked above">
          <div className="h-80">
            {yearQ.loading ? <ChartSkeleton /> : yearQ.error ? <PanelError message={yearQ.error.message} onRetry={yearQ.reload} /> : !months.length ? <ChartEmpty text="No sales match these filters." /> : (
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={months.map((m) => ({ ...m, label: monthLabel(m.month) + (m.partial ? '*' : ''), net: m.netProfit / 100 }))} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
                  <CartesianGrid vertical={false} stroke={GRID_STROKE} strokeOpacity={0.6} />
                  <XAxis dataKey="label" tickLine={false} axisLine={false} tick={{ fontSize: 11, fill: 'hsl(var(--muted-foreground))' }} />
                  <YAxis tickLine={false} axisLine={false} width={64} tick={{ fontSize: 11, fill: 'hsl(var(--muted-foreground))' }} tickFormatter={(v: number) => formatPaise(v * 100, { compact: true })} />
                  <Tooltip cursor={{ fill: 'hsl(var(--muted-foreground) / 0.08)' }} contentStyle={tooltipStyle}
                    formatter={(v, _n, item) => [`${formatPaise(Number(v) * 100)} · ${pct((item.payload as PnlLines).netMarginPct)} of revenue`, 'Net profit']} />
                  <ReferenceLine y={0} stroke={GRID_STROKE} />
                  <Bar dataKey="net" radius={[4, 4, 0, 0]} maxBarSize={44} isAnimationActive={CHART_ANIMATE}>
                    {months.map((m) => <Cell key={m.month} fill="var(--chart-purple)" fillOpacity={m.partial ? 0.5 : 1} />)}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            )}
          </div>
          {months.some((m) => m.partial) && <p className="mt-2 text-[11px] text-muted-foreground">* Lighter bars cover only part of the month.</p>}
        </ChartCard>
      </div>

      <Card className="card-surface mb-4 gap-0 overflow-hidden py-0">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border px-5 py-3.5">
          <div>
            <h2 className="text-[15px] font-semibold">Breakdown</h2>
            <p className="text-xs text-muted-foreground">{split === 'month' ? 'Last 365 days' : periodLabel}</p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <div className="flex gap-1 rounded-xl border border-border bg-card p-1" role="group" aria-label="Break down by">
              {(['channel', 'product', 'month'] as const).map((s) => (
                <button key={s} aria-pressed={split === s} onClick={() => setSplit(s)} className={cx('rounded-lg px-3 py-1 text-xs font-semibold capitalize transition-colors', split === s ? 'btn-glow' : 'text-muted-foreground hover:text-foreground')}>{s}</button>
              ))}
            </div>
            <Button variant="outline" size="sm" onClick={exportCsv} disabled={!rows.length}><Download className="h-3.5 w-3.5" aria-hidden /> Export CSV</Button>
          </div>
        </div>
        <Table>
          <TableHeader>
            <TableRow className="border-border hover:bg-transparent">
              {[split === 'channel' ? 'Channel' : split === 'product' ? 'Product' : 'Month', 'Units', 'Revenue', 'GST', 'Commission + fees', 'Ship + pack', 'Returns', 'Product cost', 'Net profit', 'Net margin'].map((h, i) => (
                <TableHead key={h} className={cx('whitespace-nowrap text-[11px] font-semibold uppercase tracking-wide text-muted-foreground', i > 0 && 'text-right')}>{h}</TableHead>
              ))}
            </TableRow>
          </TableHeader>
          <TableBody>
            {rows.map((x) => <SplitTableRow key={x.id} label={x.label} sub={x.sub} v={x} />)}
            {rows.length > 1 && splitTotals && <SplitTableRow label="Total" v={splitTotals} total />}
            {!rows.length && <TableRow className="hover:bg-transparent"><TableCell colSpan={10} className="py-10 text-center text-sm text-muted-foreground">{q.loading ? 'Loading…' : 'No sales match these filters.'}</TableCell></TableRow>}
          </TableBody>
        </Table>
      </Card>

      <Card className="card-surface mb-4 gap-0 overflow-hidden py-0">
        <div className="border-b border-border px-5 py-3.5">
          <h2 className="text-[15px] font-semibold">Channel fee rates</h2>
          <p className="text-xs text-muted-foreground">Estimates until you enter the rates from your own rate card. They change profit, channel prices and new orders; recorded orders keep the fees they were saved with. If one product pays a different commission, set it on that listing under Selling / Marketplaces.</p>
        </div>
        <Table>
          <TableHeader>
            <TableRow className="border-border hover:bg-transparent">
              {['Channel', 'Commission', 'Fee per order', 'Shipping per unit', ''].map((h, i) => <TableHead key={i} className="whitespace-nowrap text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">{h}</TableHead>)}
            </TableRow>
          </TableHeader>
          <TableBody>
            {(r?.fees ?? []).map((f) => (
              <TableRow key={f.channel} className="border-border">
                <TableCell className="text-sm font-medium">
                  <span className="mb-1 block whitespace-nowrap">{f.name}</span>
                  <StatusBadge label={f.custom ? 'Your rate' : 'Estimate'} tone={f.custom ? 'info' : 'neutral'} />
                </TableCell>
                <TableCell className="tabular text-sm">
                  {commissionText(f)}
                  {!f.custom && <span className="mt-1 block w-48 whitespace-normal text-[11px] text-muted-foreground">Estimate. Check your rate card. {reviewedText(f)}</span>}
                </TableCell>
                <TableCell className="tabular text-sm">{formatPaise(f.fixedFee)}</TableCell>
                <TableCell className="tabular text-sm">{formatPaise(f.shippingPerUnit)}</TableCell>
                <TableCell className="text-right"><Button variant="ghost" size="sm" onClick={() => setEditing(f)} aria-label={`Edit ${f.name} fee rates`}><Pencil className="h-3.5 w-3.5" aria-hidden /> Edit</Button></TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </Card>

      {r && <p className="flex items-start gap-2 text-[11px] leading-relaxed text-muted-foreground"><Info className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden />{r.method}</p>}
      {editing && <FeeDialog key={editing.channel} fee={editing} onClose={() => setEditing(null)} />}
    </div>
  )
}

function delta(v: number | null | undefined): { delta?: string; up?: boolean } {
  const d = signedDelta(v)
  return d ? { delta: d.text, up: d.up } : {}
}

function StatementRow({ label, note, value, share, strong, total, tone }: { label: string; note?: ReactNode; value: string; share: number | null; strong?: boolean; total?: boolean; tone?: string }) {
  return (
    <tr className={cx('border-border/60', total ? 'border-t-2 border-border' : 'border-b last:border-0')}>
      <th scope="row" className="py-2 pr-3 text-left font-normal">
        <span className={cx('block', strong ? 'font-semibold' : 'text-foreground')}>{label}</span>
        {note && <span className="block text-[11px] text-muted-foreground">{note}</span>}
      </th>
      <td className={cx('tabular whitespace-nowrap py-2 text-right', strong && 'font-bold', tone)}>{value}</td>
      <td className="w-24 py-2 pl-3 sm:w-36">
        <span className="tabular block text-right text-[11px] text-muted-foreground">{share == null ? '—' : `${share.toFixed(1)}%`}</span>
        <span className="mt-1 block h-1 overflow-hidden rounded-full bg-secondary" aria-hidden><span className={cx('block h-full rounded-full', strong ? 'bg-brand' : 'bg-brand/45')} style={{ width: `${Math.min(100, Math.max(0, share ?? 0))}%` }} /></span>
      </td>
    </tr>
  )
}

function SplitTableRow({ label, sub, v, total }: { label: string; sub?: string; v: PnlLines; total?: boolean }) {
  const cell = 'tabular whitespace-nowrap text-right text-xs'
  return (
    <TableRow className={cx('border-border', total && 'bg-secondary/40 font-semibold')}>
      <TableCell className="min-w-36 text-sm font-medium">{label}{sub && <span className="block text-[11px] font-normal text-muted-foreground">{sub}</span>}</TableCell>
      <TableCell className={cell}>{formatNum(v.units)}</TableCell>
      <TableCell className={cell}>{formatPaise(v.revenue)}</TableCell>
      <TableCell className={cx(cell, 'text-muted-foreground')}>{cost(v.gst)}</TableCell>
      <TableCell className={cx(cell, 'text-muted-foreground')}>{cost(v.commission + v.fixedFees)}</TableCell>
      <TableCell className={cx(cell, 'text-muted-foreground')}>{cost(v.shipping + v.packaging)}</TableCell>
      <TableCell className={cx(cell, 'text-muted-foreground')}>{cost(v.returns)}</TableCell>
      <TableCell className={cx(cell, 'text-muted-foreground')}>{cost(v.cogs)}</TableCell>
      <TableCell className={cx(cell, 'text-sm font-bold', profitTone(v.netProfit))}>{formatPaise(v.netProfit)}</TableCell>
      <TableCell className={cx(cell, profitTone(v.netProfit))}>{pct(v.netMarginPct)}</TableCell>
    </TableRow>
  )
}

const reviewedText = (f: ChannelFeeRow) => (f.reviewedOn
  ? `Commission last reviewed ${new Date(`${f.reviewedOn}T00:00:00`).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' })}.`
  : 'We haven’t confirmed this commission.')

function FeeDialog({ fee, onClose }: { fee: ChannelFeeRow; onClose: () => void }) {
  const store = useDataStore()
  const [form, setForm] = useState({ commission: String(fee.commissionPct), free: fee.zeroCommissionUpTo ? String(fee.zeroCommissionUpTo / 100) : '', fixed: String(fee.fixedFee / 100), shipping: String(fee.shippingPerUnit / 100) })
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const n = (v: string) => (v.trim() === '' ? NaN : Number(v))
  const [commission, fixed, shipping] = [n(form.commission), n(form.fixed), n(form.shipping)]
  const free = form.free.trim() === '' ? 0 : Number(form.free) // blank = commission at every price

  const save = async (reset: boolean) => {
    if (!reset && ![commission, fixed, shipping, free].every((v) => Number.isFinite(v) && v >= 0)) { setError('Enter 0 or more in every field.'); return }
    if (!reset && commission > 60) { setError('Commission can be at most 60%.'); return }
    setBusy(true)
    setError(null)
    try {
      await api(`/api/channel-fees/${fee.channel}`, reset ? { method: 'DELETE' }
        : { method: 'PUT', body: { commissionPct: commission, zeroCommissionUpTo: Math.round(free * 100), fixedFee: Math.round(fixed * 100), shippingPerUnit: Math.round(shipping * 100) } })
      store.invalidate('analytics', 'products', 'orders', 'activity')
      toast.success(reset ? `${fee.name} is back to the estimated rates` : `${fee.name} rates saved`, { description: 'Profit and channel margins now use them.' })
      onClose()
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'The rates weren’t saved. Try again.')
    } finally {
      setBusy(false)
    }
  }
  const field = (key: keyof typeof form, label: string, unit: string, estimate: string) => (
    <div className="space-y-1">
      <Label htmlFor={`fee-${key}`}>{label}</Label>
      <div className="relative">
        <Input id={`fee-${key}`} type="number" min={0} step="0.01" inputMode="decimal" value={form[key]} onChange={(e) => setForm({ ...form, [key]: e.target.value })} className="pr-8" />
        <span className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-xs text-muted-foreground">{unit}</span>
      </div>
      <p className="text-[11px] text-muted-foreground">Estimate: {estimate}</p>
    </div>
  )
  return (
    <Dialog open onOpenChange={(o) => !o && !busy && onClose()}>
      <DialogContent className="border-border bg-popover sm:max-w-md">
        <DialogHeader>
          <DialogTitle className="text-base">{fee.name} fee rates</DialogTitle>
          <DialogDescription className="text-xs">Copy these from your marketplace rate card, before the 18% GST charged on fees.</DialogDescription>
        </DialogHeader>
        <form id="fee-form" className="space-y-3" onSubmit={(e) => { e.preventDefault(); void save(false) }}>
          {field('commission', 'Commission on the sale', '%', `${fee.estimate.commissionPct}%. ${reviewedText(fee)}`)}
          {field('free', 'No commission up to this price (leave blank if it always applies)', '₹', fee.estimate.zeroCommissionUpTo ? `no commission ${limitText(fee.estimate.zeroCommissionUpTo)}` : 'always applies')}
          {field('fixed', 'Fixed fee per order', '₹', formatPaise(fee.estimate.fixedFee))}
          {field('shipping', 'Shipping per unit', '₹', formatPaise(fee.estimate.shippingPerUnit))}
          {error && <p role="alert" className="text-xs text-danger">{error}</p>}
        </form>
        <DialogFooter>
          {fee.custom && <Button variant="ghost" size="sm" disabled={busy} onClick={() => void save(true)} className="sm:mr-auto">Use the estimates</Button>}
          <Button variant="outline" size="sm" disabled={busy} onClick={onClose}>Cancel</Button>
          <Button type="submit" form="fee-form" size="sm" disabled={busy} className="btn-glow border-0 text-white">{busy && <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />} Save rates</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
