/** Set one product's price on each channel: one price everywhere, a price per channel, or the same net margin on each. */
import { useEffect, useState } from 'react'
import { AlertTriangle, CheckCircle2, Clock, Loader2, MinusCircle } from 'lucide-react'
import { toast } from 'sonner'
import { useApiQuery, useDataStore } from '@/store/DataStore'
import { api, ApiError } from '@/lib/api'
import { inRanges, rangesText, summarizePriceResults, type ChannelPriceResult, type ChannelPrices, type PricingMode } from '@/lib/finance'
import { cx, formatPaise } from '@/lib/format'
import { PanelError } from '@/components/common'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'

const MODES: { id: PricingMode; title: string; desc: string }[] = [
  { id: 'single', title: 'One price', desc: 'Every channel follows your catalogue price.' },
  { id: 'custom', title: 'Price per channel', desc: 'You choose the price on each channel.' },
  { id: 'equal_margin', title: 'Equal net margin', desc: 'Each price covers its own fees and earns the same margin.' },
]
const money = (p: number) => formatPaise(p, { decimals: p % 100 ? 2 : 0 })
const RESULT = {
  applied: { icon: CheckCircle2, tone: 'text-success', text: 'Updated' },
  queued: { icon: Clock, tone: 'text-warning', text: 'Waiting for your approval' },
  unchanged: { icon: MinusCircle, tone: 'text-muted-foreground', text: 'No change needed' },
  blocked: { icon: AlertTriangle, tone: 'text-danger', text: 'Not changed' },
} as const

