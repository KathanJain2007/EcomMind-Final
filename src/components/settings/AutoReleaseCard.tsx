import { useState } from 'react'
import { Link } from 'react-router'
import { Loader2, ShieldCheck } from 'lucide-react'
import { toast } from 'sonner'
import { api, ApiError, type ApiEscrowSummary } from '@/lib/api'
import { useApiQuery, useDataStore } from '@/store/DataStore'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'

/** How long the seller has to raise a dispute before a supplier is paid automatically. */
export function AutoReleaseCard() {
  const store = useDataStore()
  const q = useApiQuery<ApiEscrowSummary>('/api/escrows/summary', ['escrow'])
  const [draft, setDraft] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const value = draft ?? String(q.data?.autoReleaseDays ?? '')
  const n = Number(value)
  const valid = Number.isInteger(n) && n >= 1 && n <= 30

  const save = async () => {
    setSaving(true)
    try {
      await api('/api/escrows/settings/auto-release', { method: 'PUT', body: { days: n } })
      store.invalidate('escrow', 'activity')
      toast.success('Dispute window saved', { description: 'Applies to goods you receive from now on.' })
      setDraft(null)
    } catch (e) {
      toast.error('Couldn’t save', { description: e instanceof ApiError ? e.message : undefined })
    } finally {
      setSaving(false)
    }
  }

  return (
    <Card className="card-surface">
      <CardContent className="space-y-3 p-5">
        <div className="flex items-center gap-2 text-sm font-semibold"><ShieldCheck className="h-4 w-4 text-brand-soft" aria-hidden /> Escrow and COD rules</div>
        <form className="flex items-end gap-2" onSubmit={(e) => { e.preventDefault(); if (valid) void save() }}>
          <div className="flex-1 space-y-1.5"><Label htmlFor="ar-days">Dispute window (days)</Label><Input id="ar-days" type="number" min={1} max={30} step={1} value={value} onChange={(e) => setDraft(e.target.value)} aria-invalid={draft !== null && !valid} /></div>
          <Button type="submit" variant="outline" disabled={saving || !valid || n === q.data?.autoReleaseDays}>{saving ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden /> : 'Save'}</Button>
        </form>
        <p className="text-xs text-muted-foreground">After you record a delivery, the supplier is paid automatically when this ends, unless you raise a dispute. Pausing agents holds it. Rules for cash on delivery are on <Link to="/cod" className="font-medium text-brand-soft hover:underline">COD & Returns</Link>.</p>
      </CardContent>
    </Card>
  )
}
