import type { PointerEvent, ReactNode } from 'react'
import { Boxes, CalendarDays, Check, HandCoins, LineChart, PackageX, PiggyBank, Store, Tags, Truck } from 'lucide-react'
import { Link } from 'react-router'
import codShot from '@/assets/landing/cod-confirm.webp'
import payoutShot from '@/assets/landing/payouts-order.webp'
import profitShot from '@/assets/landing/profit-steps.webp'
import { cx } from '@/lib/format'
import { SectionDecor, type SectionDecorItem } from './BackgroundDecor'
import { ChannelModes } from '@/components/ChannelModes'
import { Reveal } from './Reveal'

function Feature({ icon: Icon, title, children, visual, className, index }: {
  icon: typeof Boxes
  title: string
  children: ReactNode
  visual?: ReactNode
  className?: string
  index: number
}) {
  return (
    <Reveal index={index % 3} className={cx('min-w-0', className)}>
      <article className="lp-surface lp-feature">
        <div className="flex items-center gap-2.5">
          <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-brand/10 text-brand-soft"><Icon className="h-[18px] w-[18px]" aria-hidden /></span>
          <h3 className="text-base font-bold tracking-tight">{title}</h3>
        </div>
        <div className="mt-3 text-sm leading-relaxed text-muted-foreground">{children}</div>
        {visual && <div className="lp-feature-visual">{visual}</div>}
      </article>
    </Reveal>
  )
}

/** A real screenshot from the demo workspace. */
function Shot({ src, width, height, alt }: { src: string; width: number; height: number; alt: string }) {
  return (
    <figure>
      <img src={src} width={width} height={height} alt={alt} loading="lazy" decoding="async" className="lp-feature-shot" />
      <figcaption className="mt-2 text-xs text-muted-foreground">From the demo, with sample data.</figcaption>
    </figure>
  )
}

function Points({ items }: { items: string[] }) {
  return (
    <ul className="mt-4 space-y-2">
      {items.map((item) => (
        <li key={item} className="flex gap-2.5 text-foreground"><Check className="mt-0.5 h-4 w-4 shrink-0 text-success" aria-hidden /> <span>{item}</span></li>
      ))}
    </ul>
  )
}

function FestivalCurve() {
  return (
    <svg viewBox="0 0 320 72" className="h-[4.5rem] w-full" fill="none" aria-hidden preserveAspectRatio="none">
      <path d="M0 62 C 60 60, 84 58, 112 34 C 128 20, 142 12, 156 30 C 170 50, 190 58, 222 42 C 240 32, 252 22, 266 36 C 280 50, 300 58, 320 60" stroke="rgb(var(--brand-soft))" strokeWidth="2" vectorEffect="non-scaling-stroke" />
      <path d="M144 0 V72 M254 0 V72" stroke="rgb(var(--brand-soft))" strokeOpacity="0.28" strokeDasharray="3 4" vectorEffect="non-scaling-stroke" />
    </svg>
  )
}

const DECOR: SectionDecorItem[] = [
  { kind: 'donut', style: { top: '4.5rem', right: '6%' } },
  { kind: 'percent', style: { top: '11rem', right: '19%' } },
  { kind: 'arrow', style: { top: '4rem', right: '22%' } },
]

/** Moves the hovered card's glow to the pointer. Only the transform changes, so it stays cheap. */
function moveCardGlow(event: PointerEvent<HTMLElement>) {
  if (event.pointerType === 'touch') return
  const card = (event.target as Element).closest<HTMLElement>('.lp-feature')
  if (!card) return
  const rect = card.getBoundingClientRect()
  card.style.setProperty('--mx', `${event.clientX - rect.left}px`)
  card.style.setProperty('--my', `${event.clientY - rect.top}px`)
}

