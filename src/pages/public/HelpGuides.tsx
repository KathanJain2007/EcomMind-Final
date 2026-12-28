import { useEffect, type ReactNode } from 'react'
import { Link, useLocation } from 'react-router'
import { BadgeCheck, CircleHelp } from 'lucide-react'
import { CONTACT_EMAIL } from '@/lib/siteConfig'

/** When the marketplaces' menu names below were last checked. */
const MENUS_CHECKED = '28 December 2026'

const GUIDES = [
  { id: 'payout-reports', title: 'Download your settlement report' },
  { id: 'import', title: 'Import products and orders' },
  { id: 'payout-results', title: 'Read the payout results' },
  { id: 'limits', title: 'Set your limits' },
  { id: 'delete', title: 'Delete your data' },
] as const

const linkClass = 'font-medium text-foreground underline underline-offset-4'

function Guide({ id, children }: { id: (typeof GUIDES)[number]['id']; children: ReactNode }) {
  return (
    <section id={id} className="mt-14 scroll-mt-28" aria-labelledby={`${id}-title`}>
      <h2 id={`${id}-title`} className="text-2xl font-bold tracking-tight">{GUIDES.find((g) => g.id === id)!.title}</h2>
      <div className="mt-3 space-y-4 text-[15px] leading-relaxed text-muted-foreground [&_strong]:text-foreground">{children}</div>
    </section>
  )
}

function Steps({ children }: { children: ReactNode }) {
  return <ol className="list-decimal space-y-2 pl-5 marker:font-semibold marker:text-brand-soft [&>li]:pl-1">{children}</ol>
}

function Marketplace({ name, confirmed, children }: { name: string; confirmed: ReactNode | null; children: ReactNode }) {
  return (
    <div className="lp-surface p-5 sm:p-6">
      <h3 className="text-lg font-bold tracking-tight text-foreground">{name}</h3>
      <p className="mt-1.5 flex items-start gap-2 text-sm">
        {confirmed
          ? <><BadgeCheck className="mt-0.5 h-4 w-4 shrink-0 text-success" aria-hidden /> <span>{confirmed}</span></>
          : <><CircleHelp className="mt-0.5 h-4 w-4 shrink-0 text-warning" aria-hidden /> <span><strong>Not confirmed.</strong> {name} doesn&apos;t publish a help page we could check, so these names come from third-party guides and may differ on your screen.</span></>}
      </p>
      <div className="mt-4 space-y-3">{children}</div>
    </div>
  )
}

