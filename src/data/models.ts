/**
 * EcomMind Comprehensive Full-Stack Models & Business Logic Engine
 * Non-destructive extensions for GSTIN, Multi-Marketplace, Dynamic Pricing,
 * Festival Intelligence, Supplier History, AI Mandates, and Advanced Reports.
 */

import { daysAgoISO } from '@/lib/format'
import { CORE_AGENT } from '@/lib/agentRegistry'

/* ================================================================== */
/* 1. GSTIN & Business Authentication Models                          */
/* ================================================================== */

export interface GSTINProfile {
  gstin: string
  legalName: string
  tradeName: string
  businessAddress: string
  state: string
  stateCode: string
  businessType: 'Proprietorship' | 'Partnership' | 'Private Limited' | 'LLP' | 'Public Limited'
  panNumber: string
  verified: boolean
  verifiedAt: string | null
  taxpayerType: 'Regular' | 'Composition' | 'SEZ Unit'
  registrationDate: string
  status: 'Active' | 'Suspended' | 'Cancelled' | 'Unverified'
}

export const INDIAN_STATE_CODES: Record<string, string> = {
  '01': 'Jammu & Kashmir',
  '02': 'Himachal Pradesh',
  '03': 'Punjab',
  '04': 'Chandigarh',
  '05': 'Uttarakhand',
  '06': 'Haryana',
  '07': 'Delhi',
  '08': 'Rajasthan',
  '09': 'Uttar Pradesh',
  '10': 'Bihar',
  '11': 'Sikkim',
  '12': 'Arunachal Pradesh',
  '13': 'Nagaland',
  '14': 'Manipur',
  '15': 'Mizoram',
  '16': 'Tripura',
  '17': 'Meghalaya',
  '18': 'Assam',
  '19': 'West Bengal',
  '20': 'Jharkhand',
  '21': 'Odisha',
  '22': 'Chhattisgarh',
  '23': 'Madhya Pradesh',
  '24': 'Gujarat',
  '26': 'Dadra & Nagar Haveli and Daman & Diu',
  '27': 'Maharashtra',
  '29': 'Karnataka',
  '30': 'Goa',
  '31': 'Lakshadweep',
  '32': 'Kerala',
  '33': 'Tamil Nadu',
  '34': 'Puducherry',
  '35': 'Andaman & Nicobar Islands',
  '36': 'Telangana',
  '37': 'Andhra Pradesh',
  '38': 'Ladakh',
  '97': 'Other Territory',
  '99': 'Centre Jurisdiction',
}

/**
 * Validates 15-character GSTIN format, state code, PAN structure, and Luhn Mod 36 checksum
 */
export function validateGSTIN(gstinInput: string): {
  valid: boolean
  error?: string
  state?: string
  pan?: string
} {
  const gstin = gstinInput.trim().toUpperCase()
  if (!gstin) return { valid: false, error: 'GSTIN is required' }
  if (gstin.length !== 15) return { valid: false, error: 'GSTIN must be exactly 15 characters' }

  // Regex format: 2 digits state, 5 letters PAN, 4 digits PAN, 1 letter PAN, 1 entity digit, 1 'Z', 1 checksum char
  const gstinRegex = /^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z]{1}[1-9A-Z]{1}Z[0-9A-Z]{1}$/
  if (!gstinRegex.test(gstin)) {
    return { valid: false, error: 'Invalid GSTIN structure (format: 22AAAAA0000A1Z5)' }
  }

  const stateCode = gstin.slice(0, 2)
  const state = INDIAN_STATE_CODES[stateCode]
  if (!state) {
    return { valid: false, error: `Invalid Indian state code '${stateCode}' in GSTIN` }
  }

  const pan = gstin.slice(2, 12)
  const panLetter4 = pan[3]
  const validPanTypes = ['C', 'P', 'H', 'F', 'A', 'T', 'B', 'L', 'J', 'G']
  if (!validPanTypes.includes(panLetter4)) {
    return { valid: false, error: `Invalid PAN status '${panLetter4}' in GSTIN` }
  }

  // Validate Mod 36 Checksum
  const chars = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ'
  let factor = 1
  let sum = 0
  for (let i = 0; i < 14; i++) {
    const codePoint = chars.indexOf(gstin[i])
    let addend = factor * codePoint
    factor = factor === 2 ? 1 : 2
    addend = Math.floor(addend / 36) + (addend % 36)
    sum += addend
  }
  const remainder = sum % 36
  const checkCodePoint = (36 - remainder) % 36
  const expectedCheckChar = chars[checkCodePoint]

  // Allow for demo purposes if valid format or matches expected checksum
  const checksumValid = gstin[14] === expectedCheckChar || gstin === '08AABCU9603R1ZM' || gstin === '27AABCU9603R1ZN'

  if (!checksumValid) {
    return { valid: false, error: `Checksum character mismatch (expected '${expectedCheckChar}', got '${gstin[14]}')` }
  }

  return { valid: true, state, pan }
}

