/**
 * Setup checklist for a seller's own business (hidden for the demo dataset).
 *
 * Every step is worked out from stored data, so it ticks itself off as the
 * seller imports, lists, quotes and runs checks. Hidden once every step is done,
 * or when the seller dismisses it (remembered per business in this browser).
 */
import { useState } from 'react'
import { useNavigate } from 'react-router'
import { CheckCircle2, Circle, Loader2, Rocket, X } from 'lucide-react'
import { useApp } from '@/store/AppContext'
import { useApiQuery } from '@/store/DataStore'
import { useRunAgentCheck } from '@/hooks/useRunAgentCheck'
import type { ApiAgentRunsResponse, ApiNegotiation, ApiProduct } from '@/lib/api'
import { cx } from '@/lib/format'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'

interface Step { id: string; title: string; body: string; done: boolean; cta: string; action: () => void }

const storageKey = (businessId: number) => `ecommind.getting-started.dismissed.${businessId}`

export function GettingStarted() {
  const { business } = useApp()
  const navigate = useNavigate()
  const { runCheck, running } = useRunAgentCheck()
  const [dismissed, setDismissed] = useState(() => {
    try { return !!business && localStorage.getItem(storageKey(business.id)) === '1' } catch { return false }
  })
  const show = !!business && !business.demoLoaded && !dismissed

  const productsQ = useApiQuery<{ products: ApiProduct[] }>(show ? '/api/products' : null, ['products'])
  const importsQ = useApiQuery<{ batches: { dataset: string; imported: number }[] }>(show ? '/api/imports?limit=100' : null, ['products'])
  const channelsQ = useApiQuery<{ marketplaces: { id: string; listings: number }[] }>(show ? '/api/marketplaces' : null, ['orders', 'products'])
  const negotiationsQ = useApiQuery<{ negotiations: ApiNegotiation[] }>(show ? '/api/negotiations' : null, ['negotiations'])
  const runsQ = useApiQuery<ApiAgentRunsResponse>(show ? '/api/agent/runs?limit=5' : null, ['runs'])

  if (!show) return null
  const loaded = productsQ.data && importsQ.data && channelsQ.data && negotiationsQ.data && runsQ.data
  if (!loaded) return null

  const imported = (dataset: string) => importsQ.data!.batches.some((b) => b.dataset === dataset && b.imported > 0)
  const steps: Step[] = [
    {
      id: 'products', title: 'Add your products', done: productsQ.data!.products.length > 0,
      body: 'Import your catalogue from CSV or Excel, or add products one by one.',
      cta: 'Import products', action: () => navigate('/import'),
    },
    {
      id: 'sales', title: 'Import your sales history', done: imported('sales'),
      body: 'Daily sales drive analytics, demand forecasts and restock tips.',
      cta: 'Import sales', action: () => navigate('/import'),
    },
    {
      id: 'listings', title: 'List on a marketplace', done: channelsQ.data!.marketplaces.some((m) => m.listings > 0),
      body: 'One shared stock pool across Amazon, Flipkart, Meesho, Shopify and Instagram.',
      cta: 'Open Selling', action: () => navigate('/selling'),
    },
    {
      id: 'suppliers', title: 'Get supplier quotes', done: imported('supplier_quotes') || negotiationsQ.data!.negotiations.length > 0,
      body: 'Import your suppliers’ prices or request a quotation so restocks have a source.',
      cta: 'Find suppliers', action: () => navigate('/suppliers'),
    },
    {
      id: 'gstin', title: 'Add your GSTIN', done: !!business.gstinMasked,
      body: 'Checked for format and kept masked everywhere except your settings.',
      cta: 'Add GSTIN', action: () => navigate('/settings'),
    },
    {
      id: 'check', title: 'Run your first agent check', done: runsQ.data!.runs.length > 0,
      body: 'EcomMind reviews stock and prices and acts within the mandate you set.',
      cta: running ? 'Checking…' : 'Run check', action: () => { void runCheck() },
    },
  ]
  const doneCount = steps.filter((s) => s.done).length
  if (doneCount === steps.length) return null
  const next = steps.find((s) => !s.done)

  const dismiss = () => {
    setDismissed(true)
    try { localStorage.setItem(storageKey(business.id), '1') } catch { /* private mode: hide for this visit only */ }
  }

  return (
    <Card className="card-surface overflow-hidden">
      <CardContent className="p-5">
        <div className="flex items-start gap-3">
          <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-brand/10 text-brand-soft"><Rocket className="h-5 w-5" aria-hidden /></div>
          <div className="min-w-0 flex-1">
            <h2 className="text-sm font-bold">Set up {business.name}</h2>
            <p className="mt-0.5 text-xs text-muted-foreground">{doneCount} of {steps.length} done{next ? ` · next: ${next.title.toLowerCase()}` : ''}</p>
            <div className="mt-2 h-1.5 w-full max-w-xs overflow-hidden rounded-full bg-secondary" role="progressbar" aria-valuemin={0} aria-valuemax={steps.length} aria-valuenow={doneCount} aria-label="Setup progress">
              <div className="h-full rounded-full bg-gradient-to-r from-brand-soft to-brand transition-[width] duration-500" style={{ width: `${(doneCount / steps.length) * 100}%` }} />
            </div>
          </div>
          <Button variant="ghost" size="icon" className="h-8 w-8 shrink-0" onClick={dismiss} aria-label="Hide setup checklist"><X className="h-4 w-4" /></Button>
        </div>
        <ol className="mt-4 grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
          {steps.map((s) => (
            <li key={s.id} className={cx('flex items-start gap-2.5 rounded-xl border p-3', s.done ? 'border-success/25 bg-success/5' : s === next ? 'border-brand/40 bg-brand/5' : 'border-border bg-card/60')}>
              {s.done ? <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-success" aria-hidden /> : <Circle className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground" aria-hidden />}
              <div className="min-w-0 flex-1">
                <p className={cx('text-xs font-semibold', s.done && 'text-muted-foreground line-through decoration-success/60')}>{s.title}<span className="sr-only">{s.done ? ' (done)' : ''}</span></p>
                {!s.done && <p className="mt-0.5 text-[11px] leading-relaxed text-muted-foreground">{s.body}</p>}
                {!s.done && (
                  <Button size="sm" variant={s === next ? 'default' : 'outline'} className={cx('mt-2 h-7 px-2.5 text-[11px]', s === next && 'btn-glow border-0 text-white')} onClick={s.action} disabled={s.id === 'check' && running}>
                    {s.id === 'check' && running && <Loader2 className="h-3 w-3 animate-spin" aria-hidden />} {s.cta}
                  </Button>
                )}
              </div>
            </li>
          ))}
        </ol>
      </CardContent>
    </Card>
  )
}
