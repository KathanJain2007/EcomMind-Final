import { Link } from 'react-router'
import BrandMark from '@/components/BrandMark'
import { CHANNELS, nameList, useLiveChannels, type LiveChannel } from '@/lib/channels'

const LINKS = [
  { to: '/pricing', label: 'Pricing' },
  { to: '/download', label: 'Desktop app' },
  { to: '/help', label: 'Help' },
  { to: '/about', label: 'About' },
  { to: '/contact', label: 'Contact' },
  { to: '/security', label: 'Data & Security' },
  { to: '/privacy', label: 'Privacy Policy' },
  { to: '/terms', label: 'Terms' },
]

/** The public site footer: page links and the plain statement of what is simulated. */
export default function SiteFooter({ onDark = false }: { onDark?: boolean }) {
  const live = useLiveChannels()
  const muted = onDark ? 'text-white/75' : 'text-muted-foreground'
  const link = onDark ? 'text-white/85 hover:text-white' : 'text-foreground/80 hover:text-foreground'
  return (
    <footer className={`border-t py-8 ${onDark ? 'border-white/15' : 'border-border'}`}>
      <div className="flex flex-col gap-6 md:flex-row md:items-start md:justify-between">
        <Link to="/" className="flex items-center gap-2.5 self-start" aria-label="EcomMind home">
          <BrandMark className="h-8 w-8" />
          <span>
            <span className="block font-heading text-sm font-bold">EcomMind</span>
            <span className={`block text-[9px] font-medium tracking-widest uppercase ${muted}`}>Autonomous Economy</span>
          </span>
        </Link>
        <nav aria-label="Footer">
          <ul className="grid grid-cols-2 gap-x-8 gap-y-2 text-sm sm:grid-cols-3">
            {LINKS.map((l) => (
              <li key={l.to}><Link to={l.to} className={`transition-colors underline-offset-4 hover:underline ${link}`}>{l.label}</Link></li>
            ))}
          </ul>
        </nav>
      </div>
      <p className={`mt-6 max-w-3xl text-xs leading-relaxed ${muted}`}>
        <strong className="font-semibold">What is simulated:</strong> the wallet, escrow, agent payments and supplier payouts move
        simulated money only; no real funds are held or charged. The demo workspace and the figures on this page are sample data.
        {live.length
          ? ` Live sync works with ${nameList(CHANNELS.filter((c) => live.includes(c.id as LiveChannel)).map((c) => c.name))}; other channels use the files you import.`
          : ' Live sync with marketplaces isn’t open yet, so sales come from the files you import.'}
      </p>
      <p className={`mt-2 text-xs ${muted}`}>© {new Date().getFullYear()} EcomMind</p>
    </footer>
  )
}
