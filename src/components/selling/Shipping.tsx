/** The Shipping tab on the Selling page: the seller's own Shiprocket account, orders to send, booked parcels and their labels. */
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { Link } from 'react-router'
import { AlertTriangle, ExternalLink, Info, Loader2, Printer, Truck } from 'lucide-react'
import { toast } from 'sonner'
import { useApiQuery, useDataStore } from '@/store/DataStore'
import { useApp } from '@/store/AppContext'
import { api, ApiError } from '@/lib/api'
import { cx, formatDate, formatDateTime, formatNum, formatPaise } from '@/lib/format'
import {
  canShip, cheapest, parcelBody, parcelProblem, parcels, statusOf,
  type ApiCourierLive, type ApiParcel, type ApiQuote, type ApiRate, type ApiShipment, type ApiShipping, type ParcelForm,
} from '@/lib/shipping'
import { PanelError, StatusBadge } from '@/components/common'
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'

export interface ShippableOrder {
  id: string; parcelKey: string; channel: string; channelName: string; productName: string; quantity: number; grossAmount: number; status: string
  fulfilledBy: string; issue: string | null; confirmation: string | null; paymentMethod: 'cod' | 'prepaid' | null; customerCity: string | null; externalOrderId: string | null
}
const money = (p: number | null | undefined) => (p == null ? '—' : formatPaise(p, { decimals: p % 100 ? 2 : 0 }))
const message = (e: unknown) => (e instanceof ApiError ? e.message : 'Something went wrong. Try again.')
const days = (r: ApiRate) => (r.days == null ? 'no delivery estimate' : `about ${r.days} ${r.days === 1 ? 'day' : 'days'}`)

function useRefresh() {
  const store = useDataStore()
  return () => store.invalidate('orders', 'products', 'analytics', 'activity', 'approvals', 'wallet')
}

function Note({ tone = 'info', children }: { tone?: 'info' | 'warning'; children: ReactNode }) {
  const Icon = tone === 'warning' ? AlertTriangle : Info
  return (
    <div className={cx('flex items-start gap-2 rounded-lg border p-2.5 text-xs', tone === 'warning' ? 'border-warning/30 bg-warning/5' : 'border-border bg-secondary/30 text-muted-foreground')}>
      <Icon className={cx('mt-0.5 h-3.5 w-3.5 shrink-0', tone === 'warning' && 'text-warning')} aria-hidden />
      <div className="min-w-0">{children}</div>
    </div>
  )
}

const Problem = ({ children }: { children: ReactNode }) => <p role="alert" className="rounded-lg border border-danger/30 bg-danger/10 px-3 py-2 text-xs text-danger">{children}</p>

/* ------------------------------------------------------------------ the tab */

export function Shipping({ orders }: { orders: ShippableOrder[] }) {
  const { auth } = useApp()
  const store = useDataStore()
  const q = useApiQuery<ApiShipping>('/api/shipping', ['orders'])
  const data = q.data
  const [shipping, setShipping] = useState<string | null>(null)
  const [bulk, setBulk] = useState<string[] | null>(null)

  // A booking or cancellation can take a few tries. Look again until it is settled.
  const working = !!data?.shipments.some((s) => s.working)
  useEffect(() => {
    if (!working) return
    const t = setInterval(() => store.invalidate('orders'), 8000)
    return () => clearInterval(t)
  }, [working, store])

  if (q.error && !data) return <PanelError message={q.error.message} onRetry={q.reload} />
  if (!data) return <div className="flex justify-center py-12"><Loader2 className="h-5 w-5 animate-spin text-muted-foreground" aria-label="Loading" /></div>

  return (
    <div className="space-y-4">
      <p className="max-w-3xl text-xs leading-relaxed text-muted-foreground">
        Compare courier prices, book a pickup and print the label for orders you send yourself. Shiprocket charges your own account there, and nothing is booked until you confirm the price. Amazon, Flipkart and Meesho give you their own labels, so their orders aren’t listed here.
      </p>
      {data.account ? <Account data={data} /> : <Connect available={data.available} demo={auth.isDemo} />}
      {data.account?.status === 'active' && (
        <ToSend orders={orders} data={data} onShip={setShipping} onBulk={setBulk} />
      )}
      {(data.account || data.shipments.length > 0) && <Parcels data={data} />}
      {data.account?.status === 'active' && <RateCheck from={data.account.pickupPincode} />}
      {shipping && <ShipDialog orderId={shipping} onClose={() => setShipping(null)} />}
      {bulk && !shipping && <BulkDialog orderIds={bulk} budgetLeft={data.budgetLeft} onClose={() => setBulk(null)} onDetails={setShipping} />}
    </div>
  )
}

/* ------------------------------------------------------------------ the account */

