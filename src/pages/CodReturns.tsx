import { useState } from 'react'
import { AlertTriangle, Banknote, Check, CheckCircle2, Loader2, MapPin, PackageX, PhoneCall, RotateCcw, Trash2, Truck } from 'lucide-react'
import { toast } from 'sonner'
import { api, ApiError, type ApiCod, type ApiCodOrder, type ApiDeliveryIssue, type ApiWhatsApp } from '@/lib/api'
import { cx, formatDate, formatDateTime, formatPaise } from '@/lib/format'
import { useApiQuery, useDataStore } from '@/store/DataStore'
import { EmptyState, MetricCard, PageHeader, PanelError, StatusBadge } from '@/components/common'
import { RiskBadge, RiskReasons } from '@/components/cod/Risk'
import { AskStatus, WhatsAppResults, WhatsAppSettings } from '@/components/cod/WhatsApp'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'

const money = (p: number) => formatPaise(p, { decimals: p % 100 ? 2 : 0 })
const ACTION = { prepaid_only: 'Prepaid only', confirm: 'Confirm first' } as const
/** A calendar day in the seller's timezone, n days from now. */
const day = (n: number) => new Date(Date.now() + n * 86_400_000).toLocaleDateString('en-CA', { timeZone: 'Asia/Kolkata' })

