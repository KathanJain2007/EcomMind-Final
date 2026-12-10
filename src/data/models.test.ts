import { describe, expect, it } from 'vitest'
import { daysUntil, localDay } from './models'

describe('festival date helpers', () => {
  const today = new Date(2026, 10, 19) // 19 Nov 2026

  it('reads YYYY-MM-DD as local midnight', () => {
    expect(localDay('2027-10-29')).toEqual(new Date(2027, 9, 29))
  })

  it('counts whole days in local time', () => {
    expect(daysUntil('2026-12-22', today)).toBe(33)
    expect(daysUntil('2026-11-01', today)).toBe(0) // past dates never go negative
  })
})