function Connect({ available, demo, again }: { available: boolean; demo: boolean; again?: boolean }) {
  const refresh = useRefresh()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  if (demo || !available) {
    return (
      <Card className="card-surface"><CardContent className="space-y-1.5 p-4">
        <h3 className="text-sm font-semibold">Connect Shiprocket</h3>
        <p className="text-xs text-muted-foreground">{demo ? 'This is a demo, so no real courier can be booked. Create a free account to connect yours.' : 'Booking couriers isn’t open on this site yet. Until it is, book in your courier’s own app and mark the order as dispatched here.'}</p>
      </CardContent></Card>
    )
  }

  const go = async () => {
    setBusy(true)
    setError(null)
    try {
      await api('/api/shipping/account', { body: { email: email.trim(), password } })
      setPassword('')
      toast.success('Shiprocket connected')
      refresh()
    } catch (e) {
      setError(message(e))
    } finally {
      setBusy(false)
    }
  }

  const form = (
    <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); void go() }}>
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="space-y-1.5"><Label htmlFor="sr-email">API user’s email</Label><Input id="sr-email" type="email" autoComplete="off" value={email} onChange={(e) => setEmail(e.target.value)} required /></div>
        <div className="space-y-1.5"><Label htmlFor="sr-password">API user’s password</Label><Input id="sr-password" type="password" autoComplete="off" value={password} onChange={(e) => setPassword(e.target.value)} required /></div>
      </div>
      {error && <Problem>{error}</Problem>}
      <Button type="submit" size="sm" disabled={busy || !email.trim() || !password} className="btn-glow border-0 text-xs text-white">{busy && <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />} Connect Shiprocket</Button>
    </form>
  )
  if (again) return form
  return (
    <Card className="card-surface"><CardContent className="space-y-3 p-4">
      <div>
        <h3 className="text-sm font-semibold">Connect Shiprocket</h3>
        <p className="mt-1 text-xs text-muted-foreground">You need your own Shiprocket account with money in its wallet.</p>
      </div>
      <ol className="list-decimal space-y-1 pl-4 text-xs text-muted-foreground">
        <li>In Shiprocket, open <span className="font-medium text-foreground">Settings → Additional Settings → API Users</span> and create an API user.</li>
        <li>Give it these modules: <span className="font-medium text-foreground">Orders, Shipments, Courier and Settings</span>.</li>
        <li>Enter that user’s email and password here. Don’t use your main Shiprocket login.</li>
      </ol>
      {form}
      <p className="text-[11px] text-muted-foreground">EcomMind keeps this sign-in encrypted, never shows it again, and deletes it when you disconnect.</p>
    </CardContent></Card>
  )
}

function Account({ data }: { data: ApiShipping }) {
  const a = data.account!
  const { auth } = useApp()
  const refresh = useRefresh()
  const live = useApiQuery<ApiCourierLive>(a.status === 'active' ? '/api/shipping/account' : null, ['wallet'])
  const [busy, setBusy] = useState(false)
  const [leaving, setLeaving] = useState(false)
  const [replacing, setReplacing] = useState(false)

  const send = async (call: () => Promise<unknown>, done?: string) => {
    setBusy(true)
    try {
      await call()
      if (done) toast.success(done)
    } catch (e) {
      if (e instanceof ApiError && e.code === 'updates_in_use') setReplacing(true)
      else toast.error('That didn’t work', { description: message(e) })
    } finally {
      setBusy(false)
      refresh()
    }
  }
  const updates = (on: boolean, replace = false) => send(() => api('/api/shipping/account/updates', { method: 'PUT', body: { on, replace } }), on ? 'Live updates are on' : 'Live updates are off')
  const pickups = live.data?.pickups ?? []

  return (
    <Card className="card-surface"><CardContent className="space-y-3 p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <h3 className="text-sm font-semibold">Shiprocket</h3>
          <p className="truncate text-[11px] text-muted-foreground">{a.login}</p>
        </div>
        <StatusBadge label={a.status === 'active' ? 'Connected' : 'Sign in again'} tone={a.status === 'active' ? 'success' : 'warning'} />
      </div>
      {a.status === 'reconnect' ? (
        <>
          <Note tone="warning">{a.error ?? 'Shiprocket ended this sign-in.'} Until then, EcomMind can’t book couriers or follow your parcels.</Note>
          <Connect available demo={auth.isDemo} again />
        </>
      ) : (
        <div className="grid gap-4 sm:grid-cols-3">
          <div>
            <p className="text-[11px] text-muted-foreground">Shiprocket wallet</p>
            <p className="tabular mt-0.5 text-lg font-semibold">{live.data ? money(live.data.balance) : live.error ? '—' : <Loader2 className="h-4 w-4 animate-spin" aria-label="Loading" />}</p>
            <p className="text-[11px] text-muted-foreground">Add money in Shiprocket</p>
          </div>
          <div>
            <Label htmlFor="sr-pickup" className="text-[11px] font-normal text-muted-foreground">Pickup address</Label>
            {pickups.length > 0 ? (
              <Select value={a.pickupName ?? undefined} disabled={busy} onValueChange={(name) => void send(() => api('/api/shipping/account/pickup', { method: 'PUT', body: { name } }), 'Pickup address changed')}>
                <SelectTrigger id="sr-pickup" className="mt-1 h-9 w-full text-xs"><SelectValue placeholder="Choose one" /></SelectTrigger>
                <SelectContent>{pickups.map((p) => <SelectItem key={p.name} value={p.name} className="text-xs">{p.name} · {p.city} {p.pincode}</SelectItem>)}</SelectContent>
              </Select>
            ) : <p className="mt-1 text-xs">{live.data ? 'None yet. Add one in Shiprocket, then reload this page.' : a.pickupName ? `${a.pickupName} · ${a.pickupCity} ${a.pickupPincode}` : '—'}</p>}
          </div>
          <div>
            <p className="text-[11px] text-muted-foreground">Booked in the last 30 days</p>
            <p className="tabular mt-0.5 text-lg font-semibold">{money(data.totals.charged)}</p>
            <p className="text-[11px] text-muted-foreground">{formatNum(data.totals.parcels)} {data.totals.parcels === 1 ? 'parcel' : 'parcels'}</p>
          </div>
        </div>
      )}
      {live.error && <Note tone="warning">{live.error.message}</Note>}
      <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border pt-3">
        {data.canUpdate && a.status === 'active' ? (
          <label className="flex items-center gap-2.5 text-xs">
            <Switch checked={a.updates} disabled={busy} onCheckedChange={(on) => void updates(on)} />
            <span>Live updates <span className="text-muted-foreground">Shiprocket tells EcomMind when a parcel moves</span></span>
          </label>
        ) : <span />}
        <Button variant="ghost" size="sm" disabled={busy} onClick={() => setLeaving(true)} className="text-xs text-muted-foreground">Disconnect</Button>
      </div>
      <AlertDialog open={leaving} onOpenChange={setLeaving}>
        <AlertDialogContent>
          <AlertDialogHeader><AlertDialogTitle>Disconnect Shiprocket?</AlertDialogTitle><AlertDialogDescription>EcomMind deletes the sign-in and stops following your parcels. Couriers you already booked still come, and Shiprocket still charges for them.</AlertDialogDescription></AlertDialogHeader>
          <AlertDialogFooter><AlertDialogCancel>Keep it</AlertDialogCancel><AlertDialogAction onClick={() => void send(() => api('/api/shipping/account', { method: 'DELETE' }), 'Shiprocket disconnected')}>Disconnect</AlertDialogAction></AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
      <AlertDialog open={replacing} onOpenChange={setReplacing}>
        <AlertDialogContent>
          <AlertDialogHeader><AlertDialogTitle>Send updates here instead?</AlertDialogTitle><AlertDialogDescription>Your Shiprocket account already sends its updates to another app, and it has room for only one. If you continue, that app stops getting them.</AlertDialogDescription></AlertDialogHeader>
          <AlertDialogFooter><AlertDialogCancel>Leave it</AlertDialogCancel><AlertDialogAction onClick={() => void updates(true, true)}>Send them here</AlertDialogAction></AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </CardContent></Card>
  )
}

