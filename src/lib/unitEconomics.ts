/**
 * Per-unit economics of selling on one marketplace (money in rupees).
 *
 * Same model as the backend (services/unit_economics.py), which the P&L, channel
 * prices and pricing guardrails use: commission as a % of the order value plus a
 * fixed fee per order, GST included in the selling price, per-unit shipping and
 * packaging. A returned unit is refunded, so its margin is lost, and it pays
 * shipping back; the fixed fee, outbound shipping and packaging are already spent.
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
  const rate = o.returnRatePct / 100
  const keep = 1 - gstShare - o.commissionPct / 100 // share of each rupee of price left after GST and commission
  const returns = rate * (Math.max(0, o.price * keep - o.cost) + o.shipping)
  const net = o.price - gst - commission - o.shipping - o.packaging - returns - o.cost
  // At any price that covers its costs the refunded margin is positive, so the max() above drops out.
  const fixedCosts = (1 - rate) * o.cost + o.fixedFee + o.shipping + o.packaging + rate * o.shipping
  const solve = (marginPct: number) => {
    const k = (1 - rate) * keep - marginPct / 100
    return k > 0 ? fixedCosts / k : null
  }
  return {
    price: o.price, gst, commission, shipping: o.shipping, packaging: o.packaging, returns, cost: o.cost,
    net, marginPct: o.price > 0 ? (net / o.price) * 100 : 0, breakEven: solve(0), targetPrice: solve(o.targetMarginPct),
  }
}
