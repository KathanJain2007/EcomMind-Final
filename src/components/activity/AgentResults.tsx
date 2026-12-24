/** What the agents' actions earned or saved, next to what the agents cost. */
import { useState } from 'react'
import { ChevronDown, Handshake, Info, Package, PiggyBank, Scale, Tag, Wallet } from 'lucide-react'
import { useApiQuery } from '@/store/DataStore'
import type { AgentOutcomeRow, AgentRoi } from '@/lib/finance'
import { cx, formatDate, formatNum, formatPaise } from '@/lib/format'
import { ChartCard, MetricCard, PanelError, StatusBadge } from '@/components/common'
import { CountUp } from '@/components/CountUp'
import { RangeTabs } from '@/components/charts'
import { Card } from '@/components/ui/card'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'

const ICONS = { negotiation: Handshake, restock: Package, reprice: Tag }
const STATUS: Record<AgentOutcomeRow['status'], { label: string; tone: 'success' | 'info' | 'neutral' }> = {
  final: { label: 'Final', tone: 'success' }, measuring: { label: 'Still measuring', tone: 'info' }, void: { label: 'Didn’t go ahead', tone: 'neutral' },
}
const money = (p: number) => formatPaise(p, { decimals: Math.abs(p) < 1000_00 && p % 100 ? 2 : 0 })
const signed = (p: number) => (p > 0 ? `+${money(p)}` : money(p))

