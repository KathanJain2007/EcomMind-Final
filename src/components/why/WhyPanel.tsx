import { useState } from 'react'
import { ChevronDown, HelpCircle } from 'lucide-react'
import type { Why } from '@/lib/api'
import { cx } from '@/lib/format'

/**
 * "Why" panel: the inputs, the rule and the decision behind a recommendation,
 * exactly as the server computed them. Collapsed by default.
 */
export function WhyPanel({ why, defaultOpen = false, className }: { why: Why | null | undefined; defaultOpen?: boolean; className?: string }) {
  const [open, setOpen] = useState(defaultOpen)
  if (!why) return null
  return (
    <div className={cx('rounded-lg border border-border bg-secondary/30 text-xs', className)}>
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="flex w-full items-center justify-between gap-2 px-3 py-2 text-left font-medium text-foreground"
      >
        <span className="flex items-center gap-1.5"><HelpCircle className="h-3.5 w-3.5 text-brand-soft" aria-hidden /> Why?</span>
        <ChevronDown className={cx('h-3.5 w-3.5 text-muted-foreground transition-transform', open && 'rotate-180')} aria-hidden />
      </button>
      {open && (
        <div className="space-y-3 border-t border-border px-3 py-3">
          <dl className="grid grid-cols-1 gap-x-4 gap-y-1.5 sm:grid-cols-2">
            {why.inputs.map((i) => (
              <div key={i.label} className="flex items-baseline justify-between gap-3">
                <dt className="text-muted-foreground">{i.label}</dt>
                <dd className="tabular text-right font-medium text-foreground">{i.value}</dd>
              </div>
            ))}
          </dl>
          <p className="text-muted-foreground"><span className="font-semibold text-foreground">Rule: </span>{why.rule}</p>
          <p className="text-foreground"><span className="font-semibold">Decision: </span>{why.decision}</p>
        </div>
      )}
    </div>
  )
}
