/** The Connections tab on the Selling page: connect a store, see how its sync is doing, link its items and settle differences. */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router'
import { AlertTriangle, ChevronDown, FileUp, Info, Link2, Loader2, Plug, RefreshCw, Unplug } from 'lucide-react'
import { toast } from 'sonner'
import { useApiQuery, useDataStore } from '@/store/DataStore'
import { useApp } from '@/store/AppContext'
import { api, ApiError } from '@/lib/api'
import { CHANNELS, problemText, syncChannel, type ChannelConnection, type ChannelDetail, type ChannelItem, type LiveChannel } from '@/lib/channels'
import { desktopBridge } from '@/lib/desktop'
import { cx, formatDate, formatDateTime, formatNum, formatPaise } from '@/lib/format'
import { SITE_URL } from '@/lib/routeMeta'
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'

export interface ConnectedChannel { id: string; name: string; connection: ChannelConnection }
const money = (p: number | null) => (p == null ? '—' : formatPaise(p, { decimals: p % 100 ? 2 : 0 }))
const message = (e: unknown) => (e instanceof ApiError ? e.message : 'Something went wrong. Try again.')

const READS: Record<LiveChannel, string> = {
  shopify: 'Your products, stock at each location, and orders from the last 60 days with the city, state and pincode. No names, emails or street addresses. A phone number is read only if you turn on WhatsApp confirmation and the customer agreed to it at checkout.',
  amazon: 'Your listings, stock, orders, returns, settlement reports and Amazon’s fee estimates. No customer details at all.',
  flipkart: 'Your listings, stock, orders, cancellations and returns. EcomMind keeps no customer details.',
}

export function Connections({ channels: all, onShowOrders }: { channels: ConnectedChannel[]; onShowOrders: () => void }) {
  // The short names read better in sentences: "Shopify", not "Shopify Storefront".
  const channels = useMemo(() => all.map((c) => ({ ...c, name: CHANNELS.find((x) => x.id === c.id)?.name ?? c.name })), [all])
  const store = useDataStore()
  const { auth } = useApp()
  const [params, setParams] = useSearchParams()
  const [syncing, setSyncing] = useState<string[]>([])
  const [connecting, setConnecting] = useState<ConnectedChannel | null>(null)
  const [open, setOpen] = useState<string | null>(() => params.get('channel'))
  const refresh = useCallback(() => store.invalidate('orders', 'products', 'analytics', 'activity'), [store])

  const sync = useCallback(async (id: LiveChannel, light: boolean) => {
    setSyncing((s) => [...s, id])
    try {
      const r = await syncChannel(id, light, refresh)
      if (!light && r.result === 'completed') toast.success('Sync finished')
      if (!light && r.result === 'busy') toast.info('A sync is already running')
    } catch (e) {
      if (!light) toast.error('Sync didn’t run', { description: message(e) })
    } finally {
      setSyncing((s) => s.filter((x) => x !== id))
      refresh()
    }
  }, [refresh])

  // Coming back from a channel: say how it went, then take the result out of the address.
  const landed = useRef(false)
  useEffect(() => {
    const id = params.get('channel'), problem = params.get('problem')
    if (landed.current || !id || !(problem || params.get('connected'))) return
    landed.current = true
    if (problem) toast.error('Not connected', { description: problemText(problem) })
    else toast.success('Connected', { description: 'EcomMind is reading your listings and orders. It changes nothing in your store until you say so.' })
    const next = new URLSearchParams(params)
    for (const k of ['channel', 'problem', 'connected']) next.delete(k)
    setParams(next, { replace: true })
  }, [params, setParams])

  // Opening this tab catches up with any store that is due.
  const started = useRef(new Set<string>())
  useEffect(() => {
    for (const c of channels) {
      if (c.connection.status !== 'active' || !c.connection.due || started.current.has(c.connection.id!)) continue
      started.current.add(c.connection.id!)
      void sync(c.id as LiveChannel, true)
    }
  }, [channels, sync])

  return (
    <div className="space-y-4">
      <p className="max-w-3xl text-xs leading-relaxed text-muted-foreground">
        With live sync, orders arrive by themselves and stock stays the same everywhere. You approve EcomMind on the channel’s own page, so never share a password or key here. Other channels work from the order files you import.
      </p>
      <div className="grid gap-4 lg:grid-cols-2 lg:items-start">
        {channels.map((ch) => (
          <ChannelCard
            key={ch.id} ch={ch} syncing={syncing.includes(ch.id) || !!ch.connection.busy} open={open === ch.id}
            onToggle={() => setOpen(open === ch.id ? null : ch.id)} onConnect={() => setConnecting(ch)} onSync={() => void sync(ch.id as LiveChannel, false)}
            onChanged={refresh} onShowOrders={onShowOrders}
          />
        ))}
      </div>
      {connecting && <ConnectDialog ch={connecting} demo={auth.isDemo} onClose={() => setConnecting(null)} />}
    </div>
  )
}

