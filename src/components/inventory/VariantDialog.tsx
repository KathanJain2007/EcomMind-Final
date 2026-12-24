import { useState } from 'react'
import { Loader2 } from 'lucide-react'
import { toast } from 'sonner'
import { api, ApiError, type ApiProduct } from '@/lib/api'
import { formatOptions, parseOptions } from '@/lib/catalogue'
import { useDataStore } from '@/store/DataStore'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'

/** Add another size, colour or pack of a product. Mount with a key so it starts fresh. */
export function VariantDialog({ product, open, onOpenChange }: { product: ApiProduct; open: boolean; onOpenChange: (o: boolean) => void }) {
  const store = useDataStore()
  const [group, setGroup] = useState(product.variantGroup ?? product.name)
  const [own, setOwn] = useState(formatOptions(product.variantOptions))
  const [d, setD] = useState({ sku: '', options: '', price: String(product.price / 100), cost: String(product.cost / 100), stock: '0' })
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const save = async () => {
    const mine = parseOptions(own), theirs = parseOptions(d.options)
    const price = Math.round(Number(d.price) * 100), cost = Math.round(Number(d.cost) * 100), stock = Number(d.stock)
    if (!group.trim() || !d.sku.trim()) { setError('Enter a group name and a SKU.'); return }
    if (!mine || !theirs || !Object.keys(mine).length || !Object.keys(theirs).length) { setError('Write options like “Size: L, Colour: Black”.'); return }
    if (!(price > 0) || !(cost >= 0) || cost >= price) { setError('Unit cost must be below the selling price.'); return }
    if (!Number.isInteger(stock) || stock < 0) { setError('Enter the stock as a whole number.'); return }
    setSaving(true)
    setError(null)
    try {
      // The first variant puts the original product into the group too.
      if (!product.variantGroup) await api(`/api/products/${encodeURIComponent(product.sku)}`, { method: 'PATCH', body: { variantGroup: group.trim(), variantOptions: mine } })
      await api('/api/products', { body: {
        sku: d.sku.trim(), name: `${group.trim()} (${Object.values(theirs).join(', ')})`.slice(0, 160), category: product.category, price, cost, stock, icon: product.icon,
        hsnCode: product.hsnCode, gstRate: product.gstRate, variantGroup: group.trim(), variantOptions: theirs,
      } })
      store.invalidate('products', 'analytics', 'activity')
      toast.success('Variant added', { description: `${group.trim()} · ${formatOptions(theirs)}` })
      onOpenChange(false)
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Couldn’t add the variant. Try again.')
    } finally {
      setSaving(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Add a variant of {product.name}</DialogTitle>
          <DialogDescription>Each variant has its own SKU, price and stock. The group keeps them together.</DialogDescription>
        </DialogHeader>
        <div className="grid grid-cols-2 gap-3">
          {!product.variantGroup && (
            <>
              <div className="col-span-2 space-y-1.5"><Label htmlFor="vr-group">Group name</Label><Input id="vr-group" value={group} maxLength={80} onChange={(e) => setGroup(e.target.value)} /></div>
              <div className="col-span-2 space-y-1.5"><Label htmlFor="vr-own">Options of {product.sku}</Label><Input id="vr-own" value={own} onChange={(e) => setOwn(e.target.value)} placeholder="Colour: Black" /></div>
            </>
          )}
          <div className="col-span-2 space-y-1.5"><Label htmlFor="vr-opt">Options of the new variant</Label><Input id="vr-opt" value={d.options} onChange={(e) => setD({ ...d, options: e.target.value })} placeholder={own || 'Colour: White'} /></div>
          <div className="space-y-1.5"><Label htmlFor="vr-sku">New SKU</Label><Input id="vr-sku" value={d.sku} maxLength={40} onChange={(e) => setD({ ...d, sku: e.target.value })} placeholder={`${product.sku}-B`} /></div>
          <div className="space-y-1.5"><Label htmlFor="vr-stock">Current stock</Label><Input id="vr-stock" type="number" min={0} step={1} value={d.stock} onChange={(e) => setD({ ...d, stock: e.target.value })} /></div>
          <div className="space-y-1.5"><Label htmlFor="vr-price">Selling price (₹)</Label><Input id="vr-price" type="number" min={0} value={d.price} onChange={(e) => setD({ ...d, price: e.target.value })} /></div>
          <div className="space-y-1.5"><Label htmlFor="vr-cost">Unit cost (₹)</Label><Input id="vr-cost" type="number" min={0} value={d.cost} onChange={(e) => setD({ ...d, cost: e.target.value })} /></div>
          {error && <p className="col-span-2 rounded-lg border border-danger/30 bg-danger/10 px-3 py-2 text-xs text-danger" role="alert">{error}</p>}
        </div>
        <DialogFooter>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button className="btn-glow border-0 text-white" onClick={save} disabled={saving}>{saving ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden /> : 'Add variant'}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
