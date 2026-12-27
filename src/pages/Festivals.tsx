import { useMemo, useState } from 'react'
import { CheckCircle2, Pencil, Play, ShieldAlert, Sparkles } from 'lucide-react'
import { useApp } from '@/store/AppContext'
import { cx, formatINR, formatNum, formatDate } from '@/lib/format'
import { EmptyState, PageHeader } from '@/components/common'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Badge } from '@/components/ui/badge'
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Label } from '@/components/ui/label'
import { Input } from '@/components/ui/input'
import { Switch } from '@/components/ui/switch'
import { toast } from 'sonner'
import { daysUntil, localDay } from '@/data/models'
import { api, ApiError, type ApiFestivalEvent } from '@/lib/api'
import { useDataStore } from '@/store/DataStore'

type FestivalEvent = ApiFestivalEvent

export default function Festivals() {
  const {
    demoLoaded, loadDemoBusiness, festivalEvents, catalog,
    pricingRules, applyFestivalCampaign,
  } = useApp()

  const allProducts = catalog
  const store = useDataStore()
  const [editing, setEditing] = useState<FestivalEvent | null>(null)
  const [draft, setDraft] = useState({ startDate: '', endDate: '', demandMultiplier: '', confirmed: false })
  const [saving, setSaving] = useState(false)
  const openEdit = (f: FestivalEvent) => {
    setEditing(f)
    setDraft({ startDate: f.startDate, endDate: f.endDate, demandMultiplier: String(f.expectedDemandMultiplier), confirmed: f.confirmed })
  }
  const saveEdit = async () => {
    if (!editing || saving) return
    setSaving(true)
    try {
      await api(`/api/festivals/${editing.id}`, { method: 'PATCH', body: {
        startDate: draft.startDate, endDate: draft.endDate, demandMultiplier: Number(draft.demandMultiplier), confirmed: draft.confirmed } })
      store.invalidate('festivals')
      toast.success(`${editing.name} updated`, { description: draft.confirmed ? 'Dates marked as confirmed.' : 'Dates saved as an estimate.' })
      setEditing(null)
    } catch (e) {
      toast.error('Dates not saved', { description: e instanceof ApiError ? e.message : undefined })
    } finally {
      setSaving(false)
    }
  }

  const [selectedFestival, setSelectedFestival] = useState<FestivalEvent | null>(null)
  const [discountOverride, setDiscountOverride] = useState('')

  // The server lists events that are running or still ahead, sorted by start date.
  const festivalsWithCountdown = useMemo(() => {
    const today = new Date()
    return festivalEvents.map((f) => {
      const daysRemaining = daysUntil(f.startDate, today)
      const isLive = daysRemaining === 0
      return {
        ...f,
        daysRemaining,
        isLive,
        daysToEnd: daysUntil(f.endDate, today),
        isStartingSoon: !isLive && daysRemaining <= 14,
      }
    })
  }, [festivalEvents])

  const soon = festivalsWithCountdown.filter((f) => f.daysRemaining <= 90)
  const upcomingCount = soon.length
  const activeCount = festivalsWithCountdown.filter((f) => !!f.campaignAppliedAt).length
  const next = festivalsWithCountdown[0]
  const surge = soon.length ? soon.map((f) => f.expectedDemandMultiplier) : null

  // Extra revenue if the event's demand multiplier holds, after the discount, from the
  // products' own selling price and forecast sales on a normal day. An estimate, not a promise.
  const estimateImpact = (fest: FestivalEvent, discountPct: number) => {
    const days = Math.max(1, daysUntil(fest.endDate, localDay(fest.startDate)) + 1)
    const items = allProducts.filter((p) => fest.suggestedSkus.includes(p.sku))
    const base = items.reduce((s, p) => s + (p.normalDaily ?? 0) * p.price, 0) * days
    const during = base * fest.expectedDemandMultiplier * (1 - discountPct / 100)
    return { days, extra: Math.round(during - base), items: items.length }
  }

  const [applying, setApplying] = useState(false)
  const handleApplyCampaign = async () => {
    if (!selectedFestival || applying) return
    const discount = Number(discountOverride) || selectedFestival.suggestedDiscountPct
    setApplying(true)
    const res = await applyFestivalCampaign(selectedFestival.id, discount, selectedFestival.suggestedSkus)
    setApplying(false)
    if (res.success) {
      setSelectedFestival(null)
      setDiscountOverride('')
    }
  }

  if (!demoLoaded && allProducts.length === 0) {
    return (
      <>
        <PageHeader title="Festival Intelligence & Automated Discounts" subtitle="AI seasonal forecasting for Indian festivals and marketplace mega sales." />
        <EmptyState
          title="Festival Calendar Ready"
          body="Load the demo business to explore AI demand forecasts for Diwali, Amazon Great Indian Festival, and Flipkart Big Billion Days."
          action={
            <Button className="btn-glow border-0 text-white" onClick={() => loadDemoBusiness()}>
              Load Demo Business
            </Button>
          }
        />
      </>
    )
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Festival Intelligence & Automated Discounts"
        subtitle="Dynamic calendar awareness, demand surge modeling, automated margin-safe discounts, and inventory prep."
        actions={
          next && (
            <div className="flex items-center gap-2">
              <Badge variant="outline" className="text-xs border-brand/40 text-brand-soft">
                {next.isLive ? `Live now: ${next.name}` : `Next up: ${next.name}`}
              </Badge>
            </div>
          )
        }
      />

      {/* Top Highlights Summary */}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <Card className="card-surface">
          <CardContent className="p-4">
            <p className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider">Upcoming Major Events</p>
            <p className="tabular mt-1 text-2xl font-bold text-foreground">{upcomingCount}</p>
            <p className="text-[11px] text-muted-foreground mt-0.5">In the next 90 days</p>
          </CardContent>
        </Card>

        <Card className="card-surface">
          <CardContent className="p-4">
            <p className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider">{next?.isLive ? 'Running Now' : 'Next Mega Peak'}</p>
            <p className="mt-1 truncate text-2xl font-bold text-brand-soft" title={next?.name}>
              {next?.name.split(' ')[0] ?? '—'}
            </p>
            <p className="text-[11px] text-muted-foreground mt-0.5">
              {!next ? 'No events on the calendar'
                : next.isLive ? `Ends ${formatDate(localDay(next.endDate))}`
                : `In ${next.daysRemaining} ${next.daysRemaining === 1 ? 'day' : 'days'} (${formatDate(localDay(next.startDate))})`}
            </p>
          </CardContent>
        </Card>

        <Card className="card-surface">
          <CardContent className="p-4">
            <p className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider">Projected Demand Surge</p>
            <p className="tabular mt-1 text-2xl font-bold text-success">
              {surge ? (Math.min(...surge) === Math.max(...surge) ? `${surge[0]}×` : `${Math.min(...surge)}× to ${Math.max(...surge)}×`) : '—'}
            </p>
            <p className="text-[11px] text-muted-foreground mt-0.5">Expected demand vs a normal day, next 90 days</p>
          </CardContent>
        </Card>

        <Card className="card-surface">
          <CardContent className="p-4">
            <p className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider">Active Campaigns</p>
            <p className="tabular mt-1 text-2xl font-bold text-foreground">{activeCount}</p>
            <p className="text-[11px] text-muted-foreground mt-0.5">Discounts within mandate</p>
          </CardContent>
        </Card>
      </div>

      {/* Festival Event Cards Grid */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        {festivalsWithCountdown.map((fest) => {
          const isActive = !!fest.campaignAppliedAt
          const productsAffected = allProducts.filter((p) => fest.suggestedSkus.includes(p.sku))

          return (
            <Card
              key={fest.id}
              className={cx(
                'card-surface transition-all duration-200 flex flex-col justify-between',
                fest.isStartingSoon && 'border-brand/40 shadow-sm',
                isActive && 'border-success/40 bg-success/5'
              )}
            >
              <CardContent className="p-5 space-y-4">
                {/* Header */}
                <div className="flex items-start justify-between gap-3">
                  <div className="space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge
                        variant={fest.impactRating === 'Extreme' ? 'default' : 'outline'}
                        className={cx(
                          'text-[10px]',
                          fest.impactRating === 'Extreme'
                            ? 'bg-danger text-white'
                            : 'border-brand/40 text-brand-soft'
                        )}
                      >
                        {fest.impactRating} Impact
                      </Badge>

                      <Badge variant="outline" className="text-[10px]">
                        {fest.category}
                      </Badge>

                      <Badge
                        variant="outline"
                        className={cx('text-[10px]', fest.confirmed ? 'border-success/40 text-success' : 'border-warning/40 text-warning')}
                        title={fest.source}
                      >
                        {fest.dateStatus}{fest.editedBySeller ? ' · edited by you' : ''}
                      </Badge>

                      {isActive && (
                        <Badge className="bg-success text-white text-[10px]">
                          Campaign Active
                        </Badge>
                      )}
                    </div>

                    <h3 className="text-base font-bold text-foreground pt-1">{fest.name}</h3>
                    <p className="text-xs text-muted-foreground">
                      {formatDate(localDay(fest.startDate))}{fest.endDate !== fest.startDate && ` to ${formatDate(localDay(fest.endDate))}`}
                      {' · '}{fest.regions.join(', ')}
                    </p>
                    <p className="text-xs text-muted-foreground">{fest.description}</p>
                    <button type="button" onClick={() => openEdit(fest)} className="inline-flex items-center gap-1 pt-0.5 text-[11px] font-medium text-brand-soft hover:underline">
                      <Pencil className="h-3 w-3" aria-hidden /> {fest.confirmed ? 'Edit dates' : 'Confirm or edit dates'}
                    </button>
                  </div>

                  {/* Countdown Badge */}
                  {fest.isLive ? (
                    <div className="rounded-xl border border-success/40 bg-success/10 p-3 text-center shrink-0 min-w-20">
                      <p className="flex items-center justify-center gap-1.5 text-sm font-bold text-success">
                        <span className="h-2 w-2 animate-pulse rounded-full bg-success" aria-hidden /> Live
                      </p>
                      <p className="text-[10px] text-muted-foreground uppercase font-medium">
                        {fest.daysToEnd === 0 ? 'Last day' : `${fest.daysToEnd} ${fest.daysToEnd === 1 ? 'day' : 'days'} left`}
                      </p>
                    </div>
                  ) : (
                    <div className="rounded-xl border border-border bg-secondary/60 p-3 text-center shrink-0 min-w-20">
                      <p className="tabular text-xl font-bold text-foreground">{fest.daysRemaining}</p>
                      <p className="text-[10px] text-muted-foreground uppercase font-medium">{fest.daysRemaining === 1 ? 'Day to go' : 'Days to go'}</p>
                      <p className="mt-0.5 text-[10px] text-muted-foreground">{formatDate(localDay(fest.startDate))}</p>
                    </div>
                  )}
                </div>

                {/* AI Demand & Recommendation Box */}
                <div className="rounded-xl border border-border bg-secondary/30 p-3.5 space-y-2">
                  <div className="flex items-center gap-1.5 text-xs font-semibold text-brand-soft">
                    <Sparkles className="h-3.5 w-3.5" /> AI Strategy Recommendation
                  </div>
                  <p className="text-xs leading-relaxed text-foreground">{fest.aiRecommendation}</p>

                  <div className="grid grid-cols-2 gap-2 pt-2 border-t border-border/60 text-xs">
                    <div>
                      <span className="text-[10px] text-muted-foreground uppercase font-semibold">Demand Spike</span>
                      <p className="tabular font-bold text-foreground mt-0.5">
                        {fest.expectedDemandMultiplier}× Normal Velocity
                      </p>
                    </div>
                    <div>
                      <span className="text-[10px] text-muted-foreground uppercase font-semibold">Stock Buffer Needed</span>
                      <p className="tabular font-bold text-foreground mt-0.5">
                        +{fest.stockBufferNeeded} units
                      </p>
                    </div>
                  </div>
                </div>

                {/* Products Affected */}
                <div>
                  <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground mb-2">
                    Target Products ({productsAffected.length})
                  </p>
                  <div className="flex flex-wrap gap-1.5">
                    {productsAffected.map((p) => (
                      <span
                        key={p.sku}
                        className="rounded-lg border border-border bg-card/60 px-2.5 py-1 text-xs font-medium text-foreground"
                      >
                        {p.name} · {formatINR(p.price)}
                      </span>
                    ))}
                  </div>
                </div>

                {/* Campaign Action Footer */}
                <div className="flex items-center justify-between pt-3 border-t border-border">
                  <div className="text-xs">
                    <span className="text-muted-foreground">Suggested Markdown: </span>
                    <strong className="text-brand-soft font-semibold">{fest.suggestedDiscountPct}% off</strong>
                  </div>

                  <Button
                    size="sm"
                    onClick={() => {
                      setSelectedFestival(fest)
                      setDiscountOverride(String(fest.suggestedDiscountPct))
                    }}
                    disabled={isActive}
                    className={cx(
                      'text-xs gap-1.5',
                      isActive ? 'bg-secondary text-muted-foreground' : 'btn-glow border-0 text-white'
                    )}
                  >
                    {isActive ? (
                      <>
                        <CheckCircle2 className="h-3.5 w-3.5 text-success" /> Campaign Live
                      </>
                    ) : (
                      <>
                        <Play className="h-3.5 w-3.5" /> Launch Festive Strategy
                      </>
                    )}
                  </Button>
                </div>
              </CardContent>
            </Card>
          )
        })}
      </div>

      {/* Edit or confirm an event's dates */}
      <Dialog open={!!editing} onOpenChange={(o) => !o && setEditing(null)}>
        <DialogContent className="border-border bg-popover sm:max-w-md">
          {editing && (
            <>
              <DialogHeader>
                <DialogTitle className="text-base">{editing.name}</DialogTitle>
              </DialogHeader>
              <div className="space-y-4 py-2 text-xs">
                <p className="text-muted-foreground leading-relaxed">
                  {editing.confirmed
                    ? 'These dates are confirmed. Change them if your marketplace announced different ones.'
                    : 'These dates are an estimate. Marketplaces announce sale dates a few weeks ahead: set the real ones and mark them confirmed.'}
                </p>
                <div className="grid grid-cols-2 gap-3">
                  <div className="space-y-1">
                    <Label htmlFor="fest-start">Starts</Label>
                    <Input id="fest-start" type="date" value={draft.startDate} onChange={(e) => setDraft((d) => ({ ...d, startDate: e.target.value }))} className="h-9 text-xs" />
                  </div>
                  <div className="space-y-1">
                    <Label htmlFor="fest-end">Ends</Label>
                    <Input id="fest-end" type="date" value={draft.endDate} onChange={(e) => setDraft((d) => ({ ...d, endDate: e.target.value }))} className="h-9 text-xs" />
                  </div>
                </div>
                <div className="space-y-1">
                  <Label htmlFor="fest-mult">Expected demand vs a normal day (×)</Label>
                  <Input id="fest-mult" type="number" step="0.1" min="1" max="10" value={draft.demandMultiplier}
                    onChange={(e) => setDraft((d) => ({ ...d, demandMultiplier: e.target.value }))} className="h-9 text-xs font-mono" />
                </div>
                <label className="flex items-center justify-between gap-3 rounded-lg border border-border bg-secondary/30 p-3">
                  <span>
                    <span className="block font-medium text-foreground">Dates confirmed</span>
                    <span className="text-muted-foreground">Turn on once the festival or marketplace has announced them.</span>
                  </span>
                  <Switch checked={draft.confirmed} onCheckedChange={(v) => setDraft((d) => ({ ...d, confirmed: v }))} />
                </label>
                {draft.endDate && draft.startDate && draft.endDate < draft.startDate && (
                  <p className="text-[11px] text-warning">The end date is before the start date.</p>
                )}
              </div>
              <DialogFooter>
                <Button variant="outline" size="sm" onClick={() => setEditing(null)}>Cancel</Button>
                <Button size="sm" onClick={saveEdit} disabled={saving || !draft.startDate || !draft.endDate || draft.endDate < draft.startDate}
                  className="btn-glow border-0 text-white">
                  {saving ? 'Saving…' : 'Save dates'}
                </Button>
              </DialogFooter>
            </>
          )}
        </DialogContent>
      </Dialog>

      {/* Launch Campaign Confirmation Dialog */}
      <Dialog open={!!selectedFestival} onOpenChange={(o) => !o && setSelectedFestival(null)}>
        <DialogContent className="border-border bg-popover sm:max-w-md">
          {selectedFestival && (
            <>
              <DialogHeader>
                <DialogTitle className="text-base">
                  Launch Campaign: {selectedFestival.name}
                </DialogTitle>
              </DialogHeader>

              <div className="space-y-4 py-2 text-xs">
                <p className="text-muted-foreground leading-relaxed">
                  Prepare automated promotional pricing for the upcoming demand wave. Any price that leaves less than your {pricingRules.minNetMarginPct}% net margin on a channel (after GST, fees, shipping, packaging and returns) goes to your approval queue instead.
                </p>

                <div className="space-y-1">
                  <Label>Promotional Discount Percentage (%)</Label>
                  <Input
                    type="number"
                    value={discountOverride}
                    onChange={(e) => setDiscountOverride(e.target.value)}
                    className="h-9 text-xs font-mono"
                  />
                  {Number(discountOverride) > pricingRules.maxDiscountPct && (
                    <p className="text-[11px] text-warning flex items-center gap-1 pt-1">
                      <ShieldAlert className="h-3.5 w-3.5" />
                      Exceeds {pricingRules.maxDiscountPct}% mandate ceiling. Will route to human Approval Queue.
                    </p>
                  )}
                </div>

                <div className="rounded-lg border border-border bg-secondary/40 p-3 space-y-1.5">
                  <p className="font-semibold text-foreground">Target Catalogue SKUs:</p>
                  <p className="text-muted-foreground">{selectedFestival.suggestedSkus.join(', ')}</p>
                  {(() => {
                    const est = estimateImpact(selectedFestival, Number(discountOverride) || selectedFestival.suggestedDiscountPct)
                    if (!est.items) return null
                    return (
                      <p className="text-[10px] text-muted-foreground pt-1">
                        Estimated extra revenue: <span className={cx('font-semibold', est.extra >= 0 ? 'text-success' : 'text-danger')}>{est.extra >= 0 ? '+' : '−'}₹{formatNum(Math.abs(est.extra))}</span>
                        {' '}over {est.days} {est.days === 1 ? 'day' : 'days'}, if demand reaches {selectedFestival.expectedDemandMultiplier}× your current daily sales after the discount.
                      </p>
                    )
                  })()}
                </div>
              </div>

              <DialogFooter>
                <Button variant="outline" size="sm" onClick={() => setSelectedFestival(null)}>
                  Cancel
                </Button>
                <Button size="sm" onClick={handleApplyCampaign} className="btn-glow border-0 text-white">
                  Confirm & Apply Strategy
                </Button>
              </DialogFooter>
            </>
          )}
        </DialogContent>
      </Dialog>
    </div>
  )
}
