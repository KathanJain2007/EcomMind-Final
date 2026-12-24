/**
 * Titles and descriptions for every public route. Read at runtime (useDocumentMeta) and at build
 * time (the prerender step in vite.config.ts writes a static <head> per route for crawlers and
 * link previews), so both always agree. No imports: the build step loads this file directly.
 */
/** The production address. Change it here when EcomMind moves to its own domain. */
export const SITE_URL = 'https://ecommind-ten.vercel.app'
export const SITE_NAME = 'EcomMind'
export const OG_IMAGE = '/og-image.png'

export interface RouteMeta {
  path: string
  title: string
  description: string
  /** Listed in sitemap.xml. */
  indexed: boolean
  changefreq?: 'weekly' | 'monthly' | 'yearly'
  priority?: number
}

export const PUBLIC_ROUTES: RouteMeta[] = [
  {
    path: '/', indexed: true, changefreq: 'weekly', priority: 1,
    title: 'EcomMind: restock on time, price for profit, sell everywhere',
    description: 'EcomMind is an AI operating system for Indian e-commerce sellers. It tells you what to reorder and from whom, prices for net margin on every marketplace and negotiates with suppliers, within limits you set.',
  },
  {
    path: '/pricing', indexed: true, changefreq: 'monthly', priority: 0.8,
    title: 'Pricing · EcomMind',
    description: 'EcomMind Growth Plan is free during early access. Specialist AI agents are pay-per-call, from ₹1 a call, paid from your wallet within limits you set.',
  },
  {
    path: '/about', indexed: true, changefreq: 'monthly', priority: 0.5,
    title: 'About · EcomMind',
    description: 'Why EcomMind exists: an AI agent that handles restocking, pricing and supplier negotiation for Indian online sellers, always inside the seller’s mandate.',
  },
  {
    path: '/security', indexed: true, changefreq: 'monthly', priority: 0.5,
    title: 'Data & Security · EcomMind',
    description: 'How EcomMind protects seller data, what it stores and why, your rights under India’s Digital Personal Data Protection Act, and what in EcomMind is simulated today.',
  },
  {
    path: '/download', indexed: true, changefreq: 'monthly', priority: 0.6,
    title: 'Desktop app for Mac and Windows · EcomMind',
    description: 'Use EcomMind in its own window on Mac or Windows, with the same account and data as the website.',
  },
  {
    path: '/contact', indexed: true, changefreq: 'yearly', priority: 0.4,
    title: 'Contact · EcomMind',
    description: 'Contact the EcomMind team about your account, your data or partnerships.',
  },
  {
    path: '/privacy', indexed: true, changefreq: 'yearly', priority: 0.3,
    title: 'Privacy Policy · EcomMind',
    description: 'What personal data EcomMind collects, why, how long it keeps it and how to exercise your rights under India’s DPDP Act.',
  },
  {
    path: '/terms', indexed: true, changefreq: 'yearly', priority: 0.3,
    title: 'Terms of Service · EcomMind',
    description: 'The terms for using EcomMind, including what the simulated wallet and escrow can and cannot do.',
  },
  {
    path: '/login', indexed: false,
    title: 'Sign in · EcomMind',
    description: 'Sign in to EcomMind, or try the live demo with sample data.',
  },
  {
    path: '/desktop-login', indexed: false,
    title: 'Sign in to the desktop app · EcomMind',
    description: 'Continue to the EcomMind desktop app with Google.',
  },
  {
    path: '/register', indexed: false,
    title: 'Create your free account · EcomMind',
    description: 'Create a free EcomMind account with any email address or Google.',
  },
]

export function metaFor(path: string): RouteMeta | undefined {
  return PUBLIC_ROUTES.find((r) => r.path === path)
}

export const absoluteUrl = (path: string) => `${SITE_URL.replace(/\/$/, '')}${path === '/' ? '/' : path}`
