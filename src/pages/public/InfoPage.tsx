import { useEffect, type ReactNode } from 'react'
import { Link } from 'react-router'
import { Mail } from 'lucide-react'
import { ChannelModes } from '@/components/ChannelModes'
import SiteFooter from '@/components/SiteFooter'
import { metaFor } from '@/lib/routeMeta'
import { CONTACT_EMAIL, POLICIES_UPDATED, SECURITY_UPDATED } from '@/lib/siteConfig'
import { useDocumentMeta } from '@/lib/useDocumentMeta'
import LandingHeader from '@/pages/landing/LandingHeader'
import DownloadApp from './DownloadApp'
import HelpGuides from './HelpGuides'
import PricingPlans from './PricingPlans'
import '@/pages/landing/landing.css'

export type InfoPageId = 'pricing' | 'about' | 'contact' | 'privacy' | 'terms' | 'security' | 'download' | 'help'

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="mt-10">
      <h2 className="text-xl font-bold tracking-tight">{title}</h2>
      <div className="mt-3 space-y-3 text-[15px] leading-relaxed text-muted-foreground [&_li]:pl-1 [&_strong]:text-foreground [&_ul]:list-disc [&_ul]:space-y-1.5 [&_ul]:pl-5">
        {children}
      </div>
    </section>
  )
}

/** The contact address, or a plain note while the inbox is being set up. */
function ContactLine({ purpose }: { purpose: string }) {
  if (CONTACT_EMAIL) return <>Write to <a className="font-medium text-foreground underline underline-offset-4" href={`mailto:${CONTACT_EMAIL}`}>{CONTACT_EMAIL}</a> {purpose}.</>
  return <>Our contact address will be published on the <Link className="font-medium text-foreground underline underline-offset-4" to="/contact">Contact page</Link> shortly; until then, requests {purpose} can’t be sent by email.</>
}

const Updated = ({ on = POLICIES_UPDATED }: { on?: string }) => <p className="mt-3 text-sm text-muted-foreground">Last updated {on}</p>

const SIMULATED = (
  <ul>
    <li><strong>Money.</strong> The wallet, escrow, agent payments, supplier payouts and top-ups use simulated money. No real funds are held, moved or charged, and EcomMind never holds your money.</li>
    <li><strong>Suppliers and their agents.</strong> Supplier quotes and negotiation replies come from the supplier records in your workspace, not from real companies.</li>
    <li><strong>Demo workspace.</strong> Every figure in the live demo is generated sample data. Demo copies are deleted automatically after 24 hours.</li>
  </ul>
)