/** What works today, from the seller's own files. Anything that uses simulated money is in InPreview.tsx. */
export default function Features() {
  return (
    <section id="features" className="lp-section" aria-labelledby="features-title">
      <SectionDecor items={DECOR} />
      <div className="lp-container">
        <Reveal>
          <p className="lp-eyebrow">What you can do today</p>
          <h2 id="features-title" className="lp-heading">Know what you&apos;re owed, what you earn and <span className="lp-accent">what to order next.</span></h2>
          <p className="mt-4 max-w-2xl text-muted-foreground">All of this works from the files you upload. No marketplace login needed.</p>
          <ChannelModes className="mt-5" />
        </Reveal>

        <div className="mt-10 grid gap-4 lg:grid-cols-12" onPointerMove={moveCardGlow}>
          <Reveal className="min-w-0 lg:col-span-12">
            <article className="lp-surface lp-feature">
              <div className="grid gap-6 lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)] lg:items-center lg:gap-10">
                <div>
                  <div className="flex items-center gap-2.5">
                    <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-brand/10 text-brand-soft"><HandCoins className="h-[18px] w-[18px]" aria-hidden /></span>
                    <h3 className="text-xl font-bold tracking-tight">Payout checks</h3>
                  </div>
                  <div className="mt-3 text-[15px] leading-relaxed text-muted-foreground">
                    <p>Upload your order report and your settlement report. EcomMind compares what each order should have paid with what you received.</p>
                    <Points items={['Finds overdue payouts, extra charges and commission above your rate', 'Checks the TCS and TDS deducted from each order', 'Lists what to claim, with the reason, in a file you can download']} />
                    <p className="mt-4 text-sm">Expected amounts are estimates based on the fee rates you set. <Link to="/help#payout-reports" className="font-medium text-foreground underline underline-offset-4">How to get your reports</Link></p>
                  </div>
                </div>
                <Shot src={payoutShot} width={1920} height={1120} alt="The Payouts page: one Amazon order opened to show each charge expected and in the report, with the extra charge to claim back." />
              </div>
            </article>
          </Reveal>

          <Reveal className="min-w-0 lg:col-span-7">
            <article className="lp-surface lp-feature">
              <div className="grid gap-6 sm:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
                <div>
                  <div className="flex items-center gap-2.5">
                    <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-brand/10 text-brand-soft"><PiggyBank className="h-[18px] w-[18px]" aria-hidden /></span>
                    <h3 className="text-base font-bold tracking-tight">Profit after every fee</h3>
                  </div>
                  <div className="mt-3 text-sm leading-relaxed text-muted-foreground">
                    <p>See what&apos;s left after GST, commission, shipping, packaging, returns and product cost.</p>
                    <Points items={['By marketplace, product and month', 'Commission that changes with the selling price', 'Fee rates you can edit']} />
                  </div>
                </div>
                <Shot src={profitShot} width={944} height={1352} alt="The Profit & Loss page: 30-day revenue reduced step by step by GST, commission, fees, shipping, packaging, returns and product cost to net profit." />
              </div>
            </article>
          </Reveal>

          <Feature
            index={1} icon={Truck} title="Restock plan with reasons" className="lg:col-span-5"
            visual={(
              <dl className="divide-y divide-border/70 rounded-xl border border-border bg-card px-4 text-sm">
                {[
                  ['Expected sales', 'Forecast from your sales history'],
                  ['Stock you have', 'On hand, plus what’s on the way'],
                  ['Delivery time', 'How long your supplier takes'],
                  ['Safety stock', 'Extra for days that sell more'],
                  ['Minimum order', 'What your supplier will accept'],
                ].map(([name, why]) => (
                  <div key={name} className="flex flex-wrap justify-between gap-x-4 py-2.5">
                    <dt className="font-medium text-foreground">{name}</dt>
                    <dd className="text-muted-foreground">{why}</dd>
                  </div>
                ))}
              </dl>
            )}
          >
            See what to order, how much and by when, before you run out. Every quantity shows the figures behind it, so you can check it yourself.
          </Feature>

          <Feature
            index={0} icon={PackageX} title="COD risk and pincode rules" className="lg:col-span-7"
            visual={<Shot src={codShot} width={1184} height={564} alt="The COD & Returns page: a cash order scored high risk, with the points that make up the score and buttons to confirm or cancel it." />}
          >
            Every cash order gets a risk score with its reasons. Hold risky ones until you&apos;ve spoken to the customer, and set a rule for a pincode or a whole area. You contact the customer yourself: EcomMind doesn&apos;t message them.
          </Feature>

          <Feature index={1} icon={CalendarDays} title="Festival planning" className="lg:col-span-5" visual={<FestivalCurve />}>
            Plan stock for Indian festivals and marketplace sales, including Diwali and Big Billion Days. See an estimate of the extra units you may need, and discounts checked against your minimum margin.
          </Feature>
        </div>

        <Reveal className="mt-12"><h3 className="text-lg font-bold tracking-tight">Also included</h3></Reveal>
        <div className="mt-4 grid gap-4 sm:grid-cols-2 lg:grid-cols-4" onPointerMove={moveCardGlow}>
          <Feature index={0} icon={Boxes} title="Inventory">Stock levels, days of cover and low-stock alerts for every product.</Feature>
          <Feature index={1} icon={Store} title="One shared stock">Record an order from any channel and it comes off the same stock.</Feature>
          <Feature index={2} icon={Tags} title="Price suggestions">Prices that protect the net margin you choose, with the reason.</Feature>
          <Feature index={0} icon={LineChart} title="Sales reports">Bestsellers, margins and returns, with CSV, Excel and PDF exports.</Feature>
        </div>
      </div>
    </section>
  )
}
