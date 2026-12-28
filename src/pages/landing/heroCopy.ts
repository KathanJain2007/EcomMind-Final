/**
 * The first screen's words, shared by Hero.tsx and the build step that writes the same first
 * screen into index.html (scripts/seoPlugin.ts), so the static copy and the app never disagree.
 * No imports: the build step loads this file directly.
 */
export const HERO = {
  eyebrow: 'For sellers on Amazon, Flipkart, Meesho, Shopify & Instagram',
  titleLead: 'Find the money marketplaces owe you.',
  titleAccent: 'Then restock on time and price for real profit.',
  sub: 'Upload your order and settlement reports, and EcomMind checks each order against what you should have been paid. It also plans your restocks and shows your profit after every fee.',
  primaryCta: 'Try the live demo',
  secondaryCta: 'Create free account',
  downloadCta: 'Download for Mac or Windows',
  note: 'The demo opens a sample business in one click. The wallet, escrow and supplier payments use simulated money.',
  shotAlt: 'The Payouts page from the demo workspace: the amount to claim back, what was received, overdue payouts, and what went wrong with each one.',
  shotSizes: '(min-width: 1180px) 1100px, 92vw',
} as const

export const HEADER_NAV = [
  { to: '/pricing', label: 'Pricing' },
  { to: '/security', label: 'Data & Security' },
  { to: '/help', label: 'Help' },
  { to: '/about', label: 'About' },
  { to: '/download', label: 'Download' },
] as const
