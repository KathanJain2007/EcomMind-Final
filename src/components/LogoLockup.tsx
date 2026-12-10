import markUrl from '@/assets/brand/ecommind-mark.svg'
import { cn } from '@/lib/utils'

/**
 * The EcomMind logo lockup: the brand mark over the "EcomMind" wordmark and tagline, drawn as
 * markup so the name is always cased correctly and nothing heavy has to load. Sits on white, like
 * the mark itself, so its navy reads in both themes.
 */
export default function LogoLockup({ className }: { className?: string }) {
  return (
    <div className={cn('flex flex-col items-center justify-center gap-3 bg-white px-6 py-8 text-center', className)}>
      <img src={markUrl} alt="" width={96} height={96} className="h-20 w-20 sm:h-24 sm:w-24" />
      <p className="font-heading text-4xl font-extrabold tracking-tight text-[#0B2A8A] sm:text-5xl" aria-label="EcomMind">
        Ecom<span className="text-[#1E5BEF]">Mind</span>
      </p>
      <p className="text-sm font-semibold text-[#1A4BDD]">Smarter e-commerce. Stronger business.</p>
    </div>
  )
}