export function AgentResults() {
  const [range, setRange] = useState<7 | 30 | 90>(30)
  const [open, setOpen] = useState<number | null>(null)
  const q = useApiQuery<AgentRoi>(`/api/agent-roi?days=${range}`, ['activity', 'products', 'orders', 'escrow', 'negotiations', 'wallet'])
  const r = q.data
  const t = r?.totals

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm text-muted-foreground">What agent actions earned or saved, against what the agents charged.</p>
        <RangeTabs value={range} onChange={setRange} />
      </div>
      {q.error && <PanelError message={q.error.message} onRetry={q.reload} />}

      <div className="grid grid-cols-2 gap-3 xl:grid-cols-4">
        <MetricCard loading={q.loading} label="Value from Agents" value={<CountUp value={(t?.value ?? 0) / 100} format="inr" />} hint={t ? `${formatNum(t.actions)} actions` : undefined} icon={<PiggyBank className="h-4 w-4" aria-hidden />} />
        <MetricCard loading={q.loading} label="Recorded Savings" value={<CountUp value={(t?.recorded ?? 0) / 100} format="inr" />} hint="from delivered deals" icon={<Handshake className="h-4 w-4" aria-hidden />} />
        <MetricCard loading={q.loading} label="Estimated Gains" value={<CountUp value={(t?.estimated ?? 0) / 100} format="inr" />} hint="stockouts and repricing" icon={<Scale className="h-4 w-4" aria-hidden />} />
        <MetricCard loading={q.loading} label="Agent Spend" value={money(t?.spend ?? 0)} hint={t ? (t.multiple != null ? `value is ${t.multiple}× the spend` : 'no agent charges') : undefined} icon={<Wallet className="h-4 w-4" aria-hidden />} />
      </div>

      <div className="grid gap-4 xl:grid-cols-2">
        <ChartCard title="By type of action" subtitle={`Last ${range} days, today included`}>
          <ul className="divide-y divide-border">
            {(r?.byKind ?? []).map((k) => {
              const Icon = ICONS[k.kind]
              return (
                <li key={k.kind} className="flex items-center gap-3 py-2.5">
                  <Icon className="h-4 w-4 shrink-0 text-brand-soft" aria-hidden />
                  <div className="min-w-0 flex-1">
                    <p className="text-sm font-medium">{k.label}</p>
                    <p className="text-[11px] text-muted-foreground">{k.actions} action{k.actions === 1 ? '' : 's'}{k.measuring ? ` · ${k.measuring} still measuring` : ''}{k.projected ? ` · about ${money(k.projected)} expected` : ''}</p>
                  </div>
                  <StatusBadge label={k.basis === 'recorded' ? 'Recorded' : 'Estimate'} tone={k.basis === 'recorded' ? 'success' : 'neutral'} />
                  <span className={cx('tabular w-24 text-right text-sm font-semibold', k.value < 0 && 'text-danger')}>{signed(k.value)}</span>
                </li>
              )
            })}
          </ul>
        </ChartCard>
        <ChartCard title="Agent spend" subtitle="Charged to your simulated wallet in the same days">
          <ul className="divide-y divide-border">
            {(r?.spendByAgent ?? []).map((a) => (
              <li key={a.agent} className="flex items-center justify-between gap-3 py-2.5 text-sm">
                <span className="min-w-0 truncate font-medium">{a.agent}</span>
                <span className="flex items-baseline gap-3 whitespace-nowrap"><span className="text-[11px] text-muted-foreground">{formatNum(a.calls)} call{a.calls === 1 ? '' : 's'}</span><span className="tabular font-semibold">{money(a.spend)}</span></span>
              </li>
            ))}
            {r && !r.spendByAgent.length && <li className="py-6 text-center text-xs text-muted-foreground">No agent charges in this period.</li>}
          </ul>
        </ChartCard>
      </div>

      <Card className="card-surface gap-0 overflow-hidden py-0">
        <div className="border-b border-border px-5 py-3.5"><h2 className="text-[15px] font-semibold">Every action and its result</h2><p className="text-xs text-muted-foreground">Open a row to see how the result was worked out.</p></div>
        <Table>
          <TableHeader>
            <TableRow className="border-border hover:bg-transparent">
              {['Date', 'Action', 'Product', 'By', 'Basis', 'Status', 'Result', ''].map((h, i) => <TableHead key={i} className={cx('whitespace-nowrap text-[11px] font-semibold uppercase tracking-wide text-muted-foreground', h === 'Result' && 'text-right')}>{h}</TableHead>)}
            </TableRow>
          </TableHeader>
          <TableBody>
            {(r?.outcomes ?? []).flatMap((o) => [
                <TableRow key={o.id} className="border-border">
                  <TableCell className="whitespace-nowrap text-xs text-muted-foreground">{formatDate(o.executedAt)}</TableCell>
                  <TableCell className="whitespace-nowrap text-sm font-medium">{o.label}</TableCell>
                  <TableCell className="min-w-40 text-xs">{o.productName}{o.channelName ? ` · ${o.channelName}` : ''}</TableCell>
                  <TableCell className="whitespace-nowrap text-xs text-muted-foreground">{o.credited ? o.actor : 'You (not counted)'}</TableCell>
                  <TableCell><StatusBadge label={o.basis === 'recorded' ? 'Recorded' : 'Estimate'} tone={o.basis === 'recorded' ? 'success' : 'neutral'} /></TableCell>
                  <TableCell><StatusBadge label={STATUS[o.status].label} tone={STATUS[o.status].tone} /></TableCell>
                  <TableCell className={cx('tabular whitespace-nowrap text-right text-sm font-semibold', o.value < 0 && 'text-danger')}>{signed(o.value)}{o.status === 'measuring' && o.projected ? <span className="block text-[11px] font-normal text-muted-foreground">about {money(o.projected)} expected</span> : null}</TableCell>
                  <TableCell className="text-right">
                    <button onClick={() => setOpen(open === o.id ? null : o.id)} aria-expanded={open === o.id} aria-label={`How this result was worked out: ${o.label}, ${o.productName}`} className="rounded-md p-1.5 text-muted-foreground hover:bg-secondary hover:text-foreground"><ChevronDown className={cx('h-4 w-4 transition-transform', open === o.id && 'rotate-180')} aria-hidden /></button>
                  </TableCell>
                </TableRow>,
                  open === o.id && <TableRow key={`${o.id}-details`} className="border-border bg-secondary/30 hover:bg-secondary/30"><TableCell colSpan={8} className="whitespace-normal px-5 py-3 text-xs leading-relaxed text-muted-foreground">{o.why}</TableCell></TableRow>,
                ])}
            {!r?.outcomes.length && <TableRow className="hover:bg-transparent"><TableCell colSpan={8} className="py-12 text-center text-sm text-muted-foreground">{q.loading ? 'Loading…' : 'No restocks, reprices or negotiated deals in this period.'}</TableCell></TableRow>}
          </TableBody>
        </Table>
      </Card>
      {r && <p className="flex items-start gap-2 text-[11px] leading-relaxed text-muted-foreground"><Info className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden />{r.method}</p>}
    </div>
  )
}