const PAGES: Record<InfoPageId, { eyebrow: string; title: string; body: ReactNode }> = {
  pricing: {
    eyebrow: 'Pricing',
    title: 'Free while we’re in early access.',
    body: (
      <>
        <p className="mt-4 max-w-2xl text-[15px] leading-relaxed text-muted-foreground">
          One plan with everything in it. The only per-use cost is the specialist agents, and you decide how much they may spend.
        </p>
        <div className="mt-10"><PricingPlans /></div>
        <Section title="How agent spending is kept in check">
          <ul>
            <li>You set a maximum cost per call and a daily wallet limit in Settings. A call that would cross either one isn’t made.</li>
            <li>Every call is written to the wallet ledger with the agent, the price and what it was for.</li>
            <li>During early access the wallet holds simulated money, so trying agents costs nothing real.</li>
          </ul>
        </Section>
      </>
    ),
  },
  download: { eyebrow: 'Desktop app', title: 'EcomMind for Mac and Windows.', body: <DownloadApp /> },
  help: { eyebrow: 'Help', title: 'Short guides to get started.', body: <HelpGuides /> },
  about: {
    eyebrow: 'About',
    title: 'The busywork of selling online, taken care of.',
    body: (
      <>
        <Section title="Why EcomMind">
          <p>Indian sellers juggle several marketplaces, each with its own fees and payout reports. It’s hard to tell whether you were paid correctly, what you really earned and what to order next.</p>
          <p>EcomMind keeps one record of your products, orders, payouts and costs. From it, EcomMind checks what you were paid, works out your profit after every fee, plans restocks and suggests prices that protect your margin. It stays inside the limits you set and asks before anything that needs your approval.</p>
        </Section>
        <Section title="How we build it">
          <ul>
            <li><strong>Every number traces back.</strong> Each figure can be followed to the stored records it was calculated from, and recommendations show their reasoning.</li>
            <li><strong>You stay in charge.</strong> Budgets, margins and approval rules are yours to set; the agent can’t step outside them.</li>
            <li><strong>Honest about what’s live.</strong> Payments are simulated until they can run through a licensed payment provider.</li>
          </ul>
        </Section>
        <Section title="Where things stand">
          <p>EcomMind is in early access. The full product runs on your own imported data or on the demo workspace, and the Growth Plan is free while we learn from the first sellers.</p>
          <p><Link className="font-medium text-foreground underline underline-offset-4" to="/security">Read how we handle your data</Link>.</p>
        </Section>
      </>
    ),
  },
  contact: {
    eyebrow: 'Contact',
    title: 'Talk to the EcomMind team.',
    body: (
      <>
        <div className="lp-surface mt-10 flex flex-col gap-4 p-6 sm:flex-row sm:items-center sm:p-8">
          <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full bg-brand/10 text-brand-soft"><Mail className="h-5 w-5" aria-hidden /></span>
          <div>
            <h2 className="text-lg font-bold">Email</h2>
            {CONTACT_EMAIL
              ? <a className="mt-1 inline-block text-[15px] font-medium underline underline-offset-4" href={`mailto:${CONTACT_EMAIL}`}>{CONTACT_EMAIL}</a>
              : <p className="mt-1 text-[15px] text-muted-foreground">Our support inbox is being set up, and its address will appear here shortly.</p>}
          </div>
        </div>
        <Section title="What to write to us about">
          <ul>
            <li>Help with your account, imports or the demo.</li>
            <li>Requests about your personal data: access, correction or deletion (see the <Link className="font-medium text-foreground underline underline-offset-4" to="/privacy">Privacy Policy</Link>).</li>
            <li>Grievances under India’s Digital Personal Data Protection Act.</li>
            <li>Partnerships and integrations.</li>
          </ul>
          <p>Please don’t send passwords, card numbers or other secrets by email. We will never ask for them.</p>
        </Section>
      </>
    ),
  },
  privacy: {
    eyebrow: 'Privacy Policy',
    title: 'Your data, and your rights over it.',
    body: (
      <>
        <Updated />
        <Section title="Who we are">
          <p>EcomMind (“we”) runs this website and app. For personal data you give us we act as the Data Fiduciary under India’s Digital Personal Data Protection Act, 2023 (DPDP Act).</p>
        </Section>
        <Section title="What we collect, and why">
          <ul>
            <li><strong>Account:</strong> your name, email address and a password hash (never the password itself), or your Google account’s name and verified email if you sign in with Google. Used to sign you in, to send verification codes and to manage accounts: the owner of EcomMind can see each account’s name, email address, business name, sign-in method and joining date.</li>
            <li><strong>Business details:</strong> business name, type, GSTIN (optional) and address. Used to set up your workspace; the GSTIN is checked for format when you enter it. If checks on GST records are available and you ask for one in Settings, we send only the GSTIN to a lookup service (gstinapi.in) and keep the registered names, status and taxpayer type it returns.</li>
            <li><strong>Business records you add:</strong> products, stock, sales, suppliers, costs and settings. Used only to run EcomMind for you.</li>
            <li><strong>Store data, only if you connect a store:</strong> your listings, stock, prices, orders, cancellations and returns, plus settlement reports and fee estimates from Amazon. From Shopify orders we also keep the city, state, pincode and payment type, to score cash-on-delivery risk. We don’t keep buyers’ names, emails or street addresses from any connected store, and keep a phone number only as described next. An address is kept only if you type it in to book a courier.</li>
            <li><strong>Customers’ phone numbers, only if you turn on WhatsApp confirmation:</strong> when a cash-on-delivery order looks risky and the customer agreed to be messaged, we keep their number encrypted, where they agreed, and their answer. We use it only to ask whether they still want the order and to respect a request to stop. You see only the last four digits. We never do this for Amazon, Flipkart or Meesho orders.</li>
            <li><strong>Delivery addresses, only if you book a courier:</strong> the customer’s name, address and phone number that you type in are kept encrypted until the courier is booked, then deleted. We keep the city, pincode, courier, tracking number and charge. If you connect Shiprocket, we keep that sign-in encrypted and never show it again.</li>
            <li><strong>Session data:</strong> a sign-in cookie, plus a few preferences kept in your browser (theme, read notifications, whether you were signed in).</li>
          </ul>
          <p>We don’t sell personal data, don’t use it for advertising and don’t run third-party tracking or analytics scripts.</p>
        </Section>
        <Section title="Consent and purpose">
          <p>We process your personal data on the basis of the consent you give when you create an account, and only for the purposes above. You can withdraw consent at any time by deleting your account in Settings, or by asking us to; we then stop processing and erase your data, except where a law requires us to keep something.</p>
        </Section>
        <Section title="Who processes data for us">
          <ul>
            <li>Vercel hosts the website and app.</li>
            <li>Neon stores the database.</li>
            <li>Google handles “Continue with Google” sign-in and, where enabled, address suggestions.</li>
            <li>An email provider delivers verification codes.</li>
            <li>Meta delivers WhatsApp messages, if you turn on WhatsApp confirmation. It receives the customer’s number, your shop’s name, the item and the amount.</li>
            <li>Shiprocket books couriers on your own account there, if you connect it. It receives the customer’s name, address and phone number, the items and the amount to collect, and handles them under your agreement with it.</li>
          </ul>
          <p>Some of these providers may store data outside India. We use them only as processors on our instructions.</p>
        </Section>
        <Section title="How long we keep it">
          <ul>
            <li>Account and business records: for as long as your account is open. Deleting it in Settings, or asking us to, erases them from our live database straight away.</li>
            <li>Recovery history: our database provider keeps a short history so we can recover from a fault. Erased data can stay in it for a limited time, never more than 30 days, and is then gone.</li>
            <li>Customers’ phone numbers for WhatsApp: deleted 30 days after the order closes, and never kept longer than about six months. If someone replies STOP, we keep a scrambled code of their number, which can’t be read back, so that no shop messages them again through EcomMind.</li>
            <li>Delivery addresses typed for a courier: deleted when the courier is booked or cancelled, or after 30 days if you never book.</li>
            <li>Access to a connected store or courier account: until you disconnect it or delete your account.</li>
            <li>Sign-in sessions: up to 14 days with “remember me”, otherwise 12 hours.</li>
            <li>Demo workspaces: deleted automatically after 24 hours.</li>
          </ul>
        </Section>
        <Section title="Your rights">
          <p>Under the DPDP Act you can ask us for a summary of the personal data we hold about you, ask us to correct, complete, update or erase it, nominate someone to exercise these rights if you can’t, and raise a grievance with us. If we don’t resolve a grievance, you can complain to the Data Protection Board of India.</p>
          <p><ContactLine purpose="to exercise any of these rights or to raise a grievance" /></p>
        </Section>
        <Section title="Security and breaches">
          <p>How we protect data is described on <Link className="font-medium text-foreground underline underline-offset-4" to="/security">Data & Security</Link>. If a personal data breach affects you, we will tell you and the Data Protection Board as the DPDP Act requires.</p>
        </Section>
        <Section title="Children">
          <p>EcomMind is a business tool for adults. We don’t knowingly collect data from anyone under 18.</p>
        </Section>
        <Section title="Changes">
          <p>If we change this policy in a way that matters, we’ll update the date above and tell signed-in sellers in the app.</p>
        </Section>
      </>
    ),
  },
  terms: {
    eyebrow: 'Terms of Service',
    title: 'The terms for using EcomMind.',
    body: (
      <>
        <Updated />
        <Section title="Early access">
          <p>EcomMind is in early access. Features may change, and the service is provided as it is, without guarantees of availability. The Growth Plan is free during early access; we’ll give you notice before any paid plan applies, and nothing is charged automatically.</p>
        </Section>
        <Section title="Simulated money">
          <p>The wallet, escrow, agent payments and supplier payouts in EcomMind use simulated money. They are not a bank, payment or escrow service, they hold no funds and balances can’t be withdrawn. Any figure shown as paid or released is a record inside EcomMind, not a real transfer.</p>
        </Section>
        <Section title="Your account">
          <ul>
            <li>Give accurate details and keep your password private. You’re responsible for activity in your account.</li>
            <li>One person per account. Don’t use the demo email address or anyone else’s identity.</li>
            <li>Don’t try to break, overload or probe the service, or access data that isn’t yours.</li>
          </ul>
        </Section>
        <Section title="Your data and the agent’s suggestions">
          <p>The business data you add stays yours; you let us process it to run EcomMind for you, as the <Link className="font-medium text-foreground underline underline-offset-4" to="/privacy">Privacy Policy</Link> describes.</p>
          <p>Forecasts, restock plans, prices and negotiation outcomes are suggestions worked out from your data. They can be wrong. You decide what to act on, and the agent only acts within the limits and approvals you set.</p>
        </Section>
        <Section title="Ending your account">
          <p>You can stop using EcomMind at any time, and delete your account and its data in Settings. This can’t be undone. We may suspend accounts that break these terms.</p>
        </Section>
        <Section title="Liability">
          <p>To the extent the law allows, we aren’t liable for indirect losses or lost profits from using EcomMind or from decisions based on its suggestions.</p>
        </Section>
        <Section title="Law and contact">
          <p>These terms are governed by the laws of India. <ContactLine purpose="with questions about them" /></p>
        </Section>
      </>
    ),
  },
  security: {
    eyebrow: 'Data & Security',
    title: 'How we look after your business data.',
    body: (
      <>
        <Updated on={SECURITY_UPDATED} />
        <Section title="What is simulated today">
          {SIMULATED}
        </Section>
        <Section title="How each channel works today">
          <ChannelModes />
          <p><strong>File import</strong> means sales come from the files you upload. <strong>Live sync</strong> means you can connect your own store, and EcomMind reads its orders and stock directly.</p>
        </Section>
        <Section title="If you connect a store">
          <ul>
            <li>You approve EcomMind on the channel’s own page. We never see or ask for your password there, or for keys of your own.</li>
            <li>The access the channel gives us is encrypted before it’s stored. It’s never shown on screen, written to logs or put in your data export.</li>
            <li>EcomMind only reads at first. It changes stock or prices in your store only after you turn that on, and price changes still follow your limits and approvals.</li>
            <li>Disconnecting deletes the access straight away. Orders already recorded stay in your account until you delete it.</li>
          </ul>
        </Section>
        <Section title="How your data is protected">
          <ul>
            <li>All traffic uses HTTPS, with strict transport security and a content security policy that only lets the app load its own scripts.</li>
            <li>Passwords are stored only as salted hashes, made with scrypt (or PBKDF2-SHA256 where a server doesn’t have scrypt). We never store the password itself.</li>
            <li>Sign-in uses an HTTP-only, secure cookie that page scripts can’t read. Repeated failed sign-ins lock sign-in for a while, and sign-ups, verification codes and demo workspaces are rate-limited.</li>
            <li>Every query is scoped to your business, so one seller’s records can’t be read from another seller’s account.</li>
            <li>Real payments, when they come, will run only through a licensed payment provider. EcomMind will never hold your funds.</li>
          </ul>
        </Section>
        <Section title="Written with the DPDP Act in mind">
          <ul>
            <li><strong>Purpose limitation:</strong> we collect what EcomMind needs to run for you, and use it for nothing else: no advertising, no selling of data, no third-party trackers.</li>
            <li><strong>Data minimisation:</strong> GSTIN is optional, and looked up on GST records only when you ask; the demo needs no personal data at all.</li>
            <li><strong>Retention:</strong> demo workspaces are erased after 24 hours, and your account data is erased when you delete your account in Settings or ask us to.</li>
            <li><strong>Your rights:</strong> access, correction, erasure, nomination and grievance redressal, as set out in the <Link className="font-medium text-foreground underline underline-offset-4" to="/privacy">Privacy Policy</Link>.</li>
            <li><strong>Breach notice:</strong> if a breach affects your personal data, we’ll tell you and the Data Protection Board of India.</li>
          </ul>
        </Section>
        <Section title="Reporting a security issue">
          <p><ContactLine purpose="to report a vulnerability. Please give us time to fix it before sharing details publicly" /></p>
        </Section>
      </>
    ),
  },
}

/** Pricing, About, Contact, Privacy, Terms and Data & Security: one shell, one chunk. */
export default function InfoPage({ page }: { page: InfoPageId }) {
  const meta = metaFor(`/${page}`)!
  useDocumentMeta({ title: meta.title, description: meta.description, path: meta.path })
  useEffect(() => { if (!window.location.hash) window.scrollTo(0, 0) }, [page])
  const content = PAGES[page]
  return (
    <div className="lp-page min-h-dvh">
      <LandingHeader />
      <main className="lp-container pt-6 pb-16 sm:pt-10">
        <div className={page === 'pricing' || page === 'download' ? '' : 'max-w-3xl'}>
          <p className="lp-eyebrow">{content.eyebrow}</p>
          <h1 className="mt-2 text-[clamp(2rem,5vw,3rem)] leading-[1.1] font-extrabold tracking-[-0.03em]">{content.title}</h1>
          {content.body}
        </div>
      </main>
      <div className="lp-container"><SiteFooter /></div>
    </div>
  )
}
