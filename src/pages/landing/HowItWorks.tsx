import { useEffect, useRef, type CSSProperties } from 'react'
import { Eye, ListChecks, SlidersHorizontal, Upload } from 'lucide-react'
import { SectionDecor, type SectionDecorItem } from './BackgroundDecor'
import { observeReveal, Reveal, STAGGER_MS } from './Reveal'

const STEPS = [
  { icon: Upload, title: 'Upload your files', text: 'Add your products, orders and settlement reports as CSV or Excel. Every row is checked, and skipped rows are explained.' },
  { icon: SlidersHorizontal, title: 'Set the rules', text: 'Enter your fee rates, your minimum margin and how much freedom the AI gets.' },
  { icon: ListChecks, title: 'See the answers', text: 'What to claim back, what each product really earns, what to reorder and which cash orders look risky.' },
  { icon: Eye, title: 'Stay in charge', text: 'Review recommendations, approve actions and inspect the complete activity log.' },
]

const DECOR: SectionDecorItem[] = [
  { kind: 'bars', style: { top: '4rem', right: '5%' } },
  { kind: 'coin', style: { top: '10rem', right: '17%' } },
  { kind: 'plus', style: { top: '5rem', right: '21%' } },
]

export default function HowItWorks() {
  const timeline = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (timeline.current) return observeReveal(timeline.current)
  }, [])

  return (
    <section id="how-it-works" className="lp-section" aria-labelledby="how-title">
      <SectionDecor items={DECOR} />
      <div className="lp-container">
        <Reveal>
          <p className="lp-eyebrow">How it works</p>
          <h2 id="how-title" className="lp-heading">From your data to better decisions in <span className="lp-accent">four steps.</span></h2>
        </Reveal>

        <div ref={timeline} className="lp-timeline">
          <span className="lp-timeline-track" aria-hidden />
          <span className="lp-timeline-fill" aria-hidden />
          <span className="lp-timeline-pulse" aria-hidden><span /></span>
          <ol className="lp-timeline-steps">
            {STEPS.map((step, i) => (
              <li key={step.title} className="lp-step lp-step-in" style={{ '--lp-delay': `${150 + i * STAGGER_MS * 3}ms` } as CSSProperties}>
                <div className="lp-step-node"><step.icon className="h-5 w-5" aria-hidden /></div>
                <div className="lp-step-body">
                  <div>
                    <p className="text-xs font-semibold tracking-wide text-muted-foreground">Step {i + 1}</p>
                    <h3 className="mt-1 text-lg font-bold tracking-tight">{step.title}</h3>
                  </div>
                  <p className="mt-2 text-sm leading-relaxed text-muted-foreground sm:mt-0 lg:mt-2">{step.text}</p>
                </div>
              </li>
            ))}
          </ol>
        </div>
      </div>
    </section>
  )
}
