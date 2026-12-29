import { useState } from 'react'
import { Copy, Loader2, MessageCircle, Send } from 'lucide-react'
import { toast } from 'sonner'
import { api, ApiError, type ApiAsk, type ApiWhatsApp } from '@/lib/api'
import { cx, formatDateTime, formatPaise } from '@/lib/format'
import { useDataStore } from '@/store/DataStore'
import { StatusBadge } from '@/components/common'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'

const money = (p: number) => formatPaise(p, { decimals: p % 100 ? 2 : 0 })
const hour = (h: number) => `${h % 12 || 12} ${h < 12 ? 'am' : 'pm'}`
const failed = (e: unknown) => toast.error('That didn’t go through', { description: e instanceof ApiError ? e.message : 'Try again.' })

/** Where the WhatsApp question for one order stands. */
export function AskStatus({ ask, className }: { ask: ApiAsk | null; className?: string }) {
  if (!ask) return null
  const to = ask.last4 ? ` to the number ending ${ask.last4}` : ''
  const [label, tone, text] = ({
    looking: ['WhatsApp: checking', 'neutral', 'Reading from the store whether this customer agreed to messages.'],
    waiting: ['WhatsApp: queued', 'info', ask.nextAt ? `The question goes${to} on ${formatDateTime(ask.nextAt)} or soon after.` : `The question goes${to} soon.`],
    asked: ['WhatsApp: asked', 'info', `Sent${to}${ask.askedAt ? ` on ${formatDateTime(ask.askedAt)}` : ''}. One reminder follows if there is no answer in 12 hours.`],
    reminded: ['WhatsApp: reminded', 'info', `Reminder sent${to}. The order comes back to you if there is still no answer.`],
    confirmed: ['Confirmed on WhatsApp', 'success', ask.answeredAt ? `The customer confirmed on ${formatDateTime(ask.answeredAt)}.` : 'The customer confirmed.'],
    cancel_asked: ['Customer wants to cancel', 'danger', 'They chose Cancel on WhatsApp. Cancel the order, or call them first if you want to check.'],
    cancelled: ['Cancelled by the customer', 'neutral', 'They chose Cancel on WhatsApp.'],
    back: ['Yours to confirm', 'warning', `${ask.why ?? ''} Call the customer or cancel the order.`.trim()],
    closed: null,
  } as const)[ask.state] ?? []
  if (!label) return null
  return <div className={cx('flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground', className)}><StatusBadge label={label} tone={tone} /><span>{text}</span></div>
}

type Form = { enabled: boolean; language: 'en' | 'hi'; autoCancel: boolean; sendFrom: number; sendTo: number; daily: string; monthly: string }
const toForm = (w: ApiWhatsApp): Form => ({ enabled: w.enabled, language: w.language, autoCancel: w.autoCancel, sendFrom: w.sendFrom, sendTo: w.sendTo, daily: String(w.dailyLimit), monthly: String(w.monthlyLimit / 100) })

