import type { ApiLimits, LimitLine } from '@/lib/api'
import { cx, formatPaise } from '@/lib/format'

/**
 * The two spending limits the agents work under, side by side, so they are never confused:
 * the daily mandate budget (supplier deals, escrow, repricing) and the wallet micro-payment
 * limit (pay-per-call specialist agents). Values come from GET /api/analytics/summary.
 */
export function Limits({ limits, className, compact = false }: { limits: ApiLimits | undefined; className?: string; compact?: boolean }) {
  if (!limits) return null
  return (
    <div className={cx('space-y-3', className)}>
      <Meter line={limits.dailyBudget} compact={compact} />
      <Meter line={limits.walletMicro} compact={compact} />
      {!compact && (
        <p className="text-[11px] text-muted-foreground">
          Per call up to {formatPaise(limits.perCall)} · per order up to {formatPaise(limits.maxOrderValue)} · both reset at midnight India time.
        </p>
      )}
    </div>
  )
}

function Meter({ line, compact }: { line: LimitLine; compact: boolean }) {
  const pct = line.limit > 0 ? Math.min(100, (line.used / line.limit) * 100) : 0
  const tone = pct >= 90 ? 'bg-danger' : pct >= 70 ? 'bg-warning' : 'bg-brand'
  return (
    <div>
      <div className="flex items-baseline justify-between gap-2 text-xs">
        <span className="font-medium text-foreground">{line.label}</span>
        <span className="tabular text-muted-foreground">
          {formatPaise(line.used)} of {formatPaise(line.limit)} · <span className="text-success">{formatPaise(line.remaining)} left</span>
        </span>
      </div>
      <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-secondary" role="progressbar" aria-label={line.label}
        aria-valuemin={0} aria-valuemax={line.limit} aria-valuenow={line.used}>
        <div className={cx('h-full rounded-full transition-all', tone)} style={{ width: `${pct}%` }} />
      </div>
      {!compact && <p className="mt-1 text-[11px] text-muted-foreground">{line.covers}</p>}
    </div>
  )
}
