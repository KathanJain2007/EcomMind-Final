import { useState } from 'react'
import { ArrowRight, Loader2, Plus, Trash2, Warehouse } from 'lucide-react'
import { toast } from 'sonner'
import { api, ApiError, type ApiStockByLocation } from '@/lib/api'
import { formatNum } from '@/lib/format'
import { useApiQuery, useDataStore } from '@/store/DataStore'
import { PanelError } from '@/components/common'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'

const KINDS = [{ v: 'own', l: 'Another warehouse of mine' }, { v: 'fba', l: 'Amazon warehouse (FBA)' }, { v: 'flipkart', l: 'Flipkart warehouse' }]
const key = (id: number | null) => (id === null ? 'main' : String(id))

export function LocationsSheet({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const store = useDataStore()
  const q = useApiQuery<ApiStockByLocation>(open ? '/api/stock-locations' : null, ['products', 'orders'])
  const d = q.data
  const [add, setAdd] = useState({ name: '', kind: 'own' })
  const [move, setMove] = useState({ sku: '', qty: '', from: 'main', to: '' })
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<{ where: string; text: string } | null>(null)

  const run = async (where: string, done: string, fn: () => Promise<ApiStockByLocation>) => {
    setBusy(where)
    setError(null)
    try {
      store.setData('/api/stock-locations', await fn())
      store.invalidate('products', 'orders', 'activity')
      toast.success(done)
      return true
    } catch (e) {
      setError({ where, text: e instanceof ApiError ? e.message : 'That didn’t go through. Try again.' })
      return false
    } finally {
      setBusy(null)
    }
  }
  const id = (v: string) => (v === 'main' ? null : Number(v))
  const row = d?.products.find((p) => p.sku === move.sku)
  const available = row?.byLocation.find((l) => key(l.locationId) === move.from)?.quantity
  const qty = Number(move.qty)
  const failed = (where: string) => error?.where === where && <p role="alert" className="mt-2 rounded-lg border border-danger/30 bg-danger/10 px-3 py-2 text-xs text-danger">{error.text}</p>

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent className="w-full overflow-y-auto border-border bg-popover sm:max-w-2xl">
        <SheetHeader>
          <SheetTitle className="flex items-center gap-2"><Warehouse className="h-4.5 w-4.5 text-brand-soft" aria-hidden /> Stock locations</SheetTitle>
          <SheetDescription>{d?.rule ?? 'Where your units are.'}</SheetDescription>
        </SheetHeader>
        <div className="space-y-6 px-4 pb-6">
          {q.error && <PanelError message={q.error.message} onRetry={q.reload} />}
          {q.loading && <Skeleton className="h-48" />}
          {d && (
            <>
              <div className="overflow-x-auto rounded-lg border border-border">
                <Table>
                  <TableHeader>
                    <TableRow className="border-border hover:bg-transparent">
                      <TableHead className="text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">Product</TableHead>
                      {d.locations.map((l) => (
                        <TableHead key={key(l.id)} className="min-w-32 py-2 text-right align-top">
                          <span className="flex items-start justify-end gap-1 text-xs font-semibold text-foreground">{l.name}
                            {l.id !== null && l.units === 0 && (
                              <button type="button" className="text-muted-foreground hover:text-danger" aria-label={`Remove ${l.name}`} disabled={!!busy}
                                onClick={() => run('list', `${l.name} removed`, () => api(`/api/stock-locations/${l.id}`, { method: 'DELETE' }))}><Trash2 className="h-3.5 w-3.5" aria-hidden /></button>
                            )}
                          </span>
                          <span className="block text-[10px] font-normal text-muted-foreground">{l.kindLabel}</span>
                        </TableHead>
                      ))}
                      <TableHead className="text-right text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">Total</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {d.products.map((p) => (
                      <TableRow key={p.sku} className="border-border">
                        <TableCell className="whitespace-nowrap font-medium">{p.name}</TableCell>
                        {p.byLocation.map((l) => <TableCell key={key(l.locationId)} className="tabular text-right">{formatNum(l.quantity)}</TableCell>)}
                        <TableCell className="tabular text-right font-semibold">{formatNum(p.total)}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
              {failed('list')}

              {d.locations.length > 1 && d.products.length > 0 && (
                <section aria-labelledby="mv-title">
                  <h3 id="mv-title" className="mb-2 text-sm font-semibold">Move stock</h3>
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <div className="space-y-1.5"><Label htmlFor="mv-sku">Product</Label>
                      <Select value={move.sku} onValueChange={(v) => setMove({ ...move, sku: v })}>
                        <SelectTrigger id="mv-sku"><SelectValue placeholder="Choose a product" /></SelectTrigger>
                        <SelectContent>{d.products.map((p) => <SelectItem key={p.sku} value={p.sku}>{p.name}</SelectItem>)}</SelectContent>
                      </Select>
                    </div>
                    <div className="space-y-1.5"><Label htmlFor="mv-qty">Units{available != null ? ` (${formatNum(available)} there)` : ''}</Label><Input id="mv-qty" type="number" min={1} step={1} value={move.qty} onChange={(e) => setMove({ ...move, qty: e.target.value })} /></div>
                    <div className="space-y-1.5"><Label htmlFor="mv-from">From</Label>
                      <Select value={move.from} onValueChange={(v) => setMove({ ...move, from: v, to: move.to === v ? '' : move.to })}>
                        <SelectTrigger id="mv-from"><SelectValue /></SelectTrigger>
                        <SelectContent>{d.locations.map((l) => <SelectItem key={key(l.id)} value={key(l.id)}>{l.name}</SelectItem>)}</SelectContent>
                      </Select>
                    </div>
                    <div className="space-y-1.5"><Label htmlFor="mv-to">To</Label>
                      <Select value={move.to} onValueChange={(v) => setMove({ ...move, to: v })}>
                        <SelectTrigger id="mv-to"><SelectValue placeholder="Choose a location" /></SelectTrigger>
                        <SelectContent>{d.locations.filter((l) => key(l.id) !== move.from).map((l) => <SelectItem key={key(l.id)} value={key(l.id)}>{l.name}</SelectItem>)}</SelectContent>
                      </Select>
                    </div>
                  </div>
                  <Button size="sm" className="btn-glow mt-3 border-0 text-white" disabled={!!busy || !move.sku || !move.to || !(Number.isInteger(qty) && qty > 0)}
                    onClick={async () => {
                      if (await run('move', `${formatNum(qty)} units moved`, () => api('/api/stock-transfers', { body: { sku: move.sku, quantity: qty, fromLocationId: id(move.from), toLocationId: id(move.to) } }))) setMove({ ...move, qty: '' })
                    }}>
                    {busy === 'move' ? <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden /> : <ArrowRight className="h-3.5 w-3.5" aria-hidden />} Move units
                  </Button>
                  {failed('move')}
                </section>
              )}

              <section aria-labelledby="loc-title">
                <h3 id="loc-title" className="mb-2 text-sm font-semibold">Add a location</h3>
                <div className="grid grid-cols-1 items-end gap-3 sm:grid-cols-[1fr_1fr_auto]">
                  <div className="space-y-1.5"><Label htmlFor="loc-name">Name</Label><Input id="loc-name" value={add.name} maxLength={80} placeholder="Bhiwandi warehouse" onChange={(e) => setAdd({ ...add, name: e.target.value })} /></div>
                  <div className="space-y-1.5"><Label htmlFor="loc-kind">Type</Label>
                    <Select value={add.kind} onValueChange={(v) => setAdd({ ...add, kind: v })}>
                      <SelectTrigger id="loc-kind"><SelectValue /></SelectTrigger>
                      <SelectContent>{KINDS.map((k) => <SelectItem key={k.v} value={k.v}>{k.l}</SelectItem>)}</SelectContent>
                    </Select>
                  </div>
                  <Button variant="outline" disabled={!!busy || !add.name.trim()} onClick={async () => {
                    if (await run('add', `${add.name.trim()} added`, () => api('/api/stock-locations', { body: { name: add.name.trim(), kind: add.kind } }))) setAdd({ name: '', kind: 'own' })
                  }}>
                    {busy === 'add' ? <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden /> : <Plus className="h-3.5 w-3.5" aria-hidden />} Add
                  </Button>
                </div>
                {failed('add')}
              </section>
            </>
          )}
        </div>
      </SheetContent>
    </Sheet>
  )
}
