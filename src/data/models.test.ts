import { describe, expect, it } from 'vitest'
import { daysUntil, rollFestivalDates } from './models'

const ev = (id: string, startDate: string, endDate: string) => ({ id, startDate, endDate })

describe('rollFestivalDates', () => {
  const today = new Date(2026, 10, 19) // 19 Nov 2026

  it('moves an event that has ended to its next occurrence', () => {
    const [diwali] = rollFestivalDates([ev('diwali', '2026-11-01', '2026-11-05')], today)
    expect(diwali).toMatchObject({ startDate: '2027-11-01', endDate: '2027-11-05' })
  })

  it('keeps upcoming and running events where they are, sorted by start', () => {
    const out = rollFestivalDates([ev('xmas', '2026-12-22', '2027-01-02'), ev('sale', '2026-11-15', '2026-11-20')], today)
    expect(out.map((e) => e.id)).toEqual(['sale', 'xmas'])
    expect(out[0].startDate).toBe('2026-11-15')
  })

  it('rolls a year-old Dec–Jan event so it shows as running in January', () => {
    const jan = new Date(2027, 0, 1)
    const [xmas] = rollFestivalDates([ev('xmas', '2025-12-22', '2026-01-02')], jan)
    expect(xmas).toMatchObject({ startDate: '2026-12-22', endDate: '2027-01-02' })
    expect(daysUntil(xmas.startDate, jan)).toBe(0)
    expect(daysUntil(xmas.endDate, jan)).toBe(1)
  })

  it('counts whole days in local time', () => {
    expect(daysUntil('2026-12-22', today)).toBe(33)
    expect(daysUntil('2026-11-01', today)).toBe(0) // past dates never go negative
  })
})
