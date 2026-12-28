/** Couriers booked on the seller's own Shiprocket account: what the API sends, and the small rules the screens share. */

export type ShipmentState = 'draft' | 'approval' | 'ready' | 'booking' | 'booked' | 'cancelling' | 'cancelled'
export type ShipmentStage = 'waiting' | 'moving' | 'out' | 'attempt' | 'coming_back' | 'delivered' | 'back' | 'lost'

export interface ApiShipment {
  id: string; orderId: string; orderIds: string[]; channelName: string; state: ShipmentState; stage: ShipmentStage | null; label: string | null
  courier: string | null; awb: string | null; trackUrl: string | null
  /** paise: price = agreed to, charge = what Shiprocket really took */
  price: number | null; charge: number | null
  city: string | null; pincode: string | null; phoneLast4: string | null; weightG: number | null; payment: 'prepaid' | 'cod' | null; value: number | null
  pickup: 'wanted' | 'asked' | 'failed' | null; pickupOn: string | null; error: string | null
  /** EcomMind is still doing something, so look again soon */
  working: boolean; closed: boolean; canCancel: boolean
  bookedAt: string | null; lastEventAt: string | null; checkedAt: string | null; createdAt: string
}
export interface ApiCourierAccount { status: 'active' | 'reconnect'; login: string | null; pickupName: string | null; pickupPincode: string | null; pickupCity: string | null; updates: boolean; error: string | null }
export interface ApiShipping {
  available: boolean; openToAll: boolean; account: ApiCourierAccount | null; canUpdate: boolean; shipments: ApiShipment[]; mostAtOnce: number
  totals: { parcels: number; charged: number }; budgetLeft: number; maxOrderValue: number
}
export interface ApiCourierLive { balance: number; pickups: { name: string; city: string; pincode: string; chosen: boolean }[] }
export interface ApiRate { courierId: number; name: string; price: number; days: number | null; by: string | null; rating: number | null; chargedG: number | null; returnPrice: number | null; recommended: boolean }
export interface ApiQuote {
  orderId: string; productName: string; city: string | null; pincode: string | null; couriers: ApiRate[]
  code?: 'blocked' | 'booked' | 'details' | 'none' | 'busy' | 'refused'; problem: string | null; waitingForCustomer: boolean
}
export interface ApiParcel {
  orderId: string; externalOrderId: string | null; channelName: string; items: { name: string; sku: string; quantity: number }[]; blocked: string | null
  parcel: { weightG: number | null; lengthCm: number | null; widthCm: number | null; heightCm: number | null; missing: string[] }
  payment: 'prepaid' | 'cod' | null; value: number; waitingForCustomer: boolean; ewayBill: string | null; ewayFrom: number
  address: { name: string; line1: string; line2: string; city: string; state: string; pincode: string; phoneLast4: string | null }
  shipment: ApiShipment | null
}

/** Marketplaces that give the seller a shipping label of their own. */
export const OWN_LABELS = ['amazon', 'flipkart', 'meesho']

type Tone = 'neutral' | 'success' | 'warning' | 'danger' | 'brand'
const STAGES: Record<ShipmentStage, [string, Tone]> = {
  waiting: ['Waiting for pickup', 'brand'], moving: ['On its way', 'brand'], out: ['Out for delivery', 'brand'], attempt: ['Delivery failed', 'warning'],
  coming_back: ['Coming back', 'warning'], delivered: ['Delivered', 'success'], back: ['Sent back', 'neutral'], lost: ['Lost or damaged', 'danger'],
}

export function statusOf(s: Pick<ApiShipment, 'state' | 'stage' | 'working' | 'error'>): { text: string; tone: Tone } {
  switch (s.state) {
    case 'draft': return s.error ? { text: 'Not booked', tone: 'warning' } : { text: 'Ready to book', tone: 'neutral' }
    case 'approval': return { text: 'Waiting for your approval', tone: 'warning' }
    case 'ready': return { text: 'Booking…', tone: 'brand' }
    case 'booking': return s.working ? { text: 'Checking the booking…', tone: 'warning' } : { text: 'Check this booking', tone: 'danger' }
    case 'cancelling': return { text: 'Cancelling…', tone: 'warning' }
    case 'cancelled': return { text: 'Courier cancelled', tone: 'neutral' }
    case 'booked': {
      const [text, tone] = STAGES[s.stage ?? 'waiting']
      return { text, tone }
    }
  }
}

