/** Set the commission for one listing, when the product doesn't follow its channel's usual rule. */
import { useState } from 'react'
import { Loader2 } from 'lucide-react'
import { toast } from 'sonner'
import { useDataStore } from '@/store/DataStore'
import { api, ApiError } from '@/lib/api'
import { commissionText, type CommissionRule } from '@/lib/finance'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'

interface Listing { id: string; productName: string; channelName: string; channel: string; ownCommissionPct: number | null }

export function ListingCommissionDialog({ listing, channel, onClose }: { listing: Listing; channel?: CommissionRule; onClose: () => void }) {
  const store = useDataStore()
  const [value, setValue] = useState(listing.ownCommissionPct == null ? '' : String(listing.ownCommissionPct))
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const save = async (pct: number | null) => {
    if (pct != null && !(pct >= 0 && pct <= 60)) { setError('Enter a commission from 0 to 60%.'); return }
    setBusy(true)
    setError(null)
    try {
      await api(`/api/listings/${listing.id}`, { method: 'PATCH', body: { commissionPct: pct } })
      store.invalidate('orders', 'products', 'analytics', 'activity')
      toast.success(pct == null ? `${listing.productName} uses ${listing.channelName}’s rate again` : `${listing.productName} pays ${pct}% on ${listing.channelName}`,
        { description: 'Profit, margins and new orders now use it. Recorded orders keep their fees.' })
      onClose()
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'The commission wasn’t saved. Try again.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog open onOpenChange={(o) => !o && !busy && onClose()}>
      <DialogContent className="border-border bg-popover sm:max-w-md">
        <DialogHeader>
          <DialogTitle className="text-base">Commission: {listing.productName} on {listing.channelName}</DialogTitle>
          <DialogDescription className="text-xs">
            Set this only if the product pays a different commission from the rest of the channel. It applies at every price.
            {channel && ` ${listing.channelName}’s rate is ${commissionText(channel)}.`}
          </DialogDescription>
        </DialogHeader>
        <form id="listing-commission" className="space-y-1" onSubmit={(e) => { e.preventDefault(); void save(value.trim() === '' ? null : Number(value)) }}>
          <Label htmlFor="listing-pct">Commission on this listing</Label>
          <div className="relative">
            <Input id="listing-pct" type="number" min={0} max={60} step="0.01" inputMode="decimal" value={value} placeholder="Channel rate" onChange={(e) => setValue(e.target.value)} className="pr-8" />
            <span className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-xs text-muted-foreground">%</span>
          </div>
          <p className="text-[11px] text-muted-foreground">
            {listing.channel === 'flipkart' ? 'Flipkart charges no commission on fashion at any price: enter 0 for those products.'
              : 'Leave it blank to use the channel’s rate.'}
          </p>
          {error && <p role="alert" className="text-xs text-danger">{error}</p>}
        </form>
        <DialogFooter>
          {listing.ownCommissionPct != null && <Button variant="ghost" size="sm" disabled={busy} onClick={() => void save(null)} className="sm:mr-auto">Use the channel rate</Button>}
          <Button variant="outline" size="sm" disabled={busy} onClick={onClose}>Cancel</Button>
          <Button type="submit" form="listing-commission" size="sm" disabled={busy} className="btn-glow border-0 text-white">{busy && <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />} Save commission</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