/* ------------------------------------------------------------------ orders to send */

function ToSend({ orders, data, onShip, onBulk }: { orders: ShippableOrder[]; data: ApiShipping; onShip: (id: string) => void; onBulk: (ids: string[]) => void }) {
  const [picked, setPicked] = useState<string[]>([])
  const byOrder = useMemo(() => new Map(data.shipments.filter((s) => s.state !== 'cancelled').flatMap((s) => s.orderIds.map((id) => [id, s] as const))), [data.shipments])
  const waiting = useMemo(() => parcels(orders.filter(canShip)).filter(({ rows }) => rows.every((r) => (byOrder.get(r.id)?.state ?? 'draft') === 'draft')), [orders, byOrder])
  const chosen = picked.filter((id) => waiting.some((w) => w.first.id === id)).slice(0, data.mostAtOnce)
  const toggle = (id: string) => setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id]))

  return (
    <Card className="card-surface"><CardContent className="space-y-3 p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-semibold">Orders to send <span className="font-normal text-muted-foreground">({formatNum(waiting.length)})</span></h3>
        {waiting.length > 1 && <Button size="sm" variant="outline" className="text-xs" disabled={chosen.length < 2} onClick={() => onBulk(chosen)}>{chosen.length < 2 ? 'Tick orders to book together' : `Compare prices for ${chosen.length}`}</Button>}
      </div>
      {waiting.length === 0 ? <p className="py-6 text-center text-xs text-muted-foreground">No orders are waiting to be sent. Shopify, Instagram and recorded orders show up here.</p> : (
        <ul className="divide-y divide-border">
          {waiting.map(({ first: o, rows }) => {
            const s = byOrder.get(o.id)
            return (
              <li key={o.id} className="flex flex-wrap items-center gap-x-3 gap-y-2 py-2.5">
                {waiting.length > 1 && <Checkbox checked={chosen.includes(o.id)} disabled={!chosen.includes(o.id) && chosen.length >= data.mostAtOnce} onCheckedChange={() => toggle(o.id)} aria-label={`Choose order ${o.externalOrderId ?? o.id}`} />}
                <div className="min-w-0 flex-1 basis-48">
                  <p className="truncate text-xs font-medium">{rows.map((r) => `${r.quantity} × ${r.productName}`).join(', ')}</p>
                  <p className="text-[11px] text-muted-foreground">
                    {o.externalOrderId ?? o.id} · {o.channelName}{o.customerCity ? ` · ${o.customerCity}` : ''} · {money(rows.reduce((t, r) => t + r.grossAmount, 0))}{o.paymentMethod ? ` ${o.paymentMethod === 'cod' ? 'COD' : 'prepaid'}` : ''}
                  </p>
                  {rows.some((r) => r.confirmation === 'needed') && <p className="text-[11px] font-medium text-warning">Waiting for the customer to confirm</p>}
                  {s?.error && <p className="text-[11px] text-warning">{s.error}</p>}
                </div>
                <Button size="sm" variant="outline" className="h-8 gap-1.5 text-xs" onClick={() => onShip(o.id)}><Truck className="h-3.5 w-3.5" aria-hidden /> Ship</Button>
              </li>
            )
          })}
        </ul>
      )}
    </CardContent></Card>
  )
}

/* ------------------------------------------------------------------ choosing a courier */

function Couriers({ name, rates, value, onChange }: { name: string; rates: ApiRate[]; value: number | null; onChange: (id: number) => void }) {
  const best = cheapest(rates)
  return (
    <div role="radiogroup" aria-label="Courier" className="max-h-72 space-y-1.5 overflow-y-auto pr-1">
      {[...rates].sort((a, b) => a.price - b.price).map((r) => (
        <label key={r.courierId} className={cx('flex cursor-pointer items-center gap-3 rounded-lg border px-3 py-2 text-xs', value === r.courierId ? 'border-brand bg-brand/10' : 'border-border hover:bg-secondary/40')}>
          <input type="radio" name={name} checked={value === r.courierId} onChange={() => onChange(r.courierId)} className="accent-brand" />
          <span className="min-w-0 flex-1">
            <span className="block font-medium">{r.name}</span>
            <span className="block text-[11px] text-muted-foreground">
              {days(r)}{r.by ? ` (${r.by})` : ''}{r.returnPrice ? ` · ${money(r.returnPrice)} more if it comes back` : ''}
            </span>
          </span>
          <span className="shrink-0 text-right">
            <span className="tabular block text-sm font-semibold">{money(r.price)}</span>
            {(r.courierId === best?.courierId || r.recommended) && <span className="block text-[10px] text-success">{r.courierId === best?.courierId ? 'Cheapest' : 'Shiprocket’s pick'}</span>}
          </span>
        </label>
      ))}
    </div>
  )
}

