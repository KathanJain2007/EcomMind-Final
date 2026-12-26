/**
 * Channel profit calculator: what one unit actually earns on each marketplace.
 *
 * Same fee model as the backend's P&L (services/unit_economics.py), using the
 * seller's own fee rates where set. Leave shipping blank to use each channel's
 * rate. Everything runs in the browser; nothing is saved.
 */
import { useState } from 'react'
import { Calculator, Crown, Info, RotateCcw } from 'lucide-react'
import type { Product } from '@/data/demo'
import { cx, formatINR } from '@/lib/format'
import { commissionText, type FeeRates } from '@/lib/finance'
import { unitEconomics } from '@/lib/unitEconomics'
import { Card, CardContent } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Button } from '@/components/ui/button'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'

export interface ChannelFees extends FeeRates { id: string; name: string }
/** A listing's own commission, which applies at every price. */
export interface ListingRate { channel: string; sku: string; ownCommissionPct: number | null }

// Defaults match the backend's estimates for recorded orders (integrations/marketplaces.py).
const DEFAULTS = { packaging: 15, gstPct: 18, targetMarginPct: 15 }

const rs = (v: number) => formatINR(v, { decimals: Math.abs(v) < 1000 && Math.round(v) !== v ? 2 : 0 })

export function ProfitCalculator({ products, channels, listings }: { products: Product[]; channels: ChannelFees[]; listings: ListingRate[] }) {
  const [sku, setSku] = useState(products[0]?.sku ?? '')
  const product = products.find((p) => p.sku === sku) ?? products[0]
  const fresh = (p?: Product) => ({
    price: p ? String(p.price) : '', cost: p ? String(p.cost) : '', returnRate: p ? String(Math.round(p.returnRate * 1000) / 10) : '5',
    shipping: '', packaging: String(DEFAULTS.packaging), gst: String(p?.gstRate ?? DEFAULTS.gstPct), target: String(DEFAULTS.targetMarginPct),
  })
  const [form, setForm] = useState(() => fresh(product))
  const pick = (next: string) => { setSku(next); setForm(fresh(products.find((p) => p.sku === next))) }

  const num = (v: string) => (v.trim() === '' || !Number.isFinite(Number(v)) ? NaN : Number(v))
  const inputs = {
    price: num(form.price), cost: num(form.cost), shipping: form.shipping.trim() === '' ? null : num(form.shipping), packaging: num(form.packaging),
    gstPct: num(form.gst), returnRatePct: num(form.returnRate), targetMarginPct: num(form.target),
  }
  const invalid = Object.values(inputs).some((v) => v !== null && (Number.isNaN(v) || v < 0)) || inputs.price <= 0 || inputs.returnRatePct > 100 || inputs.targetMarginPct >= 100

  const rows = invalid ? [] : channels
    .map((channel) => {
      const own = listings.find((l) => l.channel === channel.id && l.sku === product?.sku)?.ownCommissionPct
      return own == null ? { c: channel, own: false } : { c: { ...channel, commissionPct: own, zeroCommissionUpTo: null }, own: true }
    })
    .map(({ c, own }) => ({ c, own, e: unitEconomics({
      ...inputs, shipping: inputs.shipping ?? c.shippingPerUnit / 100, commissionPct: c.commissionPct, fixedFee: c.fixedFee / 100,
      zeroCommissionUpTo: c.zeroCommissionUpTo == null ? null : c.zeroCommissionUpTo / 100,
    }) }))
    .sort((a, b) => b.e.net - a.e.net)
  const best = rows[0]
  const worst = rows[rows.length - 1]
  const maxAbs = Math.max(1, ...rows.map((r) => Math.abs(r.e.net)))

  if (!products.length) {
    return <p className="rounded-xl border border-dashed border-border px-4 py-10 text-center text-sm text-muted-foreground">Add a product to your catalogue to compare channel profit.</p>
  }

  const field = (key: keyof typeof form, label: string, suffix: string, step = '1', placeholder?: string) => (
    <div className="space-y-1">
      <Label htmlFor={`pc-${key}`} className="text-[11px] text-muted-foreground">{label}</Label>
      <div className="relative">
        <Input id={`pc-${key}`} type="number" min={0} step={step} placeholder={placeholder} inputMode="decimal" value={form[key]} onChange={(e) => setForm({ ...form, [key]: e.target.value })} className="h-9 pr-8 text-xs tabular" />
        <span className="pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2 text-[11px] text-muted-foreground">{suffix}</span>
      </div>
    </div>
  )

  return (
    <div className="grid gap-4 2xl:grid-cols-[340px_minmax(0,1fr)]">
      <Card className="card-surface h-fit">
        <CardContent className="space-y-4 p-4">
          <div className="flex items-center gap-2 text-sm font-semibold"><Calculator className="h-4 w-4 text-brand-soft" aria-hidden /> Unit economics</div>
          <div className="space-y-1">
            <Label className="text-[11px] text-muted-foreground">Product</Label>
            <Select value={product?.sku} onValueChange={pick}>
              <SelectTrigger className="h-9 text-xs"><SelectValue /></SelectTrigger>
              <SelectContent>{products.map((p) => <SelectItem key={p.sku} value={p.sku} className="text-xs">{p.name} · {p.sku}</SelectItem>)}</SelectContent>
            </Select>
          </div>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-3 2xl:grid-cols-2">
            {field('price', 'Selling price (incl. GST)', '₹', '0.01')}
            {field('cost', 'Unit cost', '₹', '0.01')}
            {field('shipping', 'Shipping per unit', '₹', '0.5', 'Channel rate')}
            {field('packaging', 'Packaging per unit', '₹', '0.5')}
            {field('gst', 'GST rate', '%', '0.5')}
            {field('returnRate', 'Return rate', '%', '0.1')}
          </div>
          <div className="grid grid-cols-2 gap-3 border-t border-border pt-3 md:grid-cols-3 2xl:grid-cols-2">
            {field('target', 'Target net margin', '%', '0.5')}
            <div className="flex items-end">
              <Button variant="ghost" size="sm" className="h-9 w-full text-xs" onClick={() => setForm(fresh(product))}><RotateCcw className="h-3.5 w-3.5" aria-hidden /> Reset</Button>
            </div>
          </div>
          {invalid && <p className="text-xs text-danger" role="alert">Enter a selling price above ₹0 and non-negative costs; percentages must be below 100.</p>}
        </CardContent>
      </Card>

      <div className="min-w-0 space-y-4">
        {best && worst && (
          <div className="grid gap-3 sm:grid-cols-3">
            <div className={cx('rounded-xl border p-3.5', best.e.net >= 0 ? 'border-success/30 bg-success/8' : 'border-warning/30 bg-warning/8')}>
              <p className={cx('flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider', best.e.net >= 0 ? 'text-success' : 'text-warning')}><Crown className="h-3.5 w-3.5" aria-hidden /> {best.e.net >= 0 ? 'Most profitable' : 'Smallest loss'}</p>
              <p className="mt-1 text-sm font-bold">{best.c.name}</p>
              <p className="tabular text-xs text-muted-foreground">{rs(best.e.net)} per unit · {best.e.marginPct.toFixed(1)}% net</p>
            </div>
            <div className="rounded-xl border border-border bg-card/70 p-3.5">
              <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">Gap to least profitable</p>
              <p className="tabular mt-1 text-sm font-bold">{rs(best.e.net - worst.e.net)} per unit</p>
              <p className="text-xs text-muted-foreground">{worst.c.name}: {rs(worst.e.net)} per unit</p>
            </div>
            <div className={cx('rounded-xl border p-3.5', rows.some((r) => r.e.net < 0) ? 'border-danger/30 bg-danger/8' : 'border-border bg-card/70')}>
              <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">Loss-making channels</p>
              <p className="tabular mt-1 text-sm font-bold">{rows.filter((r) => r.e.net < 0).length} of {rows.length}</p>
              <p className="text-xs text-muted-foreground">{rows.some((r) => r.e.net < 0) ? 'Raise the price or stop selling there' : 'Every channel makes money at this price'}</p>
            </div>
          </div>
        )}

        <Card className="card-surface overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full min-w-[680px] text-xs">
              <thead>
                <tr className="border-b border-border text-left text-[10px] uppercase tracking-wider text-muted-foreground">
                  <th className="px-4 py-2.5 font-semibold">Channel</th>
                  <th className="px-2 py-2.5 text-right font-semibold">Net / unit</th>
                  <th className="px-2 py-2.5 text-right font-semibold">GST</th>
                  <th className="px-2 py-2.5 text-right font-semibold">Marketplace fees</th>
                  <th className="px-2 py-2.5 text-right font-semibold">Ship + pack</th>
                  <th className="px-2 py-2.5 text-right font-semibold">Returns</th>
                  <th className="px-2 py-2.5 text-right font-semibold">Break-even</th>
                  <th className="px-4 py-2.5 text-right font-semibold">Price for {Number.isNaN(inputs.targetMarginPct) ? '—' : inputs.targetMarginPct}% net</th>
                </tr>
              </thead>
              <tbody>
                {rows.map(({ c, own, e }, i) => (
                  <tr key={c.id} className="border-b border-border/60 last:border-0">
                    <td className="px-4 py-3">
                      <p className="flex items-center gap-1.5 font-semibold">{c.name}{i === 0 && rows.length > 1 && <Crown className="h-3.5 w-3.5 text-success" aria-label="Most profitable" />}</p>
                      <p className="text-[10px] text-muted-foreground">{e.commissionPct}% + {formatINR(c.fixedFee / 100)} per order{own && ' · this listing’s rate'}</p>
                      {!!c.zeroCommissionUpTo && c.commissionPct > 0 && <p className="text-[10px] text-muted-foreground">{commissionText(c)}</p>}
                    </td>
                    <td className="px-2 py-3 text-right">
                      <p className={cx('tabular font-bold', e.net >= 0 ? 'text-success' : 'text-danger')}>{rs(e.net)}</p>
                      <div className="ml-auto mt-1 h-1 w-20 overflow-hidden rounded-full bg-secondary" aria-hidden>
                        <div className={cx('h-full rounded-full', e.net >= 0 ? 'bg-success' : 'bg-danger')} style={{ width: `${(Math.abs(e.net) / maxAbs) * 100}%` }} />
                      </div>
                      <p className="tabular text-[10px] text-muted-foreground">{e.marginPct.toFixed(1)}% net</p>
                    </td>
                    <td className="tabular px-2 py-3 text-right text-muted-foreground">{rs(e.gst)}</td>
                    <td className="tabular px-2 py-3 text-right text-muted-foreground">{rs(e.commission)}</td>
                    <td className="tabular px-2 py-3 text-right text-muted-foreground">{rs(e.shipping + e.packaging)}</td>
                    <td className="tabular px-2 py-3 text-right text-muted-foreground">{rs(e.returns)}</td>
                    <td className="tabular px-2 py-3 text-right">{e.breakEven != null ? rs(e.breakEven) : '—'}</td>
                    <td className="tabular px-4 py-3 text-right font-semibold">{e.targetPrice != null ? rs(e.targetPrice) : 'Not reachable'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>

        <p className="flex items-start gap-2 text-[11px] leading-relaxed text-muted-foreground">
          <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden />
          Same model as Profit &amp; Loss: commission on the order value plus a fixed fee per order. Some channels charge no
          commission up to a price limit, so a price just above it can earn less than one just below. GST is included in the price, and shipping and packaging. A returned unit is refunded, so its margin is lost, and it pays shipping back.
          Rates are estimates until you enter your own on the Profit &amp; Loss page.
        </p>
      </div>
    </div>
  )
}
