import { useRef, type PointerEvent } from 'react'
import { motion, useReducedMotion, useScroll, useTransform } from 'framer-motion'
import { ArrowRight, Play } from 'lucide-react'
import { Link } from 'react-router'
import shot640 from '@/assets/landing/overview-640.webp'
import shot1280 from '@/assets/landing/overview-1280.webp'
import shot1920 from '@/assets/landing/overview-1920.webp'
import { useAuthCta } from './authCta'
import { HeroDecor } from './BackgroundDecor'
import { HERO } from './heroCopy'
import { useHeroLive } from './heroMotion'
import { useSignedInCta } from './useSignedInCta'
import { useApp } from '@/store/AppContext'

const MAX_RIPPLES = 4

/** Soft violet ripples on empty background. Plain DOM, so a click never re-renders the hero. */
function spawnRipple(event: PointerEvent<HTMLElement>, layer: HTMLElement | null) {
  if (!layer || event.button !== 0) return
  if ((event.target as Element).closest('button, a, h1, p, img')) return
  if (layer.childElementCount >= MAX_RIPPLES) layer.firstElementChild?.remove()
  const rect = layer.getBoundingClientRect()
  const ripple = document.createElement('span')
  ripple.className = 'lp-ripple'
  ripple.style.left = `${event.clientX - rect.left}px`
  ripple.style.top = `${event.clientY - rect.top}px`
  ripple.addEventListener('animationend', () => ripple.remove(), { once: true })
  layer.appendChild(ripple)
}

/**
 * The first screen: what EcomMind gets a seller, the two ways in, and the real Overview from the
 * demo workspace. The headline paints with the HTML (no entry fade), so it's never held back.
 */
export default function Hero() {
  const openAuth = useAuthCta()
  const signedIn = useSignedInCta()
  const { auth, logout } = useApp()
  const reduceMotion = !!useReducedMotion()
  const section = useRef<HTMLElement>(null)
  const rippleLayer = useRef<HTMLDivElement>(null)
  // Pauses the ambient effects while the hero is scrolled away or the tab is hidden.
  useHeroLive(section)
  const { scrollY } = useScroll()
  const tilt = useTransform(scrollY, [0, 500], [reduceMotion ? 0 : 10, 0])

  return (
    <section ref={section} className="lp-hero" aria-labelledby="hero-title" onPointerDown={(e) => spawnRipple(e, rippleLayer.current)}>
      <div ref={rippleLayer} className="lp-ripples" aria-hidden />
      <HeroDecor ready enabled={!reduceMotion} />

      <div className="lp-container relative flex flex-col items-center text-center">
        <p className="lp-eyebrow">{HERO.eyebrow}</p>

        <h1 id="hero-title" className="lp-hero-title">
          <span>{HERO.titleLead}</span> <span className="lp-hero-accent">{HERO.titleAccent}</span>
        </h1>

        <p className="lp-hero-sub">{HERO.sub}</p>

        <div className="lp-hero-ctas">
          {signedIn ? (
            <Link to={signedIn.to} className="lp-cta lp-cta-primary btn-glow">{signedIn.label} <ArrowRight className="h-4 w-4" aria-hidden /></Link>
          ) : (
            <>
              <button type="button" className="lp-cta lp-cta-primary btn-glow" onClick={(e) => openAuth('demo', e.currentTarget)}>
                <Play className="h-4 w-4" aria-hidden /> {HERO.primaryCta}
              </button>
              <button type="button" className="lp-cta lp-cta-secondary" onClick={(e) => openAuth('register', e.currentTarget)}>
                {HERO.secondaryCta} <ArrowRight className="h-4 w-4" aria-hidden />
              </button>
            </>
          )}
        </div>
        {auth.loggedIn ? (
          <p className="lp-hero-note">
            Signed in as {auth.isDemo ? 'a demo seller' : auth.email}. <button type="button" className="cursor-pointer font-medium underline underline-offset-4" onClick={() => void logout()}>Sign out</button>
          </p>
        ) : <p className="lp-hero-note">{HERO.note}</p>}

        <div className="lp-shot-stage">
          <motion.figure className="lp-shot" style={{ rotateX: tilt }}>
            <div className="lp-shot-bar" aria-hidden><span /><span /><span /></div>
            <img
              src={shot1280}
              srcSet={`${shot640} 640w, ${shot1280} 1280w, ${shot1920} 1920w`}
              sizes={HERO.shotSizes}
              width={1280}
              height={800}
              fetchPriority="high"
              alt={HERO.shotAlt}
            />
            <figcaption className="sr-only">The Overview page, from the live demo workspace.</figcaption>
          </motion.figure>
        </div>
      </div>
    </section>
  )
}
