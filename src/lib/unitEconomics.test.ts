import { describe, expect, it } from 'vitest'
import cases from './feeCases.json'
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

  it('charges returns as the refunded margin plus shipping back', () => {
    const e = unitEconomics({ ...earbudsOnAmazon, returnRatePct: 10 })
    const refunded = 1499 - (1499 * 18) / 118 - 1499 * 0.145 - 780
    expect(e.returns).toBeCloseTo(0.1 * (refunded + 45), 6)
    expect(e.net).toBeCloseTo(unitEconomics(earbudsOnAmazon).net - e.returns, 6)
    expect(unitEconomics({ ...earbudsOnAmazon, returnRatePct: 10, price: e.breakEven! }).net).toBeCloseTo(0, 6)
    expect(unitEconomics({ ...earbudsOnAmazon, returnRatePct: 10, price: e.targetPrice! }).marginPct).toBeCloseTo(15, 6)
  })

  it('does not turn a loss-making sale into a gain when it is returned', () => {
    expect(unitEconomics({ ...earbudsOnAmazon, price: 500, returnRatePct: 10 }).returns).toBeCloseTo(4.5, 6)
  })

  it('reports an unreachable margin instead of a negative price', () => {
    // GST (≈15.25% of price) + 14.5% commission + 75% margin leaves nothing to cover costs.
    expect(unitEconomics({ ...earbudsOnAmazon, targetMarginPct: 75 }).targetPrice).toBeNull()
  })
})

// Expected answers were worked out separately; backend/tests/test_fee_tiers.py checks the same file.
describe('fee cases shared with the backend', () => {
  it.each(cases)('$name', (c) => {
    const e = unitEconomics({
      price: c.price / 100, cost: c.cost / 100, commissionPct: c.commissionPct, fixedFee: c.fixedFee / 100,
      zeroCommissionUpTo: c.zeroCommissionUpTo == null ? null : c.zeroCommissionUpTo / 100,
      shipping: c.shipping / 100, packaging: c.packaging / 100, gstPct: c.gstPct, returnRatePct: c.returnRatePct, targetMarginPct: c.targetMarginPct,
    })
    const paise = (v: number | null) => (v == null ? null : Math.ceil(v * 100 - 1e-6))
    expect(e.commission * 100).toBeCloseTo(c.expected.fees, 3)
    expect(e.net * 100).toBeCloseTo(c.expected.net, 3)
    expect(paise(e.breakEven)).toBe(c.expected.breakEven)
    expect(paise(e.targetPrice)).toBe(c.expected.targetPrice)
  })
})
