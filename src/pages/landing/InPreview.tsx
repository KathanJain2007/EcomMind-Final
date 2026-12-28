import type { ReactNode } from 'react'
import { ArrowRight, Bot, Handshake, ShieldCheck, Wallet } from 'lucide-react'
import { SPECIALIST_AGENTS } from '@/lib/agentRegistry'
import { Reveal } from './Reveal'
import { ESCROW_STAGES } from './sampleData'

// From the shared agent registry, the same prices the wallet is charged.
const AGENT_COSTS = SPECIALIST_AGENTS.map((a) => ({
  agent: a.name.replace(/ Agent$/, ''),
  cost: `₹${(a.pricePerCall / 100).toLocaleString('en-IN', { maximumFractionDigits: 2 })} ${a.unit}`,
}))

function Card({ icon: Icon, title, index, children }: { icon: typeof Bot; title: string; index: number; children: ReactNode }) {
  return (
    <Reveal index={index} className="lp-surface p-5 sm:p-6">
      <div className="flex items-center gap-2.5">
        <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-brand/10 text-brand-soft"><Icon className="h-[18px] w-[18px]" aria-hidden /></span>
        <h3 className="text-base font-bold tracking-tight">{title}</h3>
      </div>
      <div className="mt-3 text-sm leading-relaxed text-muted-foreground">{children}</div>
    </Reveal>
  )
}

/** Everything that runs on simulated money or simulated supplier replies, kept apart from what works today. */
export default function InPreview() {
  return (
    <section id="in-preview" className="lp-section" aria-labelledby="in-preview-title">
      <div className="lp-container">
        <Reveal>
          <p className="lp-eyebrow">Try it early</p>
          <h2 id="in-preview-title" className="lp-heading">In preview</h2>
          <p className="mt-4 max-w-2xl text-muted-foreground">
            These parts use simulated money and simulated supplier replies. No real payment is made and no real supplier is contacted.
          </p>
        </Reveal>
        <div className="mt-8 grid gap-4 md:grid-cols-2">
          <Card index={0} icon={Bot} title="Agent marketplace">
            <p>Specialist agents you pay per use, from the simulated wallet.</p>
            <table className="mt-3 w-full text-left">
              <thead className="sr-only"><tr><th scope="col">Agent</th><th scope="col">Price</th></tr></thead>
              <tbody className="divide-y divide-border/70">
                {AGENT_COSTS.map((row) => (
                  <tr key={row.agent}>
                    <td className="py-2 font-medium text-foreground">{row.agent}</td>
                    <td className="tabular py-2 text-right text-xs font-semibold text-brand-soft">{row.cost}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>
          <Card index={1} icon={Handshake} title="Supplier negotiation">
            <p>Compare suppliers on price, delivery time, minimum order and rating, then let the agent negotiate towards your target price.</p>
            <p className="mt-3">Replies are worked out from the supplier quotes in your workspace, not sent by real companies.</p>
          </Card>
          <Card index={0} icon={Wallet} title="Wallet">
            <p>Top-ups, agent costs and spending limits, with every movement in a ledger. The balance is simulated and can&apos;t be withdrawn.</p>
          </Card>
          <Card index={1} icon={ShieldCheck} title="Escrow">
            <p>Shows how a supplier payment could be held until goods arrive.</p>
            <ol className="mt-4 flex flex-wrap items-center gap-x-1.5 gap-y-2 text-xs font-medium">
              {ESCROW_STAGES.map((stage, i) => (
                <li key={stage} className="flex items-center gap-1.5">
                  <span className="rounded-md bg-brand/10 px-2 py-1 text-brand-soft">{stage}</span>
                  {i < ESCROW_STAGES.length - 1 && <ArrowRight className="h-3 w-3 text-muted-foreground" aria-hidden />}
                </li>
              ))}
            </ol>
          </Card>
        </div>
      </div>
    </section>
  )
}