export const cheapest = (rates: ApiRate[]): ApiRate | undefined => rates.reduce<ApiRate | undefined>((best, r) => (!best || r.price < best.price ? r : best), undefined)

/** One entry per parcel: a store's order with several products is packed and sent once. */
export function parcels<T extends { id: string; channel: string; parcelKey: string }>(orders: T[]): { first: T; rows: T[] }[] {
  const found = new Map<string, { first: T; rows: T[] }>()
  for (const o of orders) {
    const key = `${o.channel}:${o.parcelKey}`
    const seen = found.get(key)
    if (seen) seen.rows.push(o)
    else found.set(key, { first: o, rows: [o] })
  }
  return [...found.values()]
}

/** Whether an order can be sent with a courier the seller books here. */
export const canShip = (o: { channel: string; status: string; fulfilledBy: string; issue: string | null }) =>
  !OWN_LABELS.includes(o.channel) && o.status === 'confirmed' && o.fulfilledBy !== 'channel' && o.issue !== 'oversold'

export interface ParcelForm {
  name: string; phone: string; line1: string; line2: string; city: string; state: string; pincode: string
  weight: string; length: string; width: string; height: string; payment: '' | 'prepaid' | 'cod'; value: string; ewayBill: string; remember: boolean
}

const whole = (s: string, most: number) => /^\d+$/.test(s.trim()) && Number(s) >= 1 && Number(s) <= most

/** The first thing to correct in the form, or null. ``hasPhone``: a number is already saved for this parcel. */
export function parcelProblem(f: ParcelForm, hasPhone: boolean, ewayFrom: number): string | null {
  const value = Math.round(Number(f.value) * 100)
  if (f.name.trim().length < 2) return 'Enter the customer’s name.'
  if (!f.phone.trim() && !hasPhone) return 'Enter the customer’s mobile number. The courier calls it.'
  if (f.phone.trim() && f.phone.replace(/\D/g, '').length < 10) return 'Enter a 10-digit mobile number.'
  if (f.line1.trim().length < 5) return 'Enter the house number and street.'
  if (f.city.trim().length < 2) return 'Enter the city.'
  if (f.state.trim().length < 2) return 'Enter the state.'
  if (!/^[1-9]\d{5}$/.test(f.pincode.trim())) return 'Enter a 6-digit pincode.'
  if (!whole(f.weight, 100_000)) return 'Enter the packed weight in whole grams.'
  if (![f.length, f.width, f.height].every((x) => whole(x, 300))) return 'Enter the length, width and height in whole centimetres.'
  if (!f.payment) return 'Say whether the customer pays cash on delivery.'
  if (!(value >= 100)) return f.payment === 'cod' ? 'Enter the cash to collect.' : 'Enter what the goods are worth.'
  if (value >= ewayFrom && !/^(\d{12}|\d{14})$/.test(f.ewayBill.trim())) return 'Goods worth ₹50,000 or more need an e-way bill number.'
  return null
}

export function parcelBody(f: ParcelForm, ewayFrom: number) {
  const value = Math.round(Number(f.value) * 100)
  return {
    name: f.name.trim(), phone: f.phone.trim() || null, line1: f.line1.trim(), line2: f.line2.trim(), city: f.city.trim(), state: f.state.trim(), pincode: f.pincode.trim(),
    weightG: Number(f.weight), lengthCm: Number(f.length), widthCm: Number(f.width), heightCm: Number(f.height),
    payment: f.payment, value, ewayBill: value >= ewayFrom ? f.ewayBill.trim() : null, remember: f.remember,
  }
}