export function WhatsAppSettings({ data: w }: { data: ApiWhatsApp }) {
  const store = useDataStore()
  const [draft, setDraft] = useState<Form | null>(null)
  const [phone, setPhone] = useState('')
  const [busy, setBusy] = useState<'save' | 'test' | null>(null)
  const f = draft ?? toForm(w)
  const set = (change: Partial<Form>) => setDraft({ ...f, ...change })
  const daily = Number(f.daily), monthly = Math.round(Number(f.monthly) * 100)
  const problem = !(Number.isInteger(daily) && daily >= 1 && daily <= w.bounds.daily) ? `Choose 1 to ${w.bounds.daily} messages a day.`
    : !(monthly >= 100 && monthly <= w.bounds.monthly) ? `Choose a monthly limit from ₹1 to ${money(w.bounds.monthly)}.`
      : f.sendTo <= f.sendFrom ? 'The end must be later than the start.' : null
  const dirty = JSON.stringify(f) !== JSON.stringify(toForm(w))
  const text = w.preview[f.language]
  const snippet = '<label><input type="checkbox" name="attributes[WhatsApp order updates]" value="Yes"> {{ shop.name }} may message me on WhatsApp about this order</label>'

  const act = async (what: 'save' | 'test', done: string, fn: () => Promise<unknown>) => {
    setBusy(what)
    try {
      await fn()
      if (what === 'save') setDraft(null)
      toast.success(done)
    } catch (e) {
      failed(e)
    } finally {
      store.invalidate('orders', 'activity')
      setBusy(null)
    }
  }
  const hours = (from: number, to: number) => Array.from({ length: to - from + 1 }, (_, i) => from + i)
  const hourSelect = (id: string, label: string, value: number, options: number[], onChange: (h: number) => void) => (
    <div className="space-y-1.5"><Label htmlFor={id}>{label}</Label>
      <Select value={String(value)} onValueChange={(v) => onChange(Number(v))}>
        <SelectTrigger id={id} className="w-full"><SelectValue /></SelectTrigger>
        <SelectContent>{options.map((h) => <SelectItem key={h} value={String(h)}>{hour(h)}</SelectItem>)}</SelectContent>
      </Select>
    </div>
  )
  const toggle = (label: string, desc: string, checked: boolean, onChange: (v: boolean) => void, disabled = false) => (
    <div className="flex items-start justify-between gap-3">
      <div><p className="text-sm font-medium">{label}</p><p className="text-xs text-muted-foreground">{desc}</p></div>
      <Switch checked={checked} onCheckedChange={onChange} disabled={disabled} aria-label={label} />
    </div>
  )

  return (
    <Card className="card-surface">
      <CardContent className="space-y-4 p-5">
        <div className="flex items-center gap-2 text-[15px] font-semibold"><MessageCircle className="h-4 w-4 text-brand-soft" aria-hidden /> Ask on WhatsApp</div>
        {!w.openToAll && <p className="rounded-lg border border-warning/40 bg-warning/8 px-3 py-2 text-xs">Only you, the site owner, can see this. Sellers can’t use it until you open it to them.</p>}
        {w.paused && w.enabled && <p className="rounded-lg border border-warning/40 bg-warning/8 px-3 py-2 text-xs">Agents are paused, so no messages are being sent.</p>}
        {toggle('Ask customers to confirm', 'Only risky cash orders, and only customers who agreed to WhatsApp messages. Messages come from EcomMind’s number and name your shop.', f.enabled, (enabled) => set({ enabled }), !w.available && !f.enabled)}
        {toggle('Cancel automatically when they choose Cancel', 'Otherwise each cancellation waits for your approval. No answer never cancels an order, and orders on a connected store are always cancelled there by you.', f.autoCancel, (autoCancel) => set({ autoCancel }))}
        <div className="grid grid-cols-2 gap-2">
          {hourSelect('wa-from', 'Send from', f.sendFrom, hours(w.bounds.from, w.bounds.to - 1), (sendFrom) => set({ sendFrom }))}
          {hourSelect('wa-to', 'Until', f.sendTo, hours(w.bounds.from + 1, w.bounds.to), (sendTo) => set({ sendTo }))}
          <div className="space-y-1.5"><Label htmlFor="wa-daily">Messages a day</Label><Input id="wa-daily" type="number" min={1} max={w.bounds.daily} step={1} value={f.daily} onChange={(e) => set({ daily: e.target.value })} /></div>
          <div className="space-y-1.5"><Label htmlFor="wa-monthly">Cost a month (₹)</Label><Input id="wa-monthly" type="number" min={1} max={w.bounds.monthly / 100} step="any" value={f.monthly} onChange={(e) => set({ monthly: e.target.value })} /></div>
        </div>
        {problem && <p role="alert" className="text-xs text-danger">{problem}</p>}
        <p className="text-xs text-muted-foreground">Used so far: {w.used.today} today, {w.used.month} this month, about {money(w.used.monthCost)}. When a limit is reached, orders come back to you to confirm.</p>
        <div className="space-y-1.5"><Label htmlFor="wa-lang">Message language</Label>
          <Select value={f.language} onValueChange={(v) => set({ language: v as 'en' | 'hi' })}>
            <SelectTrigger id="wa-lang" className="w-full"><SelectValue /></SelectTrigger>
            <SelectContent><SelectItem value="en">English</SelectItem><SelectItem value="hi">हिन्दी (Hindi)</SelectItem></SelectContent>
          </Select>
        </div>
        <figure className="rounded-xl border border-border bg-secondary/30 p-3">
          <figcaption className="mb-1.5 text-[11px] text-muted-foreground">Example message</figcaption>
          <div lang={f.language}>
            <p className="text-sm">{text.body}</p>
            <p className="mt-1 text-[11px] text-muted-foreground">{text.footer}</p>
            <div className="mt-2 grid grid-cols-2 gap-2 text-center text-xs font-medium"><span className="rounded-lg border border-border py-1.5">{text.confirm}</span><span className="rounded-lg border border-border py-1.5">{text.cancel}</span></div>
          </div>
        </figure>
        <Button size="sm" className="btn-glow border-0 text-white" disabled={!dirty || !!problem || !!busy} onClick={() => act('save', 'WhatsApp settings saved', () => api('/api/cod/whatsapp', { method: 'PUT', body: { enabled: f.enabled, language: f.language, autoCancel: f.autoCancel, sendFrom: f.sendFrom, sendTo: f.sendTo, dailyLimit: daily, monthlyLimit: monthly } }))}>
          {busy === 'save' && <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />} Save
        </Button>

        {w.available && (
          <form className="space-y-1.5 border-t border-border pt-4" onSubmit={(e) => { e.preventDefault(); void act('test', 'Test message sent', () => api('/api/cod/whatsapp/test', { method: 'POST', body: { phone } })) }}>
            <Label htmlFor="wa-test">Send a test to your own number</Label>
            <div className="flex gap-2">
              <Input id="wa-test" type="tel" autoComplete="tel" maxLength={20} placeholder="10-digit mobile number" value={phone} onChange={(e) => setPhone(e.target.value)} />
              <Button type="submit" variant="outline" disabled={!!busy || !phone.trim() || dirty}>{busy === 'test' ? <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden /> : <Send className="h-3.5 w-3.5" aria-hidden />} Send</Button>
            </div>
            <p className="text-xs text-muted-foreground">{dirty ? 'Save your changes first. ' : ''}The number isn’t kept. A test counts towards your limits.</p>
            {w.test && <p className="text-xs">Last test, {formatDateTime(w.test.at)}: {w.test.status === 'sending' ? 'sent, waiting for WhatsApp' : w.test.status}{w.test.answer ? `. You chose ${w.test.answer === 'confirm' ? 'Confirm' : 'Cancel'}` : ''}.</p>}
          </form>
        )}

        <div className="space-y-2 border-t border-border pt-4 text-xs text-muted-foreground">
          <p className="text-sm font-medium text-foreground">Getting the customer’s agreement</p>
          <p>When you record an order in Selling, add the number and say where the customer agreed. {w.notOurs.slice(0, -1).join(', ')} and {w.notOurs.at(-1)} customers are never messaged, because those marketplaces control buyer contact.</p>
          {w.shopifyConnected && (w.shopifyReady ? (
            <>
              <p>For Shopify, add this tick box to your cart page. Without a tick, no message is sent.</p>
              <div className="flex items-start gap-2 rounded-lg border border-border bg-secondary/30 p-2">
                <code className="min-w-0 flex-1 break-words font-mono text-[11px] text-foreground">{snippet}</code>
                <Button type="button" size="icon" variant="ghost" aria-label="Copy the tick box code" onClick={() => navigator.clipboard.writeText(snippet).then(() => toast.success('Copied'), () => toast.error('Couldn’t copy. Select the text instead.'))}><Copy className="h-4 w-4" aria-hidden /></Button>
              </div>
            </>
          ) : <p>Shopify orders aren’t included yet: Shopify must first approve EcomMind to read phone numbers.</p>)}
        </div>
      </CardContent>
    </Card>
  )
}

