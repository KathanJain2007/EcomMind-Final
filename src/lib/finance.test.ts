import { describe, expect, it } from 'vitest'
import { COST_LINES, monthLabel, summarizePriceResults, type ChannelPriceResult } from './finance'

const r = (status: ChannelPriceResult['status']): ChannelPriceResult => ({ channel: 'amazon', oldPrice: 1, newPrice: 2, status, message: null, approvalId: null })

describe('finance helpers', () => {
  it('names months without shifting them across time zones', () => {
    expect(monthLabel('2026-01')).toBe('Jan 2026')
    expect(monthLabel('2026-12', 'long')).toBe('December 2026')
  })
  it('summarises a channel pricing save', () => {
    expect(summarizePriceResults([r('applied'), r('applied'), r('queued')])).toBe('2 updated · 1 waiting for your approval')
    expect(summarizePriceResults([])).toMatch(/needed to change/)
  })
  it('lists every cost the backend takes off revenue', () => {
    expect(COST_LINES.map((c) => c.key)).toEqual(['gst', 'commission', 'fixedFees', 'shipping', 'packaging', 'returns', 'cogs'])
  })
})
