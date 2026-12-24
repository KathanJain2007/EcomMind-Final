import { LOGISTICS_QUOTES, PRODUCTS, RETURNS_BY_PINCODE, SUPPLIER_QUOTES, SUPPLIERS, salesInRange } from '@/data/demo'

const SAMPLE_CHANNELS = ['Amazon', 'Flipkart', 'Meesho', 'Shopify', 'Instagram']

/** Generates realistic sample rows for each importable dataset (used for samples + quick-fill). */
export function downloadSampleRows(slotKey: string): Record<string, string>[] {
  switch (slotKey) {
    case 'products':
      return PRODUCTS.map((p) => ({
        sku: p.sku, name: p.name, category: p.category, price: String(p.price),
        cost: String(p.cost), stock: String(p.stock), avg_daily_sales: String(p.avgDailySales),
      }))
    case 'sales':
      // One row per day, SKU and channel; the last rows leave channel blank to show how Unassigned works.
      return salesInRange(14).slice(0, 70).map((r, i) => ({
        date: r.date, sku: r.sku, units: String(r.units), channel: i >= 64 ? '' : SAMPLE_CHANNELS[i % SAMPLE_CHANNELS.length],
      }))
    case 'returns':
      return RETURNS_BY_PINCODE.map((r) => ({
        pincode: r.pincode, sku: r.sku, orders: String(r.orders), returns: String(r.returns),
      }))
    case 'suppliers':
      return SUPPLIER_QUOTES.map((q) => ({
        supplier: SUPPLIERS.find((s) => s.id === q.supplierId)?.name.split('—')[0].trim() ?? q.supplierId,
        sku: q.sku, unit_price: String(q.unitPrice), delivery_days: String(q.deliveryDays), moq: String(q.moq), available_qty: String(q.available),
      }))
    case 'logistics':
      return LOGISTICS_QUOTES.map((q) => ({
        courier: q.courier, cost_per_500g: String(q.costPer500g), eta_days: String(q.etaDays),
      }))
    case 'orders':
      // Made-up orders that show the layout; replace them with your own.
      return PRODUCTS.slice(0, 4).map((p, i) => ({
        order_id: `SAMPLE-${1001 + i}`, date: `2026-12-${10 + i}`, sku: p.sku, units: String(1 + (i % 2)), channel: SAMPLE_CHANNELS[i],
        revenue: String(p.price * (1 + (i % 2))), status: i === 3 ? 'shipped' : 'delivered', payment_method: i % 2 ? 'COD' : 'Prepaid', pincode: ['560001', '110001', '400001', '600001'][i],
      }))
    case 'order_returns':
      return [{ order_id: 'SAMPLE-1002', channel: 'Flipkart', sku: 'YOG-002', return_date: '2026-12-16', return_type: 'customer return' }]
    case 'settlements':
      // Replace the order numbers with the marketplace order numbers on your recorded orders.
      return [
        { order_id: '408-1234567-1234567', channel: 'Amazon', settlement_id: 'SETTLE-001', settlement_date: '2026-12-15', sale_amount: '1499', commission: '217.36', fixed_fee: '25', shipping_fee: '45', other_fee: '0', gst_on_fees: '51.72', tcs: '6.35', tds: '1.50', net_payout: '1152.07' },
        { order_id: 'OD123456789012345', channel: 'Flipkart', settlement_id: 'NEFT-002', settlement_date: '2026-12-16', sale_amount: '899', commission: '107.88', fixed_fee: '20', shipping_fee: '45', other_fee: '0', gst_on_fees: '31.12', tcs: '3.81', tds: '0.90', net_payout: '690.29' },
      ]
    case 'mandate':
      return [
        { daily_budget: '75000', max_order_value: '60000', max_per_call_cost: '10' },
      ]
    default:
      return []
  }
}
