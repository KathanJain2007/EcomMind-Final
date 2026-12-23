import type { OrderRisk } from '@/lib/api'
import { cx } from '@/lib/format'
import { StatusBadge } from '@/components/common'

const LABEL = { low: 'Low risk', medium: 'Medium risk', high: 'High risk' } as const
const TONE = { low: 'success', medium: 'warning', high: 'danger' } as const

export function RiskBadge({ level, score }: { level: OrderRisk['level'] | null; score: number | null }) {
  if (!level || score == null) return null
  return <StatusBadge label={`${LABEL[level]} · ${score}/100`} tone={TONE[level]} />
}

export function RiskReasons({ reasons, className }: { reasons: OrderRisk['reasons']; className?: string }) {
  if (!reasons.length) return null
  return (
    <ul className={cx('space-y-0.5 text-xs text-muted-foreground', className)}>
      {reasons.map((r) => <li key={r.text} className="flex gap-2"><span className="tabular w-8 shrink-0 text-right font-medium text-foreground">{r.points > 0 ? '+' : ''}{r.points}</span>{r.text}</li>)}
    </ul>
  )
}
