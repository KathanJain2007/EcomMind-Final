/**
 * Per-unit economics of selling on one marketplace (money in rupees).
 *
 * Same model as the backend (services/unit_economics.py), which the P&L, channel
 * prices and pricing guardrails use: commission as a % of the order value plus a
 * fixed fee per order, GST included in the selling price, per-unit shipping and
 * packaging. A returned unit is refunded, so its margin is lost, and it pays
 * shipping back; the fixed fee, outbound shipping and packaging are already spent.
 *
 * Some channels charge no commission up to a price limit (₹1,000 on Amazon), so a price just above the limit
 * can earn less than one just below it. feeCases.json holds answers both versions must give.
 */
export interface UnitEconomics {
  price: number; gst: number; commission: number; shipping: number; packaging: number; returns: number; cost: number
  /** The commission % that applied at this price. */
  commissionPct: number
  net: number; marginPct: number; breakEven: number | null; targetPrice: number | null
}

/** The commission % on one unit sold at `price`: none up to and including the channel's limit, if it has one. */
export function commissionRate(price: number, commissionPct: number, zeroCommissionUpTo: number | null | undefined): number {
  return zeroCommissionUpTo != null && price <= zeroCommissionUpTo ? 0 : commissionPct
}

/** Per-unit economics for one channel. Money in rupees. */
export function unitEconomics(o: {
  price: number; cost: number; commissionPct: number; zeroCommissionUpTo?: number | null; fixedFee: number; shipping: number; packaging: number
  gstPct: number; returnRatePct: number; targetMarginPct: number
}): UnitEconomics {
  const gstShare = o.gstPct / (100 + o.gstPct) // GST is inside the selling price
  const gst = o.price * gstShare
  const pct = commissionRate(o.price, o.commissionPct, o.zeroCommissionUpTo)
  const commission = (o.price * pct) / 100 + o.fixedFee
  const rate = o.returnRatePct / 100
  const keep = (at: number) => 1 - gstShare - commissionRate(at, o.commissionPct, o.zeroCommissionUpTo) / 100 // share of each rupee of price left after GST and commission
  const returns = rate * (Math.max(0, o.price * keep(o.price) - o.cost) + o.shipping)
  const net = o.price - gst - commission - o.shipping - o.packaging - returns - o.cost
  // At any price that covers its costs the refunded margin is positive, so the max() above drops out.
  const fixedCosts = (1 - rate) * o.cost + o.fixedFee + o.shipping + o.packaging + rate * o.shipping
  // The commission is constant on each side of the limit, so solve each side on its own; the lower price wins.
  const solve = (marginPct: number) => {
    const lowest = (at: number) => {
      const k = (1 - rate) * keep(at) - marginPct / 100
      return k > 0 ? fixedCosts / k : null
    }
    const limit = o.zeroCommissionUpTo
    const below = limit != null ? lowest(limit) : null
    return below != null && below <= limit! ? below : lowest(Infinity)
  }
  return {
    price: o.price, gst, commission, commissionPct: pct, shipping: o.shipping, packaging: o.packaging, returns, cost: o.cost,
    net, marginPct: o.price > 0 ? (net / o.price) * 100 : 0, breakEven: solve(0), targetPrice: solve(o.targetMarginPct),
  }
}
