import { describe, expect, it } from 'vitest'
import { COST_LINES, commissionText, inRanges, monthLabel, rangesText, summarizePriceResults, type ChannelPriceResult } from './finance'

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
  it('says where a channel charges no commission', () => {
    expect(commissionText({ commissionPct: 14.5, zeroCommissionUpTo: 100000 })).toBe('0% up to ₹1,000, then 14.5%')
    expect(commissionText({ commissionPct: 12, zeroCommissionUpTo: 99999 })).toBe('0% below ₹1,000, then 12%')
    expect(commissionText({ commissionPct: 2, zeroCommissionUpTo: null })).toBe('2%')
    expect(commissionText({ commissionPct: 0, zeroCommissionUpTo: 100000 })).toBe('0%')
  })
  it('describes the prices that keep the margin floor', () => {
    const two = [{ from: 95010, to: 99999 }, { from: 118001, to: null }]
    expect(rangesText(two)).toBe('₹951 to ₹999, or ₹1,181 or more')
    expect([inRanges(99900, two), inRanges(100000, two), inRanges(118100, two)]).toEqual([true, false, true])
    expect(rangesText([{ from: 99950, to: 99999 }, { from: 118000, to: null }])).toBe('₹1,180 or more')
  })
  it('lists every cost the backend takes off revenue', () => {
    expect(COST_LINES.map((c) => c.key)).toEqual(['gst', 'commission', 'fixedFees', 'shipping', 'packaging', 'returns', 'cogs'])
  })
})
