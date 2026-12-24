/**
 * The first screen's words, shared by Hero.tsx and the build step that writes the same first
 * screen into index.html (scripts/seoPlugin.ts), so the static copy and the app never disagree.
 * No imports: the build step loads this file directly.
 */
export const HERO = {
  eyebrow: 'For sellers on Amazon, Flipkart, Meesho, Shopify & Instagram',
  titleLead: 'Restock before you run out.',
  titleAccent: 'Price for real profit.',
  sub: 'EcomMind’s AI agent tells you what to reorder and from which supplier, prices every listing for net margin after fees and shipping, and negotiates supplier quotes, all inside limits you approve.',
  primaryCta: 'Try the live demo',
  secondaryCta: 'Create free account',
  downloadCta: 'Download for Mac or Windows',
  note: 'The demo opens a sample business in one click. Money in EcomMind is simulated.',
  shotAlt: 'The EcomMind Overview from the demo workspace: revenue, orders, inventory value and profit for the last 30 days, and the agent’s daily budget.',
  shotSizes: '(min-width: 1180px) 1100px, 92vw',
} as const

export const HEADER_NAV = [
  { to: '/pricing', label: 'Pricing' },
  { to: '/security', label: 'Data & Security' },
  { to: '/about', label: 'About' },
  { to: '/download', label: 'Download' },
] as const
