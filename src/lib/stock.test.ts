import { describe, expect, it } from 'vitest'
import { coverText, needsAttention, onHandText, withInboundText } from './stock'

describe('stock cover', () => {
  it('shows days on hand and days including what is on the way', () => {
    expect(coverText({ onHandCoverDays: 2.8, coverDays: 17.6, inbound: 1050 })).toBe('2.8 days on hand · 17.6 days including 1,050 on the way')
    expect(coverText({ onHandCoverDays: 1, coverDays: 1, inbound: 0 })).toBe('1 day on hand')
  })
  it('handles bundles and products with no demand', () => {
    expect(withInboundText({ onHandCoverDays: 3, coverDays: 9, inbound: 0 })).toBe('9 days including stock on the way')
    expect(onHandText({ onHandCoverDays: null, coverDays: null, inbound: 5 })).toBeNull()
    expect(coverText({ onHandCoverDays: null, coverDays: null, inbound: 5 })).toBe('no sales expected')
  })
  it('counts the statuses that need attention', () => {
    expect(['Critical', 'Low Stock', 'Out of Stock', 'In Stock', 'Paused'].filter(needsAttention)).toHaveLength(3)
  })
})