export function ChannelPricingDialog({ sku, name, onClose }: { sku: string; name: string; onClose: () => void }) {
  const store = useDataStore()
  const base = `/api/products/${encodeURIComponent(sku)}/channel-prices`
  const savedQ = useApiQuery<ChannelPrices>(base, ['products', 'mandate'])
  const saved = savedQ.data
  const [picked, setPicked] = useState<PricingMode | null>(null)
  const [targetDraft, setTargetDraft] = useState<string | null>(null)
  const [prices, setPrices] = useState<Record<string, string>>({})
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [results, setResults] = useState<ChannelPriceResult[] | null>(null)

  const mode = picked ?? saved?.mode ?? 'single'
  const target = targetDraft ?? String(saved?.targetNetMarginPct ?? 15)
  const targetNum = target.trim() === '' ? NaN : Number(target)
  const floor = saved?.minNetMarginPct ?? 0
  const targetOk = targetNum >= floor && targetNum <= 60
  const [previewTarget, setPreviewTarget] = useState<number | null>(null)
  useEffect(() => {
    if (mode !== 'equal_margin' || !targetOk) return
    const id = setTimeout(() => setPreviewTarget(targetNum), 300)
    return () => clearTimeout(id)
  }, [mode, targetOk, targetNum])
  const previewQ = useApiQuery<ChannelPrices>(mode === 'equal_margin' && previewTarget != null ? `${base}?target=${previewTarget}` : null, ['products', 'mandate'])
  const preview = previewQ.data?.targetNetMarginPct === targetNum ? previewQ.data : undefined

  const rows = (saved?.channels ?? []).map((c) => {
    const typed = prices[c.channel] ?? String(c.price / 100)
    const t = preview?.channels.find((x) => x.channel === c.channel)
    const next = mode === 'single' ? saved!.cataloguePrice : mode === 'custom' ? (typed.trim() === '' ? NaN : Math.round(Number(typed) * 100)) : t?.targetPrice ?? null
    const change = next ? ((next - c.price) / c.price) * 100 : 0
    const reasons = !next || next === c.price ? [] : [
      Math.abs(change) > (saved?.maxPriceChangePct ?? 100) && `more than ±${saved?.maxPriceChangePct}%`,
      !inRanges(next, c.okPrices) && `below your ${floor}% net margin floor`,
    ].filter(Boolean) as string[]
    return { c, typed, next, change, reasons, margin: mode === 'equal_margin' ? t?.targetEconomics?.netMarginPct : undefined }
  })
  const badPrice = mode === 'custom' && rows.some((r) => !r.next || r.next <= 0)

  const save = async () => {
    if (!saved || badPrice || (mode === 'equal_margin' && !targetOk)) return
    // Only the prices that were changed: the other channels keep following the catalogue price.
    const edited = rows.filter((r) => r.next !== r.c.price)
    setBusy(true)
    setError(null)
    try {
      const res = await api<ChannelPrices & { results: ChannelPriceResult[] }>(base, {
        method: 'PUT',
        body: {
          mode, targetNetMarginPct: mode === 'equal_margin' ? targetNum : undefined,
          prices: mode === 'custom' ? Object.fromEntries(edited.map((r) => [r.c.channel, r.next])) : undefined,
          expectedPrices: mode === 'custom' ? Object.fromEntries(edited.map((r) => [r.c.channel, r.c.price])) : undefined,
        },
      })
      setResults(res.results)
      store.invalidate('products', 'orders', 'analytics', 'approvals', 'activity')
      const issue = res.results.some((r) => r.status === 'queued' || r.status === 'blocked')
      ;(issue ? toast.warning : toast.success)(`Channel prices saved for ${name}`, { description: summarizePriceResults(res.results) })
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'The prices weren’t saved. Try again.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog open onOpenChange={(o) => !o && !busy && onClose()}>
      <DialogContent className="max-h-[90vh] overflow-y-auto border-border bg-popover sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle className="text-base">Channel prices: {name}</DialogTitle>
          <DialogDescription className="text-xs">Net margin is what’s left after GST, that channel’s fees, shipping, packaging, returns and product cost.</DialogDescription>
        </DialogHeader>

        {savedQ.error && <PanelError message={savedQ.error.message} onRetry={savedQ.reload} />}
        {savedQ.loading && <p className="py-10 text-center text-sm text-muted-foreground"><Loader2 className="mr-2 inline h-4 w-4 animate-spin" aria-hidden />Loading…</p>}

        {results ? (
          <ul className="divide-y divide-border rounded-xl border border-border">
            {results.length === 0 && <li className="px-4 py-3 text-sm text-muted-foreground">No channel price needed to change.</li>}
            {results.map((r) => {
              const s = RESULT[r.status]
              return (
                <li key={r.channel} className="flex items-start gap-3 px-4 py-3 text-sm">
                  <s.icon className={cx('mt-0.5 h-4 w-4 shrink-0', s.tone)} aria-hidden />
                  <div className="min-w-0 flex-1">
                    <p className="font-medium">{saved?.channels.find((c) => c.channel === r.channel)?.name ?? r.channel}</p>
                    <p className="text-xs text-muted-foreground">{s.text}{r.message ? `: ${r.message}` : r.status === 'queued' ? ' in Agent Activity → Approval queue. The old price stays until then.' : ''}</p>
                  </div>
                  <p className="tabular whitespace-nowrap text-xs">{r.status === 'unchanged' || r.newPrice == null ? money(r.oldPrice) : `${money(r.oldPrice)} → ${money(r.newPrice)}`}</p>
                </li>
              )
            })}
          </ul>
        ) : saved && (
          <div className="space-y-4">
            <div className="grid gap-2 sm:grid-cols-3" role="group" aria-label="Pricing mode">
              {MODES.map((m) => (
                <button key={m.id} type="button" aria-pressed={mode === m.id} onClick={() => { setPicked(m.id); setError(null) }}
                  className={cx('rounded-xl border p-3 text-left transition-colors', mode === m.id ? 'border-brand bg-brand/10 ring-1 ring-brand/50' : 'border-border bg-card/60 hover:bg-secondary/40')}>
                  <span className={cx('text-xs font-bold', mode === m.id && 'text-brand-soft')}>{m.title}</span>
                  <span className="mt-1 block text-[11px] text-muted-foreground">{m.desc}</span>
                </button>
              ))}
            </div>

            {mode === 'equal_margin' && (
              <div className="flex flex-wrap items-end gap-3">
                <div className="space-y-1">
                  <Label htmlFor="cp-target" className="text-xs">Target net margin (%)</Label>
                  <Input id="cp-target" type="number" min={floor} max={60} step="0.5" value={target} onChange={(e) => setTargetDraft(e.target.value)} className="h-9 w-32" aria-invalid={!targetOk} aria-describedby="cp-target-note" />
                </div>
                <p id="cp-target-note" className={cx('pb-2 text-[11px]', targetOk ? 'text-muted-foreground' : 'text-danger')}>
                  {targetOk ? 'If your fees or costs change, EcomMind suggests a new price, or applies it in autonomous mode.' : `Choose a target between your ${floor}% floor and 60%.`}
                </p>
              </div>
            )}

            {rows.length === 0 ? <p className="rounded-xl border border-dashed border-border px-4 py-8 text-center text-sm text-muted-foreground">{name} isn’t listed on any channel yet.</p> : (
              <div className="overflow-x-auto rounded-xl border border-border">
                <table className="w-full min-w-[520px] text-xs">
                  <thead>
                    <tr className="border-b border-border text-left text-[10px] uppercase tracking-wider text-muted-foreground">
                      <th className="px-3 py-2 font-semibold">Channel</th>
                      <th className="px-3 py-2 text-right font-semibold">Price now</th>
                      <th className="px-3 py-2 text-right font-semibold">Net margin now</th>
                      <th className="px-3 py-2 text-right font-semibold">New price</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map(({ c, typed, next, change, reasons, margin }) => (
                      <tr key={c.channel} className="border-b border-border/60 last:border-0">
                        <td className="px-3 py-2.5"><p className="font-semibold">{c.name}</p><p className="text-[10px] text-muted-foreground">{c.ownPrice ? 'Own price' : 'Catalogue price'}{c.status === 'paused' ? ' · paused' : ''}</p></td>
                        <td className="tabular px-3 py-2.5 text-right">{money(c.price)}</td>
                        <td className={cx('tabular px-3 py-2.5 text-right', c.economics.netMarginPct < 0 && 'text-danger')}>{c.economics.netMarginPct}%</td>
                        <td className="px-3 py-2.5 text-right">
                          {mode === 'custom'
                            ? <Input type="number" min={1} step="1" aria-label={`${c.name} price in rupees`} value={typed} onChange={(e) => setPrices({ ...prices, [c.channel]: e.target.value })} className="ml-auto h-8 w-28 text-right text-xs" />
                            : <p className="tabular font-semibold">{next ? money(next) : mode === 'equal_margin' && targetOk && preview ? 'No price reaches it' : '…'}{margin != null && <span className="ml-1 font-normal text-muted-foreground">{margin}% net</span>}</p>}
                          {!!next && next !== c.price && <p className="tabular mt-0.5 text-[10px] text-muted-foreground">{change > 0 ? '+' : ''}{change.toFixed(1)}%</p>}
                          {mode === 'custom' && c.okPrices.length > 0 && <p className="tabular mt-0.5 text-[10px] text-muted-foreground">{rangesText(c.okPrices)} keeps {floor}% net</p>}
                          {reasons.length > 0 && <p className="mt-0.5 text-[10px] text-warning">Needs approval: {reasons.join(', ')}</p>}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            <p className="text-[11px] text-muted-foreground">Your mandate is checked for each channel on its own. Changes outside it wait in the approval queue; the others go through. A connected store gets the new price only if price updates are on in Connections. Everywhere else, change it in your seller account too.</p>
            {error && <p role="alert" className="text-xs text-danger">{error}</p>}
          </div>
        )}

        <DialogFooter>
          {results ? <Button size="sm" onClick={onClose}>Done</Button> : (
            <>
              <Button variant="outline" size="sm" onClick={onClose} disabled={busy}>Cancel</Button>
              <Button size="sm" onClick={() => void save()} disabled={busy || !rows.length || badPrice || (mode === 'equal_margin' && (!targetOk || !preview))} className="btn-glow border-0 text-white">
                {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />} Save channel prices
              </Button>
            </>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
