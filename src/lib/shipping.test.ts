import { describe, expect, it } from 'vitest'
import { canShip, cheapest, parcelBody, parcelProblem, parcels, statusOf, type ApiRate, type ParcelForm } from './shipping'

const EWAY = 50_000_00
const form: ParcelForm = { name: 'Meera Joshi', phone: '98200 12345', line1: '12 Lake View Road', line2: '', city: 'Jaipur', state: 'Rajasthan', pincode: '302001',
  weight: '400', length: '20', width: '15', height: '5', payment: 'cod', value: '349.50', ewayBill: '', remember: false }

describe('parcelProblem', () => {
  it('accepts a complete parcel and sends whole paise', () => {
    expect(parcelProblem(form, false, EWAY)).toBeNull()
    expect(parcelBody(form, EWAY)).toMatchObject({ value: 34950, weightG: 400, phone: '98200 12345', ewayBill: null })
  })
  it('asks for the phone only when none is saved', () => {
    expect(parcelProblem({ ...form, phone: '' }, false, EWAY)).toMatch(/mobile number/)
    expect(parcelProblem({ ...form, phone: '' }, true, EWAY)).toBeNull()
    expect(parcelBody({ ...form, phone: '' }, EWAY).phone).toBeNull()
  })
  it.each([['pincode', '02001'], ['weight', '0'], ['weight', '1.5'], ['length', '400'], ['payment', ''], ['value', '']] as const)('refuses %s %j', (k, v) => {
    expect(parcelProblem({ ...form, [k]: v } as ParcelForm, false, EWAY)).not.toBeNull()
  })
  it('needs an e-way bill from ₹50,000', () => {
    expect(parcelProblem({ ...form, value: '49999.99' }, false, EWAY)).toBeNull()
    expect(parcelProblem({ ...form, value: '50000' }, false, EWAY)).toMatch(/e-way/)
    expect(parcelProblem({ ...form, value: '50000', ewayBill: '123456789012' }, false, EWAY)).toBeNull()
  })
})

describe('orders and parcels', () => {
  const o = (id: string, parcelKey = id, channel = 'shopify') => ({ id, parcelKey, channel, status: 'confirmed', fulfilledBy: 'seller', issue: null as string | null })
  it('packs one order with two products once, and keeps channels apart', () => {
    expect(parcels([o('a', '9'), o('b', '9'), o('c'), o('d', '9', 'instagram')]).map((p) => p.rows.map((r) => r.id))).toEqual([['a', 'b'], ['c'], ['d']])
  })
  it('leaves out marketplaces with their own label, sent orders and oversold ones', () => {
    expect(canShip(o('a'))).toBe(true)
    for (const x of [o('a', 'a', 'amazon'), { ...o('a'), status: 'dispatched' }, { ...o('a'), issue: 'oversold' }, { ...o('a'), fulfilledBy: 'channel' }]) expect(canShip(x)).toBe(false)
  })
  it('finds the cheapest courier', () => {
    const r = (courierId: number, price: number) => ({ courierId, price }) as ApiRate
    expect(cheapest([r(1, 90), r(2, 60), r(3, 70)])?.courierId).toBe(2)
    expect(cheapest([])).toBeUndefined()
  })
  it('never calls an unclear booking booked', () => {
    expect(statusOf({ state: 'booking', stage: null, working: true, error: null }).text).toMatch(/Checking/)
    expect(statusOf({ state: 'booking', stage: null, working: false, error: 'x' }).tone).toBe('danger')
    expect(statusOf({ state: 'booked', stage: 'delivered', working: false, error: null }).text).toBe('Delivered')
  })
})