function ConnectDialog({ ch, demo, onClose }: { ch: ConnectedChannel; demo: boolean; onClose: () => void }) {
  const [shop, setShop] = useState('')
  const [prices, setPrices] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const id = ch.id as LiveChannel
  const inApp = !!desktopBridge()

  const go = async () => {
    setBusy(true)
    setError(null)
    try {
      const { url } = await api<{ url: string }>(`/api/channels/${id}/connect`, { body: { shop: shop.trim(), priceUpdates: prices } })
      window.location.assign(url)
    } catch (e) {
      setError(message(e))
      setBusy(false)
    }
  }

  return (
    <Dialog open onOpenChange={(o) => !o && !busy && onClose()}>
      <DialogContent className="max-h-[calc(100dvh-2rem)] overflow-y-auto border-border bg-popover sm:max-w-md">
        <DialogHeader>
          <DialogTitle className="text-base">Connect {ch.name}</DialogTitle>
          <DialogDescription className="text-xs">
            {demo ? 'This is a demo, so no real store can be connected. Create a free account to connect yours.'
              : inApp ? `Connect on the website: open ${SITE_URL.replace('https://', '')} in your browser, sign in with this account, then go to Selling and Connections. The store shows up here as soon as it’s connected.`
                : `${ch.name} opens next. Sign in there and approve EcomMind.`}
          </DialogDescription>
        </DialogHeader>
        {!demo && !inApp && (
          <form id="connect-channel" className="space-y-4" onSubmit={(e) => { e.preventDefault(); void go() }}>
            {ch.connection.needsShop && (
              <div className="space-y-1">
                <Label htmlFor="shop-address">Your store’s address</Label>
                <Input id="shop-address" value={shop} onChange={(e) => setShop(e.target.value)} placeholder="your-store.myshopify.com" autoComplete="off" autoCapitalize="none" spellCheck={false} required />
                <p className="text-[11px] text-muted-foreground">The myshopify.com address, which is also in your Shopify admin’s web address.</p>
              </div>
            )}
            <div className="space-y-1.5 rounded-lg border border-border bg-secondary/30 p-3 text-xs">
              <p className="font-semibold text-foreground">What EcomMind reads</p>
              <p className="text-muted-foreground">{READS[id]}</p>
              <p className="pt-1 font-semibold text-foreground">What it changes</p>
              <p className="text-muted-foreground">Nothing, until you turn on “Update my store”.</p>
            </div>
            {id === 'shopify' && (
              <label className="flex items-start gap-2.5 text-xs">
                <Checkbox checked={prices} onCheckedChange={(v) => setPrices(v === true)} className="mt-0.5" />
                <span>Also ask Shopify to allow price updates. <span className="text-muted-foreground">You can connect again later to add this.</span></span>
              </label>
            )}
            {error && <p role="alert" className="text-xs text-danger">{error}</p>}
          </form>
        )}
        <DialogFooter>
          <Button variant="outline" size="sm" disabled={busy} onClick={onClose}>{demo || inApp ? 'Close' : 'Cancel'}</Button>
          {!demo && !inApp && (
            <Button type="submit" form="connect-channel" size="sm" disabled={busy} className="btn-glow border-0 text-white">
              {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />} Continue to {ch.name}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function Note({ tone = 'info', children }: { tone?: 'info' | 'warning'; children: React.ReactNode }) {
  const Icon = tone === 'warning' ? AlertTriangle : Info
  return (
    <div className={cx('flex items-start gap-2 rounded-lg border p-2.5 text-xs', tone === 'warning' ? 'border-warning/30 bg-warning/5' : 'border-border bg-secondary/30 text-muted-foreground')}>
      <Icon className={cx('mt-0.5 h-3.5 w-3.5 shrink-0', tone === 'warning' && 'text-warning')} aria-hidden />
      <div className="min-w-0">{children}</div>
    </div>
  )
}

function ChannelCard({ ch, syncing, open, onToggle, onConnect, onSync, onChanged, onShowOrders }: {
  ch: ConnectedChannel; syncing: boolean; open: boolean
  onToggle: () => void; onConnect: () => void; onSync: () => void; onChanged: () => void; onShowOrders: () => void
}) {
  const c = ch.connection
  const [busy, setBusy] = useState(false)
  const [leaving, setLeaving] = useState(false)
  const on = c.status !== 'none'

  const send = async (call: () => Promise<unknown>, done?: string) => {
    setBusy(true)
    try {
      await call()
      if (done) toast.success(done)
    } catch (e) {
      toast.error('That didn’t work', { description: message(e) })
    } finally {
      setBusy(false)
      onChanged()
    }
  }
  const set = (body: { pushStock?: boolean; pushPrice?: boolean }) => send(() => api(`/api/channels/${ch.id}`, { method: 'PATCH', body }))

  return (
    <Card className={cx('card-surface min-w-0', open && on && 'lg:col-span-2')}>
      <CardContent className="space-y-3 p-4">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="min-w-0">
            <h3 className="text-sm font-semibold text-foreground">{ch.name}</h3>
            {on && <p className="truncate text-[11px] text-muted-foreground">{c.shopName}</p>}
          </div>
          <Badge variant="outline" className={cx('text-[10px]', c.mode === 'live' ? 'border-success/30 text-success' : 'border-border text-muted-foreground')}>{c.label}</Badge>
        </div>

        {!on && (c.canConnect ? (
          <div className="space-y-3">
            <p className="text-xs text-muted-foreground">Not connected. Until you connect, {ch.name} orders come from the files you import.</p>
            <Button size="sm" onClick={onConnect} className="btn-glow gap-1.5 border-0 text-xs text-white"><Plug className="h-3.5 w-3.5" aria-hidden /> Connect</Button>
          </div>
        ) : (
          <div className="space-y-3">
            <p className="text-xs text-muted-foreground">Live sync isn’t available for {ch.name} yet. Import its order file to keep your records up to date.</p>
            <Button asChild variant="outline" size="sm" className="gap-1.5 text-xs"><Link to="/import"><FileUp className="h-3.5 w-3.5" aria-hidden /> Import a file</Link></Button>
          </div>
        ))}

        {on && (
          <>
            <p className="text-xs text-muted-foreground" role="status">
              {c.status === 'reconnect' ? 'Not syncing'
                : syncing ? (c.firstSyncDone ? 'Syncing now…' : 'First sync running. This can take a few minutes.')
                  : c.lastSyncAt ? `Last synced ${formatDateTime(c.lastSyncAt)}` : 'Waiting for the first sync'}
              {!!c.linked && ` · ${formatNum(c.linked)} ${c.linked === 1 ? 'item' : 'items'} linked`}
              {!!c.waitingUpdates && ` · ${formatNum(c.waitingUpdates)} ${c.waitingUpdates === 1 ? 'update' : 'updates'} waiting`}
            </p>

            {c.status === 'reconnect' && <Note tone="warning"><p>{c.error ?? `${ch.name} needs you to connect again.`}</p></Note>}
            {c.status === 'active' && c.error && <Note tone="warning"><p>{c.error}</p></Note>}
            {c.status === 'active' && c.updateError && <Note tone="warning"><p>An update didn’t go through. {c.updateError}</p></Note>}
            {c.accessEndsAt && <Note tone="warning"><p>{ch.name}’s permission ends on {formatDate(c.accessEndsAt)}. Connect again before then to keep syncing.</p></Note>}
            {!!c.oversold && (
              <Note tone="warning">
                <p>{c.oversold} {c.oversold === 1 ? 'order was' : 'orders were'} sold with no stock left. Restock and take the units, or cancel on {ch.name}.</p>
                <button type="button" onClick={onShowOrders} className="mt-1 font-medium text-foreground underline underline-offset-4">Show orders</button>
              </Note>
            )}
            {!!c.unlinked && (
              <Note>
                <p>{c.unlinked} {c.unlinked === 1 ? 'item isn’t' : 'items aren’t'} linked to a product{c.heldOrders ? `, and ${c.heldOrders} ${c.heldOrders === 1 ? 'order waits' : 'orders wait'} for them` : ''}.</p>
              </Note>
            )}

            {c.status === 'active' && (
              <fieldset className="space-y-2.5 rounded-lg border border-border p-3" disabled={busy}>
                <legend className="px-1 text-xs font-semibold text-foreground">Update my store</legend>
                <Toggle id={`${ch.id}-stock`} label="Stock" checked={!!c.pushStock} disabled={busy || !c.firstSyncDone} onChange={(v) => void set({ pushStock: v })}
                  help={!c.firstSyncDone ? 'Ready after the first sync.' : c.pushStock ? `EcomMind sets the quantity on ${ch.name} after every stock change.`
                    : 'Off. Check the differences first: turning this on sends EcomMind’s quantities for every linked item.'} />
                <Toggle id={`${ch.id}-price`} label="Prices" checked={!!c.pushPrice} disabled={busy || (!c.canPushPrice && !c.pushPrice)} onChange={(v) => void set({ pushPrice: v })}
                  help={!c.canPushPrice ? `${ch.name} hasn’t allowed price updates. Connect again with that box ticked.` : c.pushPrice ? 'A price is sent when it changes here, after your mandate and approvals.' : 'Off. Turn on to send a price when it changes here, after your mandate and approvals.'} />
              </fieldset>
            )}

            <div className="flex flex-wrap items-center gap-2">
              {c.status === 'active'
                ? <Button size="sm" variant="outline" onClick={onSync} disabled={syncing || busy} className="gap-1.5 text-xs"><RefreshCw className={cx('h-3.5 w-3.5', syncing && 'animate-spin')} aria-hidden /> Sync now</Button>
                : <Button size="sm" onClick={onConnect} disabled={!c.canConnect} className="btn-glow gap-1.5 border-0 text-xs text-white"><Plug className="h-3.5 w-3.5" aria-hidden /> Connect again</Button>}
              <Button size="sm" variant="ghost" onClick={onToggle} aria-expanded={open} className="gap-1.5 text-xs">
                <Link2 className="h-3.5 w-3.5" aria-hidden /> Items and differences <ChevronDown className={cx('h-3.5 w-3.5 transition-transform', open && 'rotate-180')} aria-hidden />
              </Button>
              {c.status === 'active' && ((c.accessEndsAt && c.canConnect) || (!c.canPushPrice && c.canConnect)) && <Button size="sm" variant="ghost" onClick={onConnect} className="text-xs">Connect again</Button>}
              <Button size="sm" variant="ghost" onClick={() => setLeaving(true)} disabled={busy} className="gap-1.5 text-xs text-muted-foreground"><Unplug className="h-3.5 w-3.5" aria-hidden /> Disconnect</Button>
            </div>
            {open && <Items channel={ch.id as LiveChannel} name={ch.name} pushing={{ stock: !!c.pushStock, price: !!c.pushPrice }} onChanged={onChanged} />}
          </>
        )}
      </CardContent>

      <AlertDialog open={leaving} onOpenChange={setLeaving}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Disconnect {ch.name}?</AlertDialogTitle>
            <AlertDialogDescription>
              EcomMind deletes its access and stops syncing. Orders already recorded stay here, and nothing changes in your store. You can connect again at any time.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Keep connected</AlertDialogCancel>
            <AlertDialogAction onClick={() => void send(() => api(`/api/channels/${ch.id}`, { method: 'DELETE' }), `${ch.name} disconnected`)}>Disconnect</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </Card>
  )
}

function Toggle({ id, label, help, checked, disabled, onChange }: { id: string; label: string; help: string; checked: boolean; disabled: boolean; onChange: (v: boolean) => void }) {
  return (
    <div className="flex items-start justify-between gap-3">
      <div className="min-w-0">
        <Label htmlFor={id} className="text-xs font-medium">{label}</Label>
        <p id={`${id}-help`} className="text-[11px] text-muted-foreground">{help}</p>
      </div>
      <Switch id={id} checked={checked} disabled={disabled} onCheckedChange={onChange} aria-describedby={`${id}-help`} />
    </div>
  )
}

function Items({ channel, name, pushing, onChanged }: { channel: LiveChannel; name: string; pushing: { stock: boolean; price: boolean }; onChanged: () => void }) {
  const { catalog } = useApp()
  const q = useApiQuery<ChannelDetail>(`/api/channels/${channel}`, ['orders', 'products'])
  const [busy, setBusy] = useState<number | null>(null)
  const [all, setAll] = useState(false)
  if (q.error) return <p className="text-xs text-danger">{q.error.message}</p>
  if (!q.data) return <p className="flex items-center gap-2 text-xs text-muted-foreground"><Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden /> Loading items…</p>
  const { unlinked, ignored, linked, differences, comparedAt } = q.data.items

  const act = async (i: ChannelItem, call: () => Promise<unknown>, done: string) => {
    setBusy(i.id)
    try {
      const r = await call() as { ordersTakenIn?: number }
      toast.success(done, r.ordersTakenIn ? { description: `${r.ordersTakenIn} waiting ${r.ordersTakenIn === 1 ? 'order was' : 'orders were'} recorded.` } : undefined)
    } catch (e) {
      toast.error('That didn’t work', { description: message(e) })
    } finally {
      setBusy(null)
      onChanged()
    }
  }
  const link = (i: ChannelItem, sku: string | null, isIgnored = false) => act(i, () => api(`/api/channels/${channel}/items/${i.id}`, { method: 'PUT', body: { sku, ignored: isIgnored } }),
    sku ? 'Item linked' : isIgnored ? 'Item ignored' : 'Item unlinked')
  const settle = (i: ChannelItem, use: 'ours' | 'theirs') => act(i, () => api(`/api/channels/${channel}/items/${i.id}/resolve`, { body: { use } }),
    use === 'ours' ? 'Queued for the next sync' : `Took ${name}’s count`)
  const shown = all ? linked : linked.slice(0, 20)

  return (
    <div className="space-y-5 border-t border-border pt-4">
      {unlinked.length > 0 && (
        <section aria-label="Items to link">
          <h4 className="text-xs font-semibold text-foreground">Link these items ({unlinked.length})</h4>
          <p className="mb-2 text-[11px] text-muted-foreground">No product here has the same SKU. Choose which product each one is, or ignore it.</p>
          <ul className="divide-y divide-border rounded-lg border border-border">
            {unlinked.map((i) => (
              <li key={i.id} className="flex flex-col gap-2 p-3 sm:flex-row sm:items-center">
                <ItemName i={i} extra={i.heldOrders ? `${i.heldOrders} waiting ${i.heldOrders === 1 ? 'order' : 'orders'}` : undefined} />
                <div className="flex items-center gap-2">
                  <Select disabled={busy === i.id} onValueChange={(sku) => void link(i, sku)}>
                    <SelectTrigger className="h-8 w-full min-w-0 text-xs sm:w-56" aria-label={`Product for ${i.title}`}><SelectValue placeholder="Choose a product" /></SelectTrigger>
                    <SelectContent>{catalog.map((p) => <SelectItem key={p.sku} value={p.sku} className="text-xs">{p.name} · {p.sku}</SelectItem>)}</SelectContent>
                  </Select>
                  <Button size="sm" variant="ghost" className="h-8 text-xs" disabled={busy === i.id} onClick={() => void link(i, null, true)}>Ignore</Button>
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}

      <section aria-label="Differences">
        <h4 className="text-xs font-semibold text-foreground">Differences ({differences.length})</h4>
        <p className="mb-2 text-[11px] text-muted-foreground">
          {comparedAt ? `Compared ${formatDateTime(comparedAt)}, and again every day.` : 'Compared after the first sync.'}
          {differences.length === 0 && comparedAt && ` ${name} and EcomMind show the same stock and prices.`}
        </p>
        {differences.length > 0 && (
          <ul className="divide-y divide-border rounded-lg border border-border">
            {differences.map((i) => {
              const units = i.ourQuantity != null && i.quantity != null && i.quantity !== i.ourQuantity
              const price = i.ourPrice != null && i.price != null && i.price !== i.ourPrice
              return (
                <li key={i.id} className="flex flex-col gap-2 p-3 sm:flex-row sm:items-center">
                  <ItemName i={i} extra={i.error ?? undefined} />
                  <div className="tabular text-xs sm:w-56">
                    {units && <p><span className="text-muted-foreground">Stock:</span> {name} {i.quantity} · EcomMind {i.ourQuantity}</p>}
                    {price && <p><span className="text-muted-foreground">Price:</span> {name} {money(i.price)} · EcomMind {money(i.ourPrice)}</p>}
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {((units && pushing.stock) || (price && pushing.price)) && <Button size="sm" variant="outline" className="h-8 text-xs" disabled={busy === i.id} onClick={() => void settle(i, 'ours')}>Use EcomMind’s</Button>}
                    {units && <Button size="sm" variant="ghost" className="h-8 text-xs" disabled={busy === i.id} onClick={() => void settle(i, 'theirs')}>Use {name}’s stock</Button>}
                  </div>
                </li>
              )
            })}
          </ul>
        )}
      </section>

      {linked.length > 0 && (
        <section aria-label="Linked items">
          <h4 className="mb-2 text-xs font-semibold text-foreground">Linked items ({linked.length})</h4>
          <ul className="divide-y divide-border rounded-lg border border-border">
            {shown.map((i) => (
              <li key={i.id} className="flex flex-col gap-1 p-3 sm:flex-row sm:items-center sm:gap-3">
                <ItemName i={i} extra={i.fulfilledBy === 'channel' ? `Shipped from ${name}’s warehouse, so its stock isn’t updated from here` : undefined} />
                <p className="text-xs text-muted-foreground sm:w-56">→ {i.productName ?? i.sku}</p>
                <Button size="sm" variant="ghost" className="h-8 self-start text-xs text-muted-foreground sm:self-auto" disabled={busy === i.id} onClick={() => void link(i, null)} aria-label={`Unlink ${i.title}`}>Unlink</Button>
              </li>
            ))}
          </ul>
          {linked.length > shown.length && <Button size="sm" variant="ghost" className="mt-2 text-xs" onClick={() => setAll(true)}>Show all {linked.length}</Button>}
        </section>
      )}

      {ignored.length > 0 && (
        <section aria-label="Ignored items">
          <h4 className="mb-2 text-xs font-semibold text-foreground">Ignored ({ignored.length})</h4>
          <ul className="divide-y divide-border rounded-lg border border-border">
            {ignored.map((i) => (
              <li key={i.id} className="flex items-center justify-between gap-2 p-3">
                <ItemName i={i} />
                <Button size="sm" variant="ghost" className="h-8 text-xs" disabled={busy === i.id} onClick={() => void link(i, null)}>Stop ignoring</Button>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  )
}

const ItemName = ({ i, extra }: { i: ChannelItem; extra?: string }) => (
  <div className="min-w-0 flex-1">
    <p className="truncate text-xs font-medium text-foreground">{i.title}</p>
    <p className="text-[11px] text-muted-foreground"><span className="font-mono">{i.outsideSku || 'no SKU'}</span>{extra && ` · ${extra}`}</p>
  </div>
)
