import { useState } from 'react'
import { Loader2 } from 'lucide-react'
import { toast } from 'sonner'
import { api, ApiError } from '@/lib/api'
import { formatDate } from '@/lib/format'
import { StatusBadge } from '@/components/common'
import { Button } from '@/components/ui/button'

export interface GstCheckInfo {
  available: boolean; checkedAt: string | null; recordStatus: string | null; legalName: string | null; tradeName: string | null
  taxpayerType: string | null; nameMatches: boolean | null; confirmedAt: string | null
}

export function GstinBadge({ status, check }: { status: string | null; check: GstCheckInfo }) {
  if (status === 'active') return <StatusBadge label="Active on GST records" tone="success" />
  if (status === 'inactive') return <StatusBadge label={`${check.recordStatus} on GST records`} tone="danger" />
  if (status === 'not_found') return <StatusBadge label="Not on GST records" tone="danger" />
  return <StatusBadge label="Format validated" tone="info" />
}

/** What GST records say about the seller's number, and "is this you?". Checking happens only when the seller asks. */
export function GstCheck({ gstin, status, business, check, canCheck, onChange }: {
  gstin: string; status: string | null; business: string; check: GstCheckInfo; canCheck: boolean; onChange: () => void
}) {
  const [busy, setBusy] = useState<null | 'check' | 'confirm'>(null)

  const run = async (what: 'check' | 'confirm') => {
    setBusy(what)
    try {
      await api(`/api/business/gstin/${what}`, { method: 'POST', body: what === 'confirm' ? { gstin } : undefined })
      if (what === 'confirm') toast.success('GST registration confirmed')
    } catch (e) {
      toast.error(what === 'check' ? 'Couldn’t check the GSTIN' : 'Couldn’t confirm it', { description: e instanceof ApiError ? e.message : 'Try again.' })
    } finally {
      onChange() // also after an error: the number may have changed in another tab
      setBusy(null)
    }
  }

  if (!check.checkedAt && !(check.available && canCheck)) return null
  const spin = <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />
  return (
    <div className="w-full space-y-2.5 border-t border-border pt-3 text-xs">
      {check.legalName && (
        <dl className="grid gap-x-6 gap-y-1.5 sm:grid-cols-3">
          {([['Legal name', check.legalName], ['Trade name', check.tradeName], ['Taxpayer type', check.taxpayerType]] as const).map(([k, v]) => v && (
            <div key={k} className="min-w-0"><dt className="text-muted-foreground">{k}</dt><dd className="break-words font-medium">{v}</dd></div>
          ))}
        </dl>
      )}
      {status === 'active' && !check.confirmedAt && (
        <p className={check.nameMatches ? 'text-muted-foreground' : 'text-warning'}>
          {check.nameMatches ? 'Is this your registration?' : `These names differ from “${business}”. That can be normal, for example when the registration is in the owner’s name. Is this your registration?`}
        </p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        {status === 'active' && !check.confirmedAt && (
          <Button size="sm" disabled={!!busy} onClick={() => run('confirm')}>{busy === 'confirm' ? spin : 'Yes, this is mine'}</Button>
        )}
        {check.available && canCheck && (
          <Button variant="outline" size="sm" disabled={!!busy} onClick={() => run('check')}>{busy === 'check' ? <>{spin} Checking…</> : check.checkedAt ? 'Check again' : 'Check GST records'}</Button>
        )}
        <span className="text-muted-foreground">
          {check.checkedAt
            ? `Checked ${formatDate(check.checkedAt)}${check.confirmedAt ? ` · You confirmed it’s yours ${formatDate(check.confirmedAt)}` : ''}`
            : 'Sends only this number to a GST lookup service.'}
        </span>
      </div>
    </div>
  )
}
