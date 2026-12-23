import { useMemo } from 'react'
import { Area, CartesianGrid, ComposedChart, Legend, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import type { ApiForecast } from '@/lib/api'
import { CHART_ANIMATE, GRID_STROKE, tooltipStyle } from '@/lib/chartTheme'
import { shortDate } from '@/lib/format'

/** Recent sales, then the forecast with the range 8 days in 10 should land in. */
export function ForecastChart({ series, compact }: { series: ApiForecast['series']; compact?: boolean }) {
  const data = useMemo(() => {
    const rows = series.map((d) => ({ ...d, label: shortDate(d.date), range: d.low != null && d.high != null ? [d.low, d.high] : undefined }))
    return rows
  }, [series])
  return (
    <ResponsiveContainer width="100%" height="100%">
      <ComposedChart data={data} margin={{ top: 8, right: 8, left: compact ? -22 : -12, bottom: 0 }}>
        <CartesianGrid stroke={GRID_STROKE} vertical={false} />
        <XAxis dataKey="label" tickLine={false} axisLine={false} minTickGap={compact ? 30 : 26} />
        <YAxis tickLine={false} axisLine={false} label={compact ? undefined : { value: 'Units / day', angle: -90, position: 'insideLeft', fill: 'hsl(var(--muted-foreground))', fontSize: 11, dx: 14 }} />
        <Tooltip contentStyle={tooltipStyle}
          formatter={(v: number | [number, number], name: string) => [Array.isArray(v) ? `${v[0]} to ${v[1]}` : v, name]}
          labelFormatter={(label: string, items) => {
            const lift = (items[0]?.payload as { festival?: number } | undefined)?.festival
            return lift && lift !== 1 ? `${label} · festival effect ×${lift}` : label
          }} />
        <Legend verticalAlign="top" height={compact ? 22 : 24} wrapperStyle={{ fontSize: 11 }} />
        <Area isAnimationActive={CHART_ANIMATE} type="monotone" dataKey="range" name="Likely range" stroke="none" fill="var(--chart-teal)" fillOpacity={0.16} legendType="rect" activeDot={false} />
        <Line isAnimationActive={CHART_ANIMATE} type="monotone" dataKey="actual" name="Units sold" stroke="var(--chart-purple)" strokeWidth={2} dot={false} activeDot={{ r: 4 }} />
        <Line isAnimationActive={CHART_ANIMATE} type="monotone" dataKey="predicted" name="Forecast" stroke="var(--chart-teal)" strokeWidth={2} strokeDasharray="5 4" dot={false} activeDot={{ r: 4 }} />
      </ComposedChart>
    </ResponsiveContainer>
  )
}