export default function CodReturns() {
  const store = useDataStore()
  const q = useApiQuery<ApiCod>('/api/cod', ['orders', 'analytics'])
  const d = q.data
  const w = useApiQuery<ApiWhatsApp>('/api/cod/whatsapp', ['orders', 'mandate']).data
  const asking = !!w && (w.available || w.enabled)
  const [busy, setBusy] = useState<string | null>(null)
  const [failing, setFailing] = useState<ApiCodOrder | null>(null)
  const [failure, setFailure] = useState({ reason: 'customer_unavailable', note: '' })
  const [retry, setRetry] = useState<ApiDeliveryIssue | null>(null)
  const [retryOn, setRetryOn] = useState(day(1))
  const [rule, setRule] = useState({ prefix: '', action: 'confirm' as keyof typeof ACTION, note: '' })
  const [score, setScore] = useState<string | null>(null)

  const run = async (key: string, done: string, fn: () => Promise<unknown>, then?: () => void) => {
    setBusy(key)
    try {
      await fn()
      store.invalidate('orders', 'products', 'analytics', 'activity')
      toast.success(done)
      then?.()
    } catch (e) {
      toast.error('That didn’t go through', { description: e instanceof ApiError ? e.message : 'Try again.' })
    } finally {
      setBusy(null)
    }
  }
  const saveRule = (prefix: string, action: keyof typeof ACTION, note = '') =>
    run(`rule-${prefix}`, `Rule saved for ${prefix}`, () => api('/api/cod/rules', { method: 'PUT', body: { prefix, action, note: note || null } }), () => setRule({ prefix: '', action: 'confirm', note: '' }))

  const s = d?.summary
  const waiting = d?.orders.filter((o) => o.confirmation === 'needed' && o.status === 'confirmed') ?? []
  const open = d?.orders.filter((o) => !waiting.includes(o)) ?? []
  const scoreValue = score ?? String(s?.confirmScore ?? '')

  const orderLine = (o: ApiCodOrder) => (
    <div className="min-w-0">
      <p className="text-sm font-medium">{o.quantity} × {o.productName} <span className="tabular font-normal text-muted-foreground">· {money(o.grossAmount)}</span></p>
      <p className="text-xs text-muted-foreground"><span className="font-mono">{o.externalOrderId ?? o.id}</span> · {o.channelName} · {o.paymentMethod === 'cod' ? 'Cash on delivery' : o.paymentMethod === 'prepaid' ? 'Prepaid' : 'Payment not stated'} · {[o.customerCity, o.customerPincode].filter(Boolean).join(' ') || 'No pincode'}</p>
    </div>
  )

  return (
    <div>
      <PageHeader title="COD & Returns" subtitle="Check risky cash orders before you ship, decide what happens after a failed delivery, and set rules by pincode." />
      {q.error && <div className="mb-4"><PanelError message={q.error.message} onRetry={q.reload} /></div>}

      <div className="mb-5 grid grid-cols-2 gap-3 xl:grid-cols-4">
        <MetricCard loading={q.loading} label="Waiting for confirmation" value={s?.waitingConfirmation ?? 0} icon={<PhoneCall className="h-4 w-4" aria-hidden />} hint="held until the customer says yes" />
        <MetricCard loading={q.loading} label="Failed deliveries" value={s?.openIssues ?? 0} icon={<AlertTriangle className="h-4 w-4" aria-hidden />} hint="need a decision" />
        <MetricCard loading={q.loading} label="Cash on delivery" value={s?.codSharePct != null ? `${s.codSharePct}%` : '—'} icon={<Banknote className="h-4 w-4" aria-hidden />} hint={s?.paymentKnown ? `${s.codOrders} of ${s.paymentKnown} orders with a recorded payment type · 90 days` : 'no payment types recorded yet'} />
        <MetricCard loading={q.loading} label="COD sent back (RTO)" value={s?.codRtoPct != null ? `${s.codRtoPct}%` : '—'} icon={<PackageX className="h-4 w-4" aria-hidden />} hint={s?.codFinished ? `of ${s.codFinished} finished COD orders` : 'no finished COD orders yet'} />
      </div>

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-[minmax(0,1fr)_22rem]">
        <div className="space-y-4">
          <Card className="card-surface">
            <CardContent className="p-5">
              <h2 className="text-[15px] font-semibold">Confirm before shipping</h2>
              <p className="mb-3 mt-0.5 text-xs text-muted-foreground">{w?.enabled ? 'EcomMind asks customers who agreed to WhatsApp messages. For the others, call them yourself and record the answer.' : 'Call or message the customer yourself, then record the answer. EcomMind doesn’t contact them.'}</p>
              {q.loading && <Skeleton className="h-24" />}
              {d && waiting.length === 0 && <p className="rounded-lg border border-dashed border-border px-3 py-6 text-center text-sm text-muted-foreground">No orders are waiting.</p>}
              <ul className="space-y-2.5">
                {waiting.map((o) => (
                  <li key={o.id} className="rounded-xl border border-border bg-secondary/30 p-3.5">
                    <div className="flex flex-wrap items-start justify-between gap-2">{orderLine(o)}<RiskBadge level={o.riskLevel} score={o.riskScore} /></div>
                    <RiskReasons reasons={o.riskReasons} className="mt-2" />
                    <AskStatus ask={o.ask} className="mt-2" />
                    <div className="mt-3 flex flex-wrap gap-2">
                      <Button size="sm" className="btn-glow border-0 text-white" disabled={!!busy} onClick={() => run(o.id, 'Order confirmed', () => api(`/api/cod/orders/${o.id}/confirm`, { method: 'POST' }))}>
                        {busy === o.id ? <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden /> : <Check className="h-3.5 w-3.5" aria-hidden />} Customer confirmed
                      </Button>
                      <Button size="sm" variant="outline" disabled={!!busy} onClick={() => run(o.id, 'Order cancelled, stock returned', () => api(`/api/orders/${o.id}/cancel`, { method: 'POST' }))}>Cancel order</Button>
                    </div>
                  </li>
                ))}
              </ul>
            </CardContent>
          </Card>

          <Card className="card-surface">
            <CardContent className="p-5">
              <h2 className="text-[15px] font-semibold">Failed deliveries</h2>
              <p className="mb-3 mt-0.5 text-xs text-muted-foreground">Orders the courier couldn’t hand over. Try again on a chosen day, or bring the parcel back.</p>
              {q.loading && <Skeleton className="h-24" />}
              {d && d.issues.length === 0 && <p className="rounded-lg border border-dashed border-border px-3 py-6 text-center text-sm text-muted-foreground">No failed deliveries to decide on.</p>}
              <ul className="space-y-2.5">
                {d?.issues.map((i) => (
                  <li key={i.id} className={cx('rounded-xl border p-3.5', i.status === 'open' ? 'border-warning/40 bg-warning/8' : 'border-border bg-secondary/30')}>
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      {orderLine(i.order)}
                      <StatusBadge label={i.status === 'open' ? `Attempt ${i.attempt} of ${i.maxAttempts} failed` : `Next attempt ${formatDate(i.nextAttemptOn!)}`} tone={i.status === 'open' ? 'warning' : i.due ? 'info' : 'neutral'} />
                    </div>
                    <p className="mt-2 text-sm">{i.reasonLabel}{i.note ? `: ${i.note}` : ''}</p>
                    {i.status === 'open' && <p className="mt-0.5 text-xs text-muted-foreground">Suggested: {i.advice.text}</p>}
                    <div className="mt-3 flex flex-wrap gap-2">
                      {i.status === 'open' && <Button size="sm" variant={i.advice.action === 'reattempt' ? 'default' : 'outline'} disabled={!!busy} onClick={() => { setRetryOn(day(1)); setRetry(i) }}><RotateCcw className="h-3.5 w-3.5" aria-hidden /> Try again</Button>}
                      {i.status === 'reattempt' && <Button size="sm" variant="outline" disabled={!!busy} onClick={() => { setFailure({ reason: 'customer_unavailable', note: '' }); setFailing(i.order) }}><AlertTriangle className="h-3.5 w-3.5" aria-hidden /> Failed again</Button>}
                      <Button size="sm" variant="outline" disabled={!!busy} onClick={() => run(`i${i.id}`, 'Marked as delivered', () => api(`/api/cod/issues/${i.id}/delivered`, { body: {} }))}><CheckCircle2 className="h-3.5 w-3.5" aria-hidden /> Delivered</Button>
                      <Button size="sm" variant={i.status === 'open' && i.advice.action === 'rto' ? 'default' : 'outline'} disabled={!!busy} onClick={() => run(`i${i.id}`, 'Coming back to you, stock returned', () => api(`/api/cod/issues/${i.id}/rto`, { body: {} }))}><PackageX className="h-3.5 w-3.5" aria-hidden /> Bring it back</Button>
                    </div>
                  </li>
                ))}
              </ul>
            </CardContent>
          </Card>

          {asking && <WhatsAppResults data={w} />}

          <Card className="card-surface">
            <CardContent className="p-5">
              <h2 className="text-[15px] font-semibold">Other open orders to watch</h2>
              <p className="mb-3 mt-0.5 text-xs text-muted-foreground">Cash orders and anything with a medium or high risk score that hasn’t been delivered yet.</p>
              {q.loading && <Skeleton className="h-24" />}
              {d && open.length === 0 && (s?.orders ? <p className="rounded-lg border border-dashed border-border px-3 py-6 text-center text-sm text-muted-foreground">Nothing else to watch.</p>
                : <EmptyState title="No orders yet" body="Record orders in Selling, or import your marketplace order report." />)}
              <ul className="divide-y divide-border">
                {open.map((o) => (
                  <li key={o.id} className="flex flex-wrap items-center justify-between gap-2 py-3">
                    <div className="min-w-0">{orderLine(o)}<p className="text-[11px] text-muted-foreground">{o.status === 'dispatched' ? 'In transit' : 'Not shipped yet'} · {formatDateTime(o.createdAt)}</p>{o.ask?.state === 'confirmed' && <AskStatus ask={o.ask} className="mt-1" />}</div>
                    <div className="flex flex-wrap items-center gap-2">
                      <RiskBadge level={o.riskLevel} score={o.riskScore} />
                      {o.status === 'dispatched' && !d?.issues.some((i) => i.order.id === o.id) && (
                        <Button size="sm" variant="ghost" disabled={!!busy} onClick={() => { setFailure({ reason: 'customer_unavailable', note: '' }); setFailing(o) }}><Truck className="h-3.5 w-3.5" aria-hidden /> Delivery failed</Button>
                      )}
                    </div>
                  </li>
                ))}
              </ul>
            </CardContent>
          </Card>
        </div>

        <div className="space-y-4">
          {asking && <WhatsAppSettings data={w} />}
          <Card className="card-surface">
            <CardContent className="space-y-4 p-5">
              <div className="flex items-center gap-2 text-[15px] font-semibold"><MapPin className="h-4 w-4 text-brand-soft" aria-hidden /> Pincode rules</div>
              {d && d.rules.length === 0 && <p className="text-xs text-muted-foreground">No rules yet. Orders are judged by their risk score only.</p>}
              <ul className="space-y-2">
                {d?.rules.map((r) => (
                  <li key={r.id} className="flex items-center justify-between gap-2 rounded-lg border border-border px-3 py-2 text-sm">
                    <div className="min-w-0"><p className="tabular font-medium">{r.prefix.length < 6 ? `${r.prefix}… (all starting with)` : r.prefix}</p><p className="text-xs text-muted-foreground">{ACTION[r.action]}{r.note ? ` · ${r.note}` : ''}</p></div>
                    <Button size="icon" variant="ghost" aria-label={`Remove rule for ${r.prefix}`} disabled={!!busy} onClick={() => run(`rule-${r.id}`, `Rule for ${r.prefix} removed`, () => api(`/api/cod/rules/${r.id}`, { method: 'DELETE' }))}><Trash2 className="h-4 w-4" aria-hidden /></Button>
                  </li>
                ))}
              </ul>
              <form className="space-y-3 border-t border-border pt-4" onSubmit={(e) => { e.preventDefault(); void saveRule(rule.prefix, rule.action, rule.note.trim()) }}>
                <div className="grid grid-cols-2 gap-2">
                  <div className="space-y-1.5"><Label htmlFor="pr-pin">Pincode or start</Label><Input id="pr-pin" inputMode="numeric" maxLength={6} value={rule.prefix} placeholder="110001 or 11" onChange={(e) => setRule({ ...rule, prefix: e.target.value.replace(/\D/g, '') })} /></div>
                  <div className="space-y-1.5"><Label htmlFor="pr-act">Rule</Label>
                    <Select value={rule.action} onValueChange={(v) => setRule({ ...rule, action: v as keyof typeof ACTION })}>
                      <SelectTrigger id="pr-act" className="w-full"><SelectValue /></SelectTrigger>
                      <SelectContent>{Object.entries(ACTION).map(([k, l]) => <SelectItem key={k} value={k}>{l}</SelectItem>)}</SelectContent>
                    </Select>
                  </div>
                </div>
                <div className="space-y-1.5"><Label htmlFor="pr-note">Note (optional)</Label><Input id="pr-note" value={rule.note} maxLength={200} onChange={(e) => setRule({ ...rule, note: e.target.value })} /></div>
                <Button type="submit" size="sm" variant="outline" disabled={!!busy || !/^[1-9]\d{1,5}$/.test(rule.prefix)}>Save rule</Button>
              </form>
              {!!d?.suggestions.length && (
                <div className="border-t border-border pt-4">
                  <p className="mb-2 text-xs font-medium text-muted-foreground">Suggested from your return history</p>
                  <ul className="space-y-2">
                    {d.suggestions.slice(0, 6).map((x) => (
                      <li key={x.prefix} className="flex items-center justify-between gap-2 text-sm">
                        <div className="min-w-0"><p className="font-medium">{x.city} {x.prefix}</p><p className="text-xs text-muted-foreground">{x.returns} of {x.orders} returned ({x.returnRatePct}%)</p></div>
                        <Button size="sm" variant="outline" disabled={!!busy} onClick={() => saveRule(x.prefix, x.action, `${x.returnRatePct}% returned`)}>{ACTION[x.action]}</Button>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </CardContent>
          </Card>

          <Card className="card-surface">
            <CardContent className="space-y-3 p-5">
              <h2 className="text-[15px] font-semibold">When to ask for confirmation</h2>
              <form className="flex items-end gap-2" onSubmit={(e) => { e.preventDefault(); void run('score', 'Confirmation score saved', () => api('/api/cod/settings', { method: 'PUT', body: { confirmScore: Number(scoreValue) } }), () => setScore(null)) }}>
                <div className="flex-1 space-y-1.5"><Label htmlFor="cs-score">COD orders scoring at least</Label><Input id="cs-score" type="number" min={0} max={100} step={1} value={scoreValue} onChange={(e) => setScore(e.target.value)} /></div>
                <Button type="submit" variant="outline" disabled={!!busy || score === null || scoreValue === '' || !(Number(scoreValue) >= 0 && Number(scoreValue) <= 100) || Number(scoreValue) === s?.confirmScore}>Save</Button>
              </form>
              <p className="text-xs text-muted-foreground">{s?.method}</p>
            </CardContent>
          </Card>
        </div>
      </div>

      <Dialog open={!!failing} onOpenChange={(o) => !o && setFailing(null)}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader><DialogTitle>Delivery failed</DialogTitle><DialogDescription>{failing ? `${failing.quantity} × ${failing.productName}` : ''}</DialogDescription></DialogHeader>
          <div className="space-y-3">
            <div className="space-y-1.5"><Label htmlFor="df-why">What the courier reported</Label>
              <Select value={failure.reason} onValueChange={(v) => setFailure({ ...failure, reason: v })}>
                <SelectTrigger id="df-why" className="w-full"><SelectValue /></SelectTrigger>
                <SelectContent>{Object.entries(d?.reasons ?? {}).map(([k, l]) => <SelectItem key={k} value={k}>{l}</SelectItem>)}</SelectContent>
              </Select>
            </div>
            <div className="space-y-1.5"><Label htmlFor="df-note">Note (optional)</Label><Input id="df-note" value={failure.note} maxLength={300} onChange={(e) => setFailure({ ...failure, note: e.target.value })} /></div>
          </div>
          <DialogFooter>
            <Button variant="ghost" onClick={() => setFailing(null)}>Cancel</Button>
            <Button className="btn-glow border-0 text-white" disabled={!!busy} onClick={() => run('fail', 'Failed delivery recorded', () => api(`/api/cod/orders/${failing!.id}/failed-delivery`, { body: { reason: failure.reason, note: failure.note.trim() || null } }), () => setFailing(null))}>Record it</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={!!retry} onOpenChange={(o) => !o && setRetry(null)}>
        <DialogContent className="sm:max-w-sm">
          <DialogHeader><DialogTitle>Try the delivery again</DialogTitle><DialogDescription>Agree on a day with the customer, then tell your courier. EcomMind keeps the record; it doesn’t book the courier.</DialogDescription></DialogHeader>
          <div className="space-y-1.5"><Label htmlFor="rt-on">Next attempt on</Label><Input id="rt-on" type="date" min={day(0)} max={day(14)} value={retryOn} onChange={(e) => setRetryOn(e.target.value)} /></div>
          <DialogFooter>
            <Button variant="ghost" onClick={() => setRetry(null)}>Cancel</Button>
            <Button className="btn-glow border-0 text-white" disabled={!!busy || !retryOn} onClick={() => run('retry', 'Next attempt saved', () => api(`/api/cod/issues/${retry!.id}/reattempt`, { body: { on: retryOn } }), () => setRetry(null))}>Save</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