/** Short guides for the tasks sellers do most. Button and page names must match the app. */
export default function HelpGuides() {
  const { hash } = useLocation()
  // The page loads after the address does, so the browser can't jump to the guide by itself.
  useEffect(() => {
    if (hash) document.getElementById(hash.slice(1))?.scrollIntoView()
  }, [hash])

  return (
    <>
      <nav aria-label="Guides" className="lp-surface mt-8 p-5 sm:p-6">
        <ol className="space-y-2 text-[15px]">
          {GUIDES.map((g) => <li key={g.id}><Link to={`#${g.id}`} className={linkClass}>{g.title}</Link></li>)}
        </ol>
      </nav>

      <Guide id="payout-reports">
        <p>This is the file that shows what the marketplace paid you for each order. Menu names were last checked on {MENUS_CHECKED}.</p>
        <Marketplace
          name="Amazon"
          confirmed={<>Checked against <a className={linkClass} href="https://sellercentral.amazon.in/help/hub/reference/external/G200801160" target="_blank" rel="noreferrer">Amazon India&apos;s own help page</a>.</>}
        >
          <p><strong>In the new Seller Central:</strong></p>
          <Steps>
            <li>Under <strong>Payment Reports</strong>, open <strong>Understand Payout</strong>.</li>
            <li>Find the 14-day period you want and download it from the <strong>Action</strong> column. It&apos;s available once that period has closed.</li>
          </Steps>
          <p><strong>In the older Seller Central:</strong></p>
          <Steps>
            <li>Open the <strong>Payments</strong> report and go to <strong>All Statements</strong>.</li>
            <li>In the <strong>Download</strong> column choose <strong>Flat File V2</strong>. For older periods, choose <strong>Request Report</strong> first and wait for it to be ready.</li>
          </Steps>
          <p>If you&apos;re offered a choice of file, pick <strong>Flat File V2</strong>. EcomMind reads it without any changes.</p>
        </Marketplace>
        <Marketplace name="Flipkart" confirmed={null}>
          <Steps>
            <li>In Seller Hub, open <strong>Reports</strong>, then <strong>Reports Centre</strong>.</li>
            <li>Choose <strong>Request New Report</strong>, then <strong>Payment Reports</strong>.</li>
            <li>Under <strong>Settled Transactions</strong>, choose <strong>Request Report</strong>, pick your dates and submit.</li>
            <li>Open <strong>Requested</strong> and download the Excel file when it&apos;s ready.</li>
          </Steps>
        </Marketplace>
        <Marketplace name="Meesho" confirmed={null}>
          <Steps>
            <li>In the Supplier Panel, open <strong>Payments</strong>.</li>
            <li>Choose <strong>Download</strong>, then <strong>Payments to Date</strong>, and pick your dates.</li>
            <li>If you get a ZIP file, open it first. Upload the Excel file inside, not the ZIP.</li>
          </Steps>
        </Marketplace>
      </Guide>

      <Guide id="import">
        <Steps>
          <li>Open <strong>Import Data</strong> in the menu.</li>
          <li>Choose <strong>Products.csv</strong> and upload your product list. It needs a SKU, name, price, cost and stock for each product.</li>
          <li>Choose <strong>Orders.csv</strong> and upload the order report from your marketplace. Do this after your products, because orders are matched by SKU.</li>
          <li>If EcomMind doesn&apos;t recognise the columns, it asks you which is which and remembers your answer for next time.</li>
          <li>Check <strong>Import results</strong>. Any skipped row is listed with the reason.</li>
        </Steps>
        <p>Files can be CSV or Excel, up to 10 MB each. Marketplace reports can also be .txt. Uploading the same file twice changes nothing, and importing orders doesn&apos;t change your stock.</p>
      </Guide>

      <Guide id="payout-results">
        <p>Two things need to be in EcomMind: your <strong>orders</strong> and your <strong>settlement report</strong>. A payout with no matching order can&apos;t be checked, and is listed separately.</p>
        <Steps>
          <li>Check your rates first in <strong>Profit &amp; Loss</strong>, under the channel fee rates. Orders keep the rates that were set when you imported them.</li>
          <li>Import your orders, then open <strong>Payouts</strong> and choose <strong>Import payout report</strong>.</li>
          <li>If the file isn&apos;t recognised, upload it under <strong>Import Data</strong> as <strong>Marketplace_Payouts.csv</strong> instead. There you can say which column is which.</li>
          <li>Look at the status of each order, and open a row to compare each charge.</li>
          <li>Choose <strong>Export claims</strong> to download the orders to raise, then claim them with the marketplace yourself. EcomMind doesn&apos;t send claims.</li>
        </Steps>
        <dl className="lp-surface divide-y divide-border px-5 sm:px-6">
          {[
            ['Check this', 'A charge is higher than expected, or you were paid less.'],
            ['Overdue', 'The order was delivered, but its payout date has passed and the report doesn’t show it.'],
            ['Matches', 'You were paid what was expected. Differences of up to ₹2 are ignored.'],
            ['Not due yet', 'Delivered recently. The payout isn’t late.'],
          ].map(([name, meaning]) => (
            <div key={name} className="grid gap-x-6 gap-y-1 py-3 sm:grid-cols-[8rem_1fr]">
              <dt className="font-semibold text-foreground">{name}</dt><dd>{meaning}</dd>
            </div>
          ))}
        </dl>
        <p>Expected amounts are estimates from your fee rates. Check your rate card before you raise a claim. A difference in TCS or TDS is a tax credit, so claim it in your tax return, not from the marketplace.</p>
      </Guide>

      <Guide id="limits">
        <Steps>
          <li>Open <strong>Settings</strong>.</li>
          <li>Choose a level. <strong>Advisory</strong> only recommends, <strong>Approval-Based</strong> waits for you to approve, and <strong>Restricted Auto</strong> acts within your limits.</li>
          <li>Under <strong>Financial limits</strong>, set your daily budget, the most one order may cost, your minimum net margin and the largest price change allowed without asking you.</li>
          <li>Choose <strong>Save Mandate</strong>.</li>
        </Steps>
        <p>To stop everything at once, turn on <strong>Pause all agents</strong> on the same page and save.</p>
      </Guide>

      <Guide id="delete">
        <Steps>
          <li>Open <strong>Settings</strong> and choose <strong>Delete my account</strong>.</li>
          <li>Download a copy of your records first if you want one.</li>
          <li>Choose <strong>Continue</strong> and confirm it&apos;s you.</li>
        </Steps>
        <p>This erases your account, your business and everything you added. It can&apos;t be undone. The <Link className={linkClass} to="/privacy">Privacy Policy</Link> explains the short recovery history our database provider keeps. Demo workspaces are deleted by themselves after 24 hours.</p>
      </Guide>

      <p className="mt-14 text-[15px] text-muted-foreground">
        Still stuck? {CONTACT_EMAIL ? <>Write to <a className={linkClass} href={`mailto:${CONTACT_EMAIL}`}>{CONTACT_EMAIL}</a>.</> : <>See the <Link className={linkClass} to="/contact">Contact page</Link>.</>} Please don&apos;t send passwords or customer details.
      </p>
    </>
  )
}
