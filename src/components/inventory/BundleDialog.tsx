import { useState } from 'react'
import { Loader2, Plus, Trash2 } from 'lucide-react'
import { toast } from 'sonner'
import { api, ApiError, type ApiBundle, type ApiProduct } from '@/lib/api'
import { formatNum, formatPaise } from '@/lib/format'
import { useDataStore } from '@/store/DataStore'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'

interface Line { sku: string; quantity: string }

/** Create a bundle, or change what is in one. Mount with a key so it starts fresh. */
export function BundleDialog({ products, bundle, open, onOpenChange }: { products: ApiProduct[]; bundle?: ApiBundle; open: boolean; onOpenChange: (o: boolean) => void }) {
  const store = useDataStore()
  const parts = products.filter((p) => p.kind !== 'bundle')
  const [draft, setDraft] = useState({ name: '', sku: '', price: '' })
  const [lines, setLines] = useState<Line[]>(bundle?.items.map((i) => ({ sku: i.sku, quantity: String(i.quantity) }))
    ?? parts.slice(0, 2).map((p) => ({ sku: p.sku, quantity: '1' })))
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const chosen = lines.map((l) => ({ p: parts.find((p) => p.sku === l.sku), q: Number(l.quantity) }))
  const ok = chosen.every((c) => c.p && Number.isInteger(c.q) && c.q > 0)
  const cost = ok ? chosen.reduce((s, c) => s + c.p!.cost * c.q, 0) : null
  const apart = ok ? chosen.reduce((s, c) => s + c.p!.price * c.q, 0) : null
  const makes = ok && chosen.length ? Math.min(...chosen.map((c) => Math.floor(c.p!.stock / c.q))) : null

  const save = async () => {
    const price = Math.round(Number(draft.price) * 100)
    if (!bundle && (!draft.name.trim() || !draft.sku.trim() || !(price > 0))) { setError('Enter a name, SKU and price.'); return }
    if (!ok) { setError('Choose a product and a whole number of units on every line.'); return }
    setSaving(true)
    setError(null)
    const items = chosen.map((c) => ({ sku: c.p!.sku, quantity: c.q }))
    try {
      if (bundle) await api(`/api/bundles/${encodeURIComponent(bundle.sku)}/items`, { method: 'PUT', body: { items } })
      else await api('/api/bundles', { body: { sku: draft.sku.trim(), name: draft.name.trim(), category: chosen[0].p!.category, price, items } })
      store.invalidate('products', 'analytics', 'activity', 'orders')
      toast.success(bundle ? 'Bundle contents saved' : `${draft.name.trim()} created`, { description: 'Its stock and cost follow its products.' })
      onOpenChange(false)
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Couldn’t save the bundle. Try again.')
    } finally {
      setSaving(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{bundle ? `Change ${bundle.name}` : 'New bundle'}</DialogTitle>
          <DialogDescription>Products sold together under one SKU. Each sale takes its products out of stock.</DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          {!bundle && (
            <div className="grid grid-cols-2 gap-3">
              <div className="col-span-2 space-y-1.5"><Label htmlFor="bd-name">Bundle name</Label><Input id="bd-name" value={draft.name} maxLength={160} onChange={(e) => setDraft({ ...draft, name: e.target.value })} placeholder="Fitness Starter Kit" /></div>
              <div className="space-y-1.5"><Label htmlFor="bd-sku">SKU</Label><Input id="bd-sku" value={draft.sku} maxLength={40} onChange={(e) => setDraft({ ...draft, sku: e.target.value })} placeholder="KIT-001" /></div>
              <div className="space-y-1.5"><Label htmlFor="bd-price">Selling price (₹)</Label><Input id="bd-price" type="number" min={0} value={draft.price} onChange={(e) => setDraft({ ...draft, price: e.target.value })} /></div>
            </div>
          )}
          <fieldset className="space-y-2">
            <legend className="mb-1.5 text-sm font-medium">What’s inside</legend>
            {lines.map((l, i) => (
              <div key={i} className="flex items-center gap-2">
                <Select value={l.sku} onValueChange={(v) => setLines(lines.map((x, j) => (j === i ? { ...x, sku: v } : x)))}>
                  <SelectTrigger className="min-w-0 flex-1" aria-label={`Product ${i + 1}`}><SelectValue placeholder="Choose a product" /></SelectTrigger>
                  <SelectContent>{parts.filter((p) => p.sku === l.sku || !lines.some((x) => x.sku === p.sku)).map((p) => <SelectItem key={p.sku} value={p.sku}>{p.name}</SelectItem>)}</SelectContent>
                </Select>
                <Input className="w-20" type="number" min={1} step={1} value={l.quantity} aria-label={`Units of product ${i + 1}`} onChange={(e) => setLines(lines.map((x, j) => (j === i ? { ...x, quantity: e.target.value } : x)))} />
                <Button type="button" variant="ghost" size="icon" aria-label={`Remove product ${i + 1}`} disabled={lines.length === 1} onClick={() => setLines(lines.filter((_, j) => j !== i))}><Trash2 className="h-4 w-4" aria-hidden /></Button>
              </div>
            ))}
            <Button type="button" variant="outline" size="sm" disabled={lines.length >= Math.min(20, parts.length)} onClick={() => setLines([...lines, { sku: '', quantity: '1' }])}><Plus className="h-3.5 w-3.5" aria-hidden /> Add a product</Button>
          </fieldset>
          <p className="rounded-lg border border-border bg-secondary/40 px-3 py-2 text-xs text-muted-foreground">
            {cost == null ? 'Choose the products to see the cost and how many you can sell.'
              : <>Cost {formatPaise(cost)} · sold separately for {formatPaise(apart!)} · stock for {formatNum(makes ?? 0)} {makes === 1 ? 'bundle' : 'bundles'}</>}
          </p>
          {error && <p className="rounded-lg border border-danger/30 bg-danger/10 px-3 py-2 text-xs text-danger" role="alert">{error}</p>}
        </div>
        <DialogFooter>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button className="btn-glow border-0 text-white" onClick={save} disabled={saving}>{saving ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden /> : bundle ? 'Save contents' : 'Create bundle'}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