interface BookResult { shipments: ApiShipment[]; approval: { id: string; title: string } | null }

/** Say how a booking went, in the words of what really happened. */
function announce(r: BookResult) {
  if (r.approval) {
    toast.info('Waiting for your approval', { description: 'This is above your spending limit. Approve it in Agent Activity → Approvals to book.' })
    return
  }
  const done = r.shipments.filter((s) => s.state === 'booked'), failed = r.shipments.filter((s) => s.state === 'draft'), open = r.shipments.length - done.length - failed.length
  if (done.length) toast.success(done.length === 1 ? `${done[0].courier} booked` : `${done.length} couriers booked`, { description: `${done.length === 1 ? `Tracking number ${done[0].awb}. ` : ''}Shiprocket charged ${money(done.reduce((t, s) => t + (s.charge ?? 0), 0))}. Print the label under Parcels.` })
  if (failed.length) toast.error(failed.length === 1 ? 'Courier not booked' : `${failed.length} couriers not booked`, { description: failed[0].error ?? undefined })
  if (open) toast.info(open === 1 ? 'Still booking' : `${open} still booking`, { description: 'You can leave this page. The result shows under Parcels.' })
}

const EMPTY: ParcelForm = { name: '', phone: '', line1: '', line2: '', city: '', state: '', pincode: '', weight: '', length: '', width: '', height: '', payment: '', value: '', ewayBill: '', remember: true }
const text = (n: number | null) => (n == null ? '' : String(n))

