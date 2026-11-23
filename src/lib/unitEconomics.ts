/**
 * Per-unit economics of selling on one marketplace (money in rupees).
 *
 * Same model as a recorded order on the backend (services/orders.py): commission
 * as a % of the order value plus a fixed fee per order, GST included in the
 * selling price, per-unit shipping and packaging. Returns are an extra line: a
 * returned unit loses its packaging and pays shipping both ways.
 */
export interface UnitEconomics {
  price: number; gst: number; commission: number; shipping: number; packaging: number; returns: number; cost: number
  net: number; marginPct: number; breakEven: number | null; targetPrice: number | null
}

/** Per-unit economics for one channel. Money in rupees. */
export function unitEconomics(o: {
  price: number; cost: number; commissionPct: number; fixedFee: number; shipping: number; packaging: number
  gstPct: number; returnRatePct: number; targetMarginPct: number
}): UnitEconomics {
  const gstShare = o.gstPct / (100 + o.gstPct) // GST is inside the selling price
  const gst = o.price * gstShare
  const commission = (o.price * o.commissionPct) / 100 + o.fixedFee
  // A returned unit loses its outbound shipping and packaging, plus the trip back.
  const returns = (o.returnRatePct / 100) * (2 * o.shipping + o.packaging)
  const fixedCosts = o.cost + o.fixedFee + o.shipping + o.packaging + returns
  const net = o.price - gst - commission - o.shipping - o.packaging - returns - o.cost
  const keep = 1 - gstShare - o.commissionPct / 100 // share of each rupee of price left after GST and commission
  const solve = (marginPct: number) => {
    const k = keep - marginPct / 100
    return k > 0 ? fixedCosts / k : null
  }
  return {
    price: o.price, gst, commission, shipping: o.shipping, packaging: o.packaging, returns, cost: o.cost,
    net, marginPct: o.price > 0 ? (net / o.price) * 100 : 0, breakEven: solve(0), targetPrice: solve(o.targetMarginPct),
  }
}
