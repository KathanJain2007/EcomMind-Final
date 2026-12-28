import { Check } from 'lucide-react'
import { CORE_AGENT, SPECIALIST_AGENTS } from '@/lib/agentRegistry'
import { formatPaise } from '@/lib/format'

/** What the Growth Plan includes: only features that exist in the product today. */
const GROWTH_INCLUDES = [
  'Payout checks against your settlement reports',
  'Profit after every fee, by channel, product and month',
  'Restock plan with the reason behind every number',
  'COD risk scores and pincode rules',
  'Festival demand planning',
  'Inventory with one shared stock across channels',
  `${CORE_AGENT.name} core agent: daily restock, pricing and supplier checks`,
  'Approvals and limits you set: budgets, margins, per-call caps',
  'CSV and Excel import for products, orders, payouts and suppliers',
  'In preview: supplier negotiation, wallet and escrow, all simulated',
]

/**
 * The Growth Plan and the per-call prices of the specialist agents. Prices come from the agent
 * registry (backend/app/data/agents.json), the same file the wallet charges from.
 */
export default function PricingPlans({ headingLevel = 2 }: { headingLevel?: 2 | 3 }) {
  const H = headingLevel === 2 ? 'h2' : 'h3'
  const Sub = headingLevel === 2 ? 'h3' : 'h4'
  return (
    <div className="grid gap-5 lg:grid-cols-[1fr_1.1fr]">
      <div className="lp-surface flex flex-col p-6 sm:p-8">
        <p className="text-xs font-semibold tracking-widest text-brand-soft uppercase">Early access</p>
        <H className="mt-2 text-2xl font-bold tracking-tight">Growth Plan</H>
        <p className="mt-3 flex items-baseline gap-2">
          <span className="text-4xl font-extrabold tracking-tight">₹0</span>
          <span className="text-sm text-muted-foreground">a month while EcomMind is in early access</span>
        </p>
        <p className="mt-3 text-sm leading-relaxed text-muted-foreground">
          Everything in EcomMind, for every seller. We&apos;ll tell you well before paid plans begin, and nothing is charged automatically.
        </p>
        <ul className="mt-6 space-y-2.5 text-sm">
          {GROWTH_INCLUDES.map((item) => (
            <li key={item} className="flex gap-2.5">
              <Check className="mt-0.5 h-4 w-4 shrink-0 text-success" aria-hidden />
              <span>{item}</span>
            </li>
          ))}
        </ul>
      </div>

      <div className="lp-surface p-6 sm:p-8">
        <Sub className="text-lg font-bold tracking-tight">Specialist agents, pay per call</Sub>
        <p className="mt-2 text-sm leading-relaxed text-muted-foreground">
          The core agent hires these only when a task needs them, and only within the per-call cap and daily wallet limit you set.
          Today every call is paid from your simulated wallet.
        </p>
        <table className="mt-5 w-full text-sm">
          <caption className="sr-only">Specialist agent prices</caption>
          <thead>
            <tr className="border-b border-border text-left text-xs text-muted-foreground">
              <th scope="col" className="pb-2 font-medium">Agent</th>
              <th scope="col" className="pb-2 text-right font-medium">Price</th>
            </tr>
          </thead>
          <tbody>
            {SPECIALIST_AGENTS.map((a) => (
              <tr key={a.id} className="border-b border-border/60 last:border-0">
                <td className="py-3 pr-4">
                  <span className="block font-medium">{a.name}</span>
                  <span className="block text-xs text-muted-foreground">{a.short}</span>
                </td>
                <td className="py-3 text-right whitespace-nowrap">
                  <span className="font-semibold tabular-nums">{formatPaise(a.pricePerCall, { decimals: 0 })}</span>
                  <span className="block text-xs text-muted-foreground">{a.unit}</span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}