export function WhatsAppResults({ data: w }: { data: ApiWhatsApp }) {
  const r = w.results, c = w.compare
  const cells: [string, string | number][] = [['Messages sent', r.messages], ['Confirmed', r.confirmed], ['Chose Cancel', r.cancelled], ['No answer', r.unanswered], ['Waiting', r.waiting], ['Estimated cost', money(r.cost)]]
  return (
    <Card className="card-surface">
      <CardContent className="p-5">
        <h2 className="text-[15px] font-semibold">WhatsApp answers</h2>
        <p className="mb-3 mt-0.5 text-xs text-muted-foreground">Last 90 days. {r.asked} {r.asked === 1 ? 'order' : 'orders'} asked about{r.notAsked ? `, ${r.notAsked} not asked` : ''}.</p>
        <dl className="grid grid-cols-2 gap-3 sm:grid-cols-3">
          {cells.map(([k, v]) => <div key={k} className="rounded-lg border border-border bg-secondary/30 px-3 py-2"><dt className="text-xs text-muted-foreground">{k}</dt><dd className="tabular text-lg font-semibold">{v}</dd></div>)}
        </dl>
        <p className="mt-2 text-xs text-muted-foreground">Cost is estimated before tax from Meta’s India price of {w.ratesChecked}, about {money(w.rate)} a message. Failed messages cost nothing.</p>
        <div className="mt-4 border-t border-border pt-4">
          <p className="text-sm font-medium">Do confirmed orders come back less often?</p>
          {c.confirmedPct == null || c.unconfirmedPct == null
            ? <p className="mt-1 text-xs text-muted-foreground">Shown once {c.needed} finished orders of each kind can be compared. So far: {c.confirmed} confirmed on WhatsApp, {c.unconfirmed} not.</p>
            : <>
              <p className="mt-1 text-sm">Confirmed on WhatsApp: <strong className="tabular">{c.confirmedPct}%</strong> came back ({c.confirmed} orders). Not confirmed there: <strong className="tabular">{c.unconfirmedPct}%</strong> ({c.unconfirmed} orders).</p>
              <p className="mt-1 text-xs text-muted-foreground">Risky cash orders finished in the last year. Customers who answer may differ from those who don’t, so the message may not explain the whole gap.</p>
            </>}
        </div>
      </CardContent>
    </Card>
  )
}