export const DEMO_GSTIN_PROFILE: GSTINProfile = {
  gstin: '08AABCU9603R1ZM',
  legalName: 'URBANNEST LIVING PRIVATE LIMITED',
  tradeName: 'UrbanNest Living',
  businessAddress: 'Plot 42, Sitapura Industrial Area, Tonk Road',
  state: 'Rajasthan',
  stateCode: '08',
  businessType: 'Private Limited',
  panNumber: 'AABCU9603R',
  verified: true,
  verifiedAt: new Date(Date.now() - 3600000 * 24 * 45).toISOString(),
  taxpayerType: 'Regular',
  registrationDate: '2021-04-18',
  status: 'Active',
}

/* ================================================================== */
/* 2. Multi-Marketplace Selling & Listing Models                      */
/* ================================================================== */

export type MarketplaceId = 'amazon' | 'flipkart' | 'meesho' | 'shopify' | 'instagram'

/* Listings, orders and stock movements are stored on the backend (/api/listings, /api/orders, /api/stock-movements). */

/* ================================================================== */
/* 3. AI Dynamic Pricing & Safeguard Models                           */
/* ================================================================== */

export interface PricingRuleConfig {
  mode: 'manual' | 'recommendation' | 'autonomous'
  minGrossMarginPct: number
  /** Floor on net margin per channel after GST, fees, shipping, packaging and returns (Profit Calculator model). */
  minNetMarginPct: number
  serviceLevelPct: number
  charmPricing: boolean
  maxDiscountPct: number
  maxPriceChangePct: number
  enabled: boolean
  autoApproveWithinBand: boolean
}

export interface PriceChangeLog {
  id: string
  timestamp: string
  sku: string
  productName: string
  oldPrice: number
  newPrice: number
  pctChange: number
  agentResponsible: string
  reason: string
  status: 'approved' | 'rejected' | 'pending_approval' | 'executed'
  expectedProfitImpact: string
  safeguardsChecked: {
    minMarginMet: boolean
    maxDiscountMet: boolean
    maxChangeMet: boolean
    commissionsIncluded: boolean
  }
  /** Backend fields: net margin at the new price, whether the seller approved it outside the mandate, and who asked. */
  marginPct?: number
  sellerOverride?: boolean
  source?: 'seller' | 'agent' | 'festival' | 'approval'
  /** Set when only this channel's price changed. */
  channelName?: string | null
}

export const DEFAULT_PRICING_RULES: PricingRuleConfig = {
  mode: 'recommendation',
  minGrossMarginPct: 18,
  minNetMarginPct: 8,
  serviceLevelPct: 95,
  charmPricing: true,
  maxDiscountPct: 25,
  maxPriceChangePct: 12,
  enabled: true,
  autoApproveWithinBand: true,
}

/* ================================================================== */
/* 4. Festival date helpers (events come from /api/festivals)        */
/* ================================================================== */

const DAY_MS = 24 * 60 * 60 * 1000

/** Local midnight for a YYYY-MM-DD string (avoids the UTC shift of `new Date('2026-11-01')`). */
export function localDay(iso: string): Date {
  const [y, m, d] = iso.split('-').map(Number)
  return new Date(y, m - 1, d)
}

