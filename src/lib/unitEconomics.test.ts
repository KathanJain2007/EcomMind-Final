import { describe, expect, it } from 'vitest'
import { unitEconomics } from './unitEconomics'

const earbudsOnAmazon = {
  price: 1499, cost: 780, commissionPct: 14.5, fixedFee: 25, shipping: 45, packaging: 15, gstPct: 18, returnRatePct: 0, targetMarginPct: 15,
}

describe('unitEconomics', () => {
  it('matches the net profit the backend records for the same order', () => {
    // backend/app/services/orders.py: 149900 − 22866 GST − 78000 cost − 24236 commission − 4500 − 1500 = 18798 paise
    const e = unitEconomics(earbudsOnAmazon)
    expect(e.gst).toBeCloseTo(228.66, 2)
    expect(e.commission).toBeCloseTo(242.355, 3)
    expect(e.net).toBeCloseTo(187.98, 1)
    expect(e.marginPct).toBeCloseTo((e.net / 1499) * 100, 6)
  })

  it('finds the break-even price and the price for a target margin', () => {
    const e = unitEconomics(earbudsOnAmazon)
    expect(e.breakEven).not.toBeNull()
    expect(unitEconomics({ ...earbudsOnAmazon, price: e.breakEven! }).net).toBeCloseTo(0, 6)
    const atTarget = unitEconomics({ ...earbudsOnAmazon, price: e.targetPrice! })
    expect(atTarget.marginPct).toBeCloseTo(15, 6)
  })

  it('charges returns as two shipping legs plus packaging', () => {
    const e = unitEconomics({ ...earbudsOnAmazon, returnRatePct: 10 })
    expect(e.returns).toBeCloseTo(0.1 * (2 * 45 + 15), 6)
    expect(e.net).toBeCloseTo(unitEconomics(earbudsOnAmazon).net - 10.5, 6)
  })

  it('reports an unreachable margin instead of a negative price', () => {
    // GST (≈15.25% of price) + 14.5% commission + 75% margin leaves nothing to cover costs.
    expect(unitEconomics({ ...earbudsOnAmazon, targetMarginPct: 75 }).targetPrice).toBeNull()
  })
})
