import { useState, type RefObject } from 'react'
import { Link, useNavigate } from 'react-router'
import { useMotionValueEvent, useScroll } from 'framer-motion'
import markSvg from '@/assets/brand/ecommind-mark.svg?raw'
import { ThemeToggle } from '@/components/ThemeToggle'
import { useApp } from '@/store/AppContext'
import { HEADER_NAV } from './heroCopy'

const SHRINK_AT_PX = 24

interface LandingHeaderProps {
  buttonRef?: RefObject<HTMLButtonElement | null>
  /** Opens the sign-in dialog in place. Without it (on the info pages) the button goes to /login. */
  onSignIn?: (from: HTMLElement) => void
}


/**
 * Keeps one fixed height so the page never shifts: the brand shrinks with transforms, and the
 * blurred backing only fades in after scrolling. The mark is the brand SVG file itself, inlined
 * unchanged so its own bars and arrow can animate.
 */
export default function LandingHeader({ buttonRef, onSignIn }: LandingHeaderProps) {
  const navigate = useNavigate()
  const { auth } = useApp()
  const signedIn = auth.loggedIn && auth.onboarded
  const { scrollY } = useScroll()
  const [scrolled, setScrolled] = useState(() => window.scrollY > SHRINK_AT_PX)
  useMotionValueEvent(scrollY, 'change', (y) => setScrolled(y > SHRINK_AT_PX))

  return (
    <header className="lp-header" data-scrolled={scrolled}>
      <div className="lp-container lp-header-inner">
        <Link to="/" className="lp-brand" aria-label="EcomMind home">
          <div className="lp-brand-slot">
            <span className="lp-brand-glow" aria-hidden />
            <span className="lp-mark is-playing" aria-hidden dangerouslySetInnerHTML={{ __html: markSvg }} />
          </div>
          <div className="lp-brand-text">
            <p className="lp-brand-name font-heading">EcomMind</p>
            <p className="lp-brand-sub">Autonomous Economy</p>
          </div>
        </Link>
        <nav className="lp-nav" aria-label="Main">
          {HEADER_NAV.map((n) => <Link key={n.to} to={n.to} className="lp-nav-link">{n.label}</Link>)}
        </nav>
        <div className="lp-header-actions">
          {/* Keeps the focus ring for keyboard users only; the menu refocuses the button after a mouse pick too. */}
          <div
            onPointerDownCapture={(e) => { e.currentTarget.dataset.pointer = 'true' }}
            onKeyDownCapture={(e) => { delete e.currentTarget.dataset.pointer }}
          >
            <ThemeToggle className="lp-theme-toggle" />
          </div>
          {signedIn ? (
            <Link to="/overview" className="lp-header-cta inline-flex items-center">Open dashboard</Link>
          ) : (
            <button ref={buttonRef} type="button" className="lp-header-cta" onClick={(e) => (onSignIn ? onSignIn(e.currentTarget) : navigate('/login'))}>
              Sign in
            </button>
          )}
        </div>
      </div>
    </header>
  )
}