export function ShipDialog({ orderId, onClose }: { orderId: string; onClose: () => void }) {
  const refresh = useRefresh()
  const [view, setView] = useState<ApiParcel | null>(null)
  const [form, setForm] = useState<ParcelForm>(EMPTY)
  const [quote, setQuote] = useState<ApiQuote | null>(null)
  const [courier, setCourier] = useState<number | null>(null)
  const [override, setOverride] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let gone = false
    api<ApiParcel>(`/api/shipping/orders/${encodeURIComponent(orderId)}`).then((p) => {
      if (gone) return
      setView(p)
      setForm({
        ...EMPTY, ...p.address, phone: '', weight: text(p.parcel.weightG), length: text(p.parcel.lengthCm), width: text(p.parcel.widthCm), height: text(p.parcel.heightCm),
        payment: p.payment ?? '', value: String(p.value / 100), ewayBill: p.ewayBill ?? '', remember: true,
      })
    }).catch((e) => { if (!gone) setError(message(e)) })
    return () => { gone = true }
  }, [orderId])

  const single = view?.items.length === 1 && view.items[0].quantity === 1
  const set = (k: keyof ParcelForm) => (e: { target: { value: string } }) => setForm((f) => ({ ...f, [k]: e.target.value }))
  const field = (k: Exclude<keyof ParcelForm, 'remember' | 'payment'>, label: string, more: React.ComponentProps<typeof Input> = {}, wide?: boolean) => (
    <div className={cx('space-y-1.5', wide && 'col-span-2')}>
      <Label htmlFor={`ship-${k}`} className="text-xs">{label}</Label>
      <Input id={`ship-${k}`} value={form[k]} onChange={set(k)} autoComplete="off" className="h-9 text-xs" {...more} />
    </div>
  )

  const compare = async () => {
    if (!view) return
    const problem = parcelProblem(form, !!view.address.phoneLast4, view.ewayFrom)
    if (problem) { setError(problem); return }
    setBusy(true)
    setError(null)
    try {
      const saved = await api<ApiParcel>(`/api/shipping/orders/${encodeURIComponent(orderId)}`, { method: 'PUT', body: parcelBody({ ...form, remember: form.remember && !!single }, view.ewayFrom) })
      setView(saved)
      setForm((f) => ({ ...f, phone: '' }))
      const { quotes: [q] } = await api<{ quotes: ApiQuote[] }>('/api/shipping/quotes', { body: { orderIds: [orderId] } })
      if (q.couriers.length === 0) setError(q.problem ?? 'No courier takes this parcel.')
      else { setQuote(q); setCourier(cheapest(q.couriers)!.courierId) }
    } catch (e) {
      setError(message(e))
    } finally {
      setBusy(false)
    }
  }

  const rate = quote?.couriers.find((r) => r.courierId === courier)
  const sent = useRef(false)  // two quick clicks can come before the button is disabled
  const book = async () => {
    if (!rate || sent.current) return
    sent.current = true
    setBusy(true)
    setError(null)
    try {
      announce(await api<BookResult>('/api/shipping/book', { body: { items: [{ orderId, courierId: rate.courierId, courierName: rate.name, price: rate.price, override }] } }))
      onClose()
    } catch (e) {
      setError(e instanceof ApiError && e.isNetwork ? 'The answer didn’t arrive. Look under Parcels before you book again.' : message(e))
    } finally {
      sent.current = false
      setBusy(false)
      refresh()
    }
  }

  const stopped = view?.blocked ?? (view?.shipment && view.shipment.state !== 'draft' ? 'This order already has a courier booking.' : null)
  return (
    <Dialog open onOpenChange={(o) => !o && !busy && onClose()}>
      <DialogContent className="max-h-[calc(100dvh-2rem)] overflow-y-auto border-border bg-popover sm:max-w-lg">
        <DialogHeader>
          <DialogTitle className="text-base">{quote ? 'Choose a courier' : 'Ship this order'}</DialogTitle>
          <DialogDescription className="text-xs">{view ? `${view.externalOrderId ?? view.orderId} · ${view.items.map((i) => `${i.quantity} × ${i.name}`).join(', ')}` : 'Loading the order…'}</DialogDescription>
        </DialogHeader>
        {!view && !error && <div className="flex justify-center py-8"><Loader2 className="h-5 w-5 animate-spin text-muted-foreground" aria-label="Loading" /></div>}
        {view && stopped && <Note>{stopped}</Note>}
        {view && !stopped && !quote && (
          <form id="ship-details" className="space-y-4" onSubmit={(e) => { e.preventDefault(); void compare() }}>
            <fieldset className="grid grid-cols-2 gap-3">
              <legend className="mb-2 text-xs font-semibold">Deliver to</legend>
              {field('name', 'Customer’s name', { maxLength: 60 })}
              {field('phone', 'Mobile number', { type: 'tel', maxLength: 20, placeholder: view.address.phoneLast4 ? `Saved, ends in ${view.address.phoneLast4}` : '10 digits' })}
              {field('line1', 'House number and street', { maxLength: 120 }, true)}
              {field('line2', 'Area or landmark (optional)', { maxLength: 60 }, true)}
              {field('city', 'City', { maxLength: 30 })}
              {field('state', 'State', { maxLength: 40 })}
              {field('pincode', 'Pincode', { inputMode: 'numeric', maxLength: 6 })}
            </fieldset>
            <fieldset className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              <legend className="mb-2 text-xs font-semibold">Packed parcel</legend>
              {field('weight', 'Weight (g)', { inputMode: 'numeric', maxLength: 6 })}
              {field('length', 'Length (cm)', { inputMode: 'numeric', maxLength: 3 })}
              {field('width', 'Width (cm)', { inputMode: 'numeric', maxLength: 3 })}
              {field('height', 'Height (cm)', { inputMode: 'numeric', maxLength: 3 })}
              <p className="col-span-full text-[11px] text-muted-foreground">Measure it packed. If the courier finds it bigger or heavier, Shiprocket charges you more.</p>
              {single && (
                <label className="col-span-full flex items-center gap-2 text-xs"><Checkbox checked={form.remember} onCheckedChange={(v) => setForm((f) => ({ ...f, remember: v === true }))} /> Remember this size for {view.items[0].name}</label>
              )}
            </fieldset>
            <fieldset className="grid grid-cols-2 gap-3">
              <legend className="mb-2 text-xs font-semibold">Payment</legend>
              <div className="space-y-1.5">
                <Label htmlFor="ship-payment" className="text-xs">How the customer pays</Label>
                <Select value={form.payment} onValueChange={(v) => setForm((f) => ({ ...f, payment: v as ParcelForm['payment'] }))}>
                  <SelectTrigger id="ship-payment" className="h-9 w-full text-xs"><SelectValue placeholder="Choose" /></SelectTrigger>
                  <SelectContent><SelectItem value="prepaid" className="text-xs">Already paid</SelectItem><SelectItem value="cod" className="text-xs">Cash on delivery</SelectItem></SelectContent>
                </Select>
              </div>
              {field('value', form.payment === 'cod' ? 'Cash to collect (₹)' : 'Value of the goods (₹)', { type: 'number', min: 1, step: '0.01' })}
              {form.payment === 'cod' && <p className="col-span-2 text-[11px] text-muted-foreground">Check this amount. The courier collects exactly this from the customer.</p>}
              {Number(form.value) * 100 >= view.ewayFrom && (
                <>
                  {field('ewayBill', 'E-way bill number', { inputMode: 'numeric', maxLength: 14 }, true)}
                  <p className="col-span-2 text-[11px] text-muted-foreground">Goods worth ₹50,000 or more need one. Make it on the <a href="https://ewaybillgst.gov.in" target="_blank" rel="noreferrer" className="font-medium text-brand-soft hover:underline">official e-way bill portal</a>. EcomMind doesn’t file it for you.</p>
                </>
              )}
            </fieldset>
            <p className="text-[11px] text-muted-foreground">The name, address and number are kept encrypted until the courier is booked, then deleted from EcomMind. Shiprocket keeps them for the delivery.</p>
          </form>
        )}
        {quote && (
          <div className="space-y-3">
            <Couriers name="ship-courier" rates={quote.couriers} value={courier} onChange={setCourier} />
            <p className="text-[11px] text-muted-foreground">Live prices from Shiprocket for {form.city}, {form.pincode}. Delivery times are the couriers’ own estimates.</p>
            {quote.waitingForCustomer && (
              <Note tone="warning">
                <p>The customer hasn’t confirmed this cash order yet.</p>
                <label className="mt-2 flex items-center gap-2"><Checkbox checked={override} onCheckedChange={(v) => setOverride(v === true)} /> Send it anyway</label>
              </Note>
            )}
          </div>
        )}
        {error && <Problem>{error}</Problem>}
        <DialogFooter className="gap-2">
          <Button variant="outline" size="sm" disabled={busy} onClick={() => (quote ? (setQuote(null), setError(null)) : onClose())}>{quote ? 'Back' : stopped ? 'Close' : 'Cancel'}</Button>
          {view && !stopped && !quote && <Button type="submit" form="ship-details" size="sm" disabled={busy} className="btn-glow border-0 text-white">{busy && <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />} Compare prices</Button>}
          {quote && rate && <Button size="sm" disabled={busy || (quote.waitingForCustomer && !override)} onClick={() => void book()} className="btn-glow border-0 text-white">{busy && <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />} {busy ? 'Booking…' : `Book for ${money(rate.price)}`}</Button>}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function BulkDialog({ orderIds, budgetLeft, onClose, onDetails }: { orderIds: string[]; budgetLeft: number; onClose: () => void; onDetails: (id: string) => void }) {
  const refresh = useRefresh()
  const [quotes, setQuotes] = useState<ApiQuote[] | null>(null)
  const [choice, setChoice] = useState<Record<string, number>>({})
  const [override, setOverride] = useState<string[]>([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let gone = false
    api<{ quotes: ApiQuote[] }>('/api/shipping/quotes', { body: { orderIds } }).then((r) => {
      if (gone) return
      setQuotes(r.quotes)
      setChoice(Object.fromEntries(r.quotes.flatMap((q) => { const best = cheapest(q.couriers); return best ? [[q.orderId, best.courierId]] : [] })))
    }).catch((e) => { if (!gone) setError(message(e)) })
    return () => { gone = true }
  }, [orderIds])

  const lines = (quotes ?? []).map((q) => ({ q, rate: q.couriers.find((r) => r.courierId === choice[q.orderId]) }))
  const going = lines.filter(({ q, rate }) => rate && (!q.waitingForCustomer || override.includes(q.orderId)))
  const total = going.reduce((t, { rate }) => t + rate!.price, 0)

  const sent = useRef(false)
  const book = async () => {
    if (sent.current) return
    sent.current = true
    setBusy(true)
    setError(null)
    try {
      announce(await api<BookResult>('/api/shipping/book', { body: { items: going.map(({ q, rate }) => ({ orderId: q.orderId, courierId: rate!.courierId, courierName: rate!.name, price: rate!.price, override: override.includes(q.orderId) })) } }))
      onClose()
    } catch (e) {
      setError(e instanceof ApiError && e.isNetwork ? 'The answer didn’t arrive. Look under Parcels before you book again.' : message(e))
    } finally {
      sent.current = false
      setBusy(false)
      refresh()
    }
  }

  return (
    <Dialog open onOpenChange={(o) => !o && !busy && onClose()}>
      <DialogContent className="max-h-[calc(100dvh-2rem)] overflow-y-auto border-border bg-popover sm:max-w-xl">
        <DialogHeader>
          <DialogTitle className="text-base">Book {orderIds.length} orders together</DialogTitle>
          <DialogDescription className="text-xs">Live prices from Shiprocket, with the cheapest courier chosen for each. Change any of them before you book.</DialogDescription>
        </DialogHeader>
        {!quotes && !error && <div className="flex items-center justify-center gap-2 py-8 text-xs text-muted-foreground"><Loader2 className="h-4 w-4 animate-spin" aria-hidden /> Asking for prices…</div>}
        {quotes && (
          <ul className="divide-y divide-border">
            {lines.map(({ q, rate }) => (
              <li key={q.orderId} className="space-y-2 py-3">
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0"><p className="truncate text-xs font-medium">{q.productName}</p><p className="text-[11px] text-muted-foreground">{q.orderId}{q.city ? ` · ${q.city}` : ''}{q.pincode ? ` ${q.pincode}` : ''}</p></div>
                  {rate && <p className="tabular shrink-0 text-sm font-semibold">{money(rate.price)}</p>}
                </div>
                {q.couriers.length > 0 ? (
                  <Select value={String(choice[q.orderId])} onValueChange={(v) => setChoice((c) => ({ ...c, [q.orderId]: Number(v) }))}>
                    <SelectTrigger className="h-9 w-full text-xs" aria-label={`Courier for ${q.orderId}`}><SelectValue /></SelectTrigger>
                    <SelectContent>{[...q.couriers].sort((a, b) => a.price - b.price).map((r) => <SelectItem key={r.courierId} value={String(r.courierId)} className="text-xs">{r.name} · {money(r.price)} · {days(r)}</SelectItem>)}</SelectContent>
                  </Select>
                ) : (
                  <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-warning"><span>{q.problem} It won’t be booked.</span>{q.code === 'details' && <Button size="sm" variant="outline" className="h-7 text-[11px]" onClick={() => onDetails(q.orderId)}>Add details</Button>}</div>
                )}
                {q.waitingForCustomer && q.couriers.length > 0 && (
                  <label className="flex items-center gap-2 text-xs text-warning"><Checkbox checked={override.includes(q.orderId)} onCheckedChange={(v) => setOverride((o) => (v === true ? [...o, q.orderId] : o.filter((x) => x !== q.orderId)))} /> Not confirmed by the customer. Send it anyway</label>
                )}
              </li>
            ))}
          </ul>
        )}
        {quotes && (
          <div className="rounded-lg border border-border bg-secondary/30 p-3">
            <p className="flex items-center justify-between text-sm font-semibold"><span>Total for {going.length} {going.length === 1 ? 'parcel' : 'parcels'}</span><span className="tabular">{money(total)}</span></p>
            {total > budgetLeft && <p className="mt-1 text-[11px] text-warning">Above the {money(budgetLeft)} left of today’s spending limit, so this may need your approval first.</p>}
          </div>
        )}
        {error && <Problem>{error}</Problem>}
        <DialogFooter className="gap-2">
          <Button variant="outline" size="sm" disabled={busy} onClick={onClose}>Cancel</Button>
          <Button size="sm" disabled={busy || going.length === 0} onClick={() => void book()} className="btn-glow border-0 text-white">{busy && <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />} {busy ? 'Booking…' : `Book ${going.length} for ${money(total)}`}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

/* ------------------------------------------------------------------ booked parcels */

function Parcels({ data }: { data: ApiShipping }) {
  const refresh = useRefresh()
  const [picked, setPicked] = useState<string[]>([])
  const [busy, setBusy] = useState<string | null>(null)
  const [cancelling, setCancelling] = useState<ApiShipment | null>(null)
  const [labels, setLabels] = useState<{ url: string; missing: string[]; count: number } | null>(null)
  const [all, setAll] = useState(false)
  const on = data.account?.status === 'active'
  const rows = data.shipments.filter((s) => s.state !== 'draft')
  const printable = rows.filter((s) => s.state === 'booked' && !s.closed)
  const chosen = picked.filter((id) => printable.some((s) => s.id === id))
  const shown = all ? rows : rows.slice(0, 20)

  const act = async (s: ApiShipment, action: 'cancel' | 'check' | 'pickup') => {
    setBusy(s.id)
    try {
      const { shipment: n } = await api<{ shipment: ApiShipment }>(`/api/shipping/parcels/${s.id}/${action}`, { method: 'POST' })
      if (n.error) toast.warning('Look at this parcel', { description: n.error })
      else if (action === 'cancel') toast.success(n.state === 'cancelled' ? 'Courier cancelled' : 'Asked Shiprocket to cancel', { description: s.awb ? 'Shiprocket puts the charge back into your wallet there.' : undefined })
      else toast.success(action === 'pickup' ? 'Pickup arranged' : 'Checked')
    } catch (e) {
      toast.error('That didn’t work', { description: message(e) })
    } finally {
      setBusy(null)
      refresh()
    }
  }
  const print = async (ids: string[]) => {
    setBusy('labels')
    try {
      setLabels({ ...(await api<{ url: string; missing: string[] }>('/api/shipping/labels', { body: { ids } })), count: ids.length })
    } catch (e) {
      toast.error('Labels not ready', { description: message(e) })
    } finally {
      setBusy(null)
    }
  }

  return (
    <Card className="card-surface"><CardContent className="space-y-3 p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-semibold">Parcels</h3>
        {on && printable.length > 1 && <Button size="sm" variant="outline" className="gap-1.5 text-xs" disabled={!chosen.length || !!busy} onClick={() => void print(chosen)}><Printer className="h-3.5 w-3.5" aria-hidden /> {chosen.length ? `Print ${chosen.length} ${chosen.length === 1 ? 'label' : 'labels'}` : 'Tick parcels to print together'}</Button>}
      </div>
      {rows.length === 0 ? <p className="py-6 text-center text-xs text-muted-foreground">Parcels show up here once you book a courier.</p> : (
        <ul className="divide-y divide-border">
          {shown.map((s) => {
            const st = statusOf(s)
            const live = s.state === 'booked' && !s.closed
            return (
              <li key={s.id} className={cx('flex flex-wrap items-start gap-x-3 gap-y-2 py-3', s.state === 'cancelled' && 'opacity-60')}>
                {on && printable.length > 1 && <Checkbox className="mt-0.5" disabled={!live} checked={chosen.includes(s.id)} onCheckedChange={() => setPicked((p) => (p.includes(s.id) ? p.filter((x) => x !== s.id) : [...p, s.id]))} aria-label={`Choose the parcel for order ${s.orderId}`} />}
                <div className="min-w-0 flex-1 basis-56 space-y-0.5">
                  <p className="flex flex-wrap items-center gap-2 text-xs font-medium">{s.orderId}<StatusBadge label={st.text} tone={st.tone} /></p>
                  <p className="text-[11px] text-muted-foreground">
                    {[s.courier, s.awb && `tracking ${s.awb}`, s.city, s.payment === 'cod' && `collect ${money(s.value)}`].filter(Boolean).join(' · ')}
                  </p>
                  <p className="text-[11px] text-muted-foreground">
                    {s.charge != null && s.state === 'booked' ? `Charged ${money(s.charge)}` : s.price != null && s.state !== 'cancelled' ? `Agreed ${money(s.price)}` : ''}
                    {live && s.pickup === 'asked' && s.stage === 'waiting' && ` · pickup asked${s.pickupOn ? ` for ${formatDate(s.pickupOn)}` : ''}`}
                    {live && s.checkedAt && ` · checked ${formatDateTime(s.checkedAt)}`}
                  </p>
                  {s.error && <p className="text-[11px] text-warning">{s.error}</p>}
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  {(busy === s.id || s.working) && <Loader2 className="h-3.5 w-3.5 animate-spin text-muted-foreground" aria-label="Working" />}
                  {s.state === 'approval' && <Button asChild size="sm" variant="outline" className="h-7 text-[11px]"><Link to="/activity?tab=approvals">Open approvals</Link></Button>}
                  {s.trackUrl && <Button asChild size="sm" variant="ghost" className="h-7 gap-1 text-[11px]"><a href={s.trackUrl} target="_blank" rel="noreferrer">Track <ExternalLink className="h-3 w-3" aria-hidden /></a></Button>}
                  {on && live && s.pickup === 'failed' && <Button size="sm" variant="outline" className="h-7 text-[11px]" disabled={!!busy} onClick={() => void act(s, 'pickup')}>Arrange pickup</Button>}
                  {on && s.state === 'booking' && !s.working && <Button size="sm" variant="outline" className="h-7 text-[11px]" disabled={!!busy} onClick={() => void act(s, 'check')}>Check again</Button>}
                  {on && live && <Button size="sm" variant="outline" className="h-7 gap-1 text-[11px]" disabled={!!busy} onClick={() => void print([s.id])}><Printer className="h-3 w-3" aria-hidden /> Label</Button>}
                  {on && s.canCancel && <Button size="sm" variant="ghost" className="h-7 text-[11px] text-muted-foreground" disabled={!!busy} onClick={() => setCancelling(s)}>Cancel</Button>}
                </div>
              </li>
            )
          })}
        </ul>
      )}
      {rows.length > 20 && !all && <Button variant="ghost" size="sm" className="text-xs" onClick={() => setAll(true)}>Show all {rows.length}</Button>}
      <p className="text-[11px] text-muted-foreground">A failed delivery or a parcel that comes back also shows in <Link to="/cod" className="font-medium text-brand-soft hover:underline">COD &amp; Returns</Link>. Once a courier is booked, your profit uses the real charge instead of the shipping estimate.</p>

      <AlertDialog open={!!cancelling} onOpenChange={(o) => !o && setCancelling(null)}>
        <AlertDialogContent>
          <AlertDialogHeader><AlertDialogTitle>Cancel this courier?</AlertDialogTitle><AlertDialogDescription>{cancelling?.awb ? `${cancelling.courier} won’t collect order ${cancelling.orderId}. Don’t use a label you already printed. The order itself stays open.` : `Nothing has been booked for order ${cancelling?.orderId} yet. The order itself stays open.`}</AlertDialogDescription></AlertDialogHeader>
          <AlertDialogFooter><AlertDialogCancel>Keep it</AlertDialogCancel><AlertDialogAction onClick={() => { if (cancelling) void act(cancelling, 'cancel') }}>Cancel courier</AlertDialogAction></AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
      <Dialog open={!!labels} onOpenChange={(o) => !o && setLabels(null)}>
        <DialogContent className="border-border bg-popover sm:max-w-sm">
          <DialogHeader><DialogTitle className="text-base">{labels && labels.count - labels.missing.length === 1 ? 'Your label is ready' : 'Your labels are ready'}</DialogTitle><DialogDescription className="text-xs">Opens as a PDF from Shiprocket. Print it and stick each label on its parcel.</DialogDescription></DialogHeader>
          {!!labels?.missing.length && <Note tone="warning">No label yet for {labels.missing.join(', ')}. Try again in a few minutes.</Note>}
          <DialogFooter><Button asChild size="sm" className="btn-glow border-0 text-white"><a href={labels?.url} target="_blank" rel="noreferrer"><Printer className="h-3.5 w-3.5" aria-hidden /> Open the PDF</a></Button></DialogFooter>
        </DialogContent>
      </Dialog>
    </CardContent></Card>
  )
}

/* ------------------------------------------------------------------ a quick price check */

function RateCheck({ from }: { from: string | null }) {
  const [draft, setDraft] = useState({ pincode: '', weight: '500', cod: false, value: '500' })
  const [rates, setRates] = useState<ApiRate[] | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const ok = /^[1-9]\d{5}$/.test(draft.pincode) && /^\d+$/.test(draft.weight) && Number(draft.weight) > 0 && Number(draft.value) >= 1

  const go = async () => {
    setBusy(true)
    setError(null)
    setRates(null)
    try {
      setRates((await api<{ couriers: ApiRate[] }>('/api/shipping/rates', { query: { pincode: draft.pincode, weightG: draft.weight, cod: draft.cod, value: Math.round(Number(draft.value) * 100) } })).couriers)
    } catch (e) {
      setError(message(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <Card className="card-surface"><CardContent className="space-y-3 p-4">
      <div><h3 className="text-sm font-semibold">Check a price</h3><p className="mt-1 text-xs text-muted-foreground">Live Shiprocket prices{from ? ` from your pickup pincode ${from}` : ''}. This books nothing.</p></div>
      <form className="grid grid-cols-2 items-end gap-3 sm:grid-cols-5" onSubmit={(e) => { e.preventDefault(); void go() }}>
        <div className="space-y-1.5"><Label htmlFor="rate-pin" className="text-xs">To pincode</Label><Input id="rate-pin" inputMode="numeric" maxLength={6} value={draft.pincode} onChange={(e) => setDraft({ ...draft, pincode: e.target.value })} className="h-9 text-xs" /></div>
        <div className="space-y-1.5"><Label htmlFor="rate-g" className="text-xs">Weight (g)</Label><Input id="rate-g" inputMode="numeric" maxLength={6} value={draft.weight} onChange={(e) => setDraft({ ...draft, weight: e.target.value })} className="h-9 text-xs" /></div>
        <div className="space-y-1.5"><Label htmlFor="rate-value" className="text-xs">Order value (₹)</Label><Input id="rate-value" type="number" min={1} value={draft.value} onChange={(e) => setDraft({ ...draft, value: e.target.value })} className="h-9 text-xs" /></div>
        <label className="flex h-9 items-center gap-2 text-xs"><Checkbox checked={draft.cod} onCheckedChange={(v) => setDraft({ ...draft, cod: v === true })} /> Cash on delivery</label>
        <Button type="submit" size="sm" variant="outline" disabled={!ok || busy} className="h-9 text-xs">{busy && <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />} Check</Button>
      </form>
      {error && <Problem>{error}</Problem>}
      {rates && (rates.length === 0 ? <p className="text-xs text-muted-foreground">No courier delivers there.</p> : (
        <ul className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
          {[...rates].sort((a, b) => a.price - b.price).slice(0, 9).map((r) => <li key={r.courierId} className="flex items-center justify-between gap-3 rounded-lg border border-border px-3 py-2 text-xs"><span className="min-w-0"><span className="block truncate font-medium">{r.name}</span><span className="text-[11px] text-muted-foreground">{days(r)}</span></span><span className="tabular font-semibold">{money(r.price)}</span></li>)}
        </ul>
      ))}
    </CardContent></Card>
  )
}