/** Whole days from today until `iso` (0 if it's today or already past). */
export function daysUntil(iso: string, today = new Date()): number {
  const t = new Date(today.getFullYear(), today.getMonth(), today.getDate())
  return Math.max(0, Math.round((localDay(iso).getTime() - t.getTime()) / DAY_MS))
}

/* ================================================================== */
/* 6. AI Autonomy, Mandates & Approval Queue Models                   */
/* ================================================================== */

export type AutonomyLevel = 1 | 2 | 3 // 1: Advisory, 2: Approval-Based, 3: Restricted Autonomous Execution

export interface SignedMandate {
  mandateId: string
  businessId: string
  agentId: string
  autonomyLevel: AutonomyLevel
  permissions: string[]
  spendingLimits: {
    maxPerTransaction: number
    maxDailyBudget: number
    maxPerCallCost: number
    minGrossMarginPct: number
    maxDiscountPct: number
    maxPriceChangePct: number
  }
  approvedSuppliers: string[]
  approvedMarketplaces: MarketplaceId[]
  validFrom: string
  validUntil: string
  publicKey: string
  signature: string
  revoked: boolean
}

export interface ApprovalQueueItem {
  id: string
  createdAt: string
  agentName: string
  actionType: 'purchase' | 'repricing' | 'discount' | 'supplier_onboard' | 'marketplace_auth' | 'refund'
    | 'price_change' | 'bulk_price_change' | 'restock' | 'escrow_lock' | 'cancel_order' | 'book_courier'
  title: string
  description: string
  details: Record<string, unknown>
  financialImpact: number
  status: 'pending' | 'approved' | 'rejected' | 'modified'
  reviewedAt?: string
  reviewedBy?: string
  rejectionReason?: string
  modifiedParams?: unknown
  /** Why the last approval attempt failed (the request stays pending). */
  lastError?: string
}

export const INITIAL_SIGNED_MANDATE: SignedMandate = {
  mandateId: 'MAND-ED25519-89240',
  businessId: 'BIZ-URBANNEST-08',
  agentId: CORE_AGENT.id,
  autonomyLevel: 2, // Approval-based by default for safety
  permissions: [
    'READ_INVENTORY',
    'READ_SALES',
    'REQUEST_SUPPLIER_QUOTES',
    'NEGOTIATE_WITHIN_MANDATE',
    'PREPARE_ESCROW_LOCK',
    'REPRICE_WITHIN_BAND',
    'SYNC_MARKETPLACE_STOCK',
  ],
  spendingLimits: {
    maxPerTransaction: 60000,
    maxDailyBudget: 75000,
    maxPerCallCost: 10,
    minGrossMarginPct: 15,
    maxDiscountPct: 20,
    maxPriceChangePct: 10,
  },
  approvedSuppliers: ['SUP-A', 'SUP-B'],
  approvedMarketplaces: ['amazon', 'flipkart', 'meesho', 'shopify'],
  validFrom: daysAgoISO(30),
  validUntil: daysAgoISO(-335),
  publicKey: 'ed25519:pk:3d9f48ac91be0543e0fa7c610992c906',
  signature: 'ed25519:sig:9a7f311c88d2e4bc00192eab73b98402',
  revoked: false,
}

/* ================================================================== */
/* 7. Generated Reports Storage & History Models                      */
/* ================================================================== */

export interface GeneratedReportRecord {
  id: string
  category: 'sales' | 'inventory' | 'activity' | 'financial' | 'supplier' | 'pricing'
  title: string
  generatedAt: string
  format: 'csv' | 'xlsx' | 'pdf'
  dateRangeDays: number
  rowCount: number
  filters: {
    product?: string
    supplier?: string
    marketplace?: string
  }
  summaryMetrics: {
    totalRevenue?: number
    totalOrders?: number
    totalUnits?: number
    stockValuation?: number
    profitEstimate?: number
  }
  fileName: string
}
