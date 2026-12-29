import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from '@/components/ui/accordion'
import { SectionDecor, type SectionDecorItem } from './BackgroundDecor'
import { Reveal } from './Reveal'
import { SPECIALIST_AGENTS } from '@/lib/agentRegistry'
import { CHANNELS, nameList, useLiveChannels } from '@/lib/channels'
import { formatPaise } from '@/lib/format'

const callPrices = SPECIALIST_AGENTS.map((a) => a.pricePerCall)
const PRICE_RANGE = `${formatPaise(Math.min(...callPrices))} to ${formatPaise(Math.max(...callPrices))}`

const QUESTIONS = [
  {
    q: 'What do I need for a payout check?',
    a: 'Two files: your order report and your settlement report, as you download them from Amazon, Flipkart or Meesho. The Help page shows where to find the settlement report.',
  },
  {
    q: 'How sure is the amount to claim?',
    a: 'It’s an estimate. EcomMind compares your report with the fee rates you set, so check them against your rate card first. You raise the claim with the marketplace yourself.',
  },
  {
    q: 'Do I need to connect my marketplace accounts?',
    a: connectAnswer,
  },
  {
    q: 'Can I try it without my own data?',
    a: 'Yes. Try the live demo opens a sample business called UrbanNest Living.',
  },
  {
    q: 'Will the AI spend money without asking me?',
    a: 'Only inside the limits and autonomy level you choose.',
  },
  {
    q: 'Is real money involved?',
    a: 'No. The wallet, escrow, agent costs and supplier payments use simulated money. Your payout and profit figures come from your own files and connected stores, or from sample data in the demo.',
  },
  {
    q: 'How much does it cost?',
    a: `The Growth Plan is free during early access. Specialist agents cost ${PRICE_RANGE} a call, paid from the simulated wallet within limits you set.`,
  },
  {
    q: 'What do I need to sign up?',
    a: 'Any email address you can verify, or your Google account, plus your business details. GSTIN is optional: you can add it later in Settings. EcomMind checks its format, not its registration with the GST portal.',
  },
]

const DECOR: SectionDecorItem[] = [
  { kind: 'spark', style: { top: '21rem', left: '9%' } },
  { kind: 'coin', style: { top: '23rem', left: '25%' } },
  { kind: 'plus', style: { top: '20rem', left: '28%' } },
]

/** The one answer that depends on which channels are open today. */
function connectAnswer(live: readonly string[]) {
  if (!live.length) return 'No. You can upload CSV or Excel files from any marketplace. Live sync isn’t open yet, so every channel uses file import.'
  const names = (on: boolean) => nameList(CHANNELS.filter((c) => live.includes(c.id) === on).map((c) => c.name))
  return `No. You can upload CSV or Excel files from any marketplace. If you’d like orders and stock to sync by themselves, you can connect ${names(true)}. ${names(false)} use file import.`
}

export default function Faq() {
  const live = useLiveChannels()
  return (
    <section id="faq" className="lp-section" aria-labelledby="faq-title">
      <SectionDecor items={DECOR} />
      <div className="lp-container grid gap-8 lg:grid-cols-12 lg:gap-12">
        <Reveal className="lg:col-span-4">
          <p className="lp-eyebrow">FAQ</p>
          <h2 id="faq-title" className="lp-heading">Frequently asked <span className="lp-accent">questions.</span></h2>
        </Reveal>
        <Reveal index={1} className="lg:col-span-8">
          <Accordion type="single" collapsible className="lp-faq lp-surface px-5 sm:px-7">
            {QUESTIONS.map((item) => (
              <AccordionItem key={item.q} value={item.q}>
                <AccordionTrigger>{item.q}</AccordionTrigger>
                <AccordionContent className="text-[15px] leading-relaxed text-muted-foreground">{typeof item.a === 'string' ? item.a : item.a(live)}</AccordionContent>
              </AccordionItem>
            ))}
          </Accordion>
        </Reveal>
      </div>
    </section>
  )
}
