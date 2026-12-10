import { describe, expect, it } from 'vitest'
import { PUBLIC_ROUTES } from '../src/lib/routeMeta'
import { headFor, landingShell, sitemapXml } from './seoPlugin'
import { readFileSync } from 'node:fs'

const html = readFileSync('index.html', 'utf8')

describe('build-time SEO', () => {
  it('gives each public route its own title, description and canonical', () => {
    const pricing = PUBLIC_ROUTES.find((r) => r.path === '/pricing')!
    const out = headFor(html, pricing)
    expect(out).toContain('<title>Pricing · EcomMind</title>')
    expect(out).toContain('<link rel="canonical" href="https://ecommind-ten.vercel.app/pricing" />')
    expect(out).toContain('<meta property="og:url" content="https://ecommind-ten.vercel.app/pricing" />')
    expect(out).not.toContain('application/ld+json')
  })

  it('keeps sign-in pages out of search results', () => {
    const out = headFor(html, PUBLIC_ROUTES.find((r) => r.path === '/login')!)
    expect(out).toContain('<meta name="robots" content="noindex" />')
    expect(out).not.toContain('rel="canonical"')
  })

  it('keeps the SoftwareApplication JSON-LD on the home page and lists only indexed routes in the sitemap', () => {
    const home = headFor(html, PUBLIC_ROUTES.find((r) => r.path === '/')!)
    const ld = JSON.parse(home.match(/<script type="application\/ld\+json">([\s\S]*?)<\/script>/)![1])
    expect(ld['@type']).toBe('SoftwareApplication')
    expect(ld.offers.price).toBe('0')
    const xml = sitemapXml()
    expect(xml).toContain('<loc>https://ecommind-ten.vercel.app/privacy</loc>')
    expect(xml).not.toContain('/login')
  })

  it('writes the hero words into the static first screen', () => {
    const shell = landingShell('<svg></svg>', { 640: '/a.webp', 1280: '/b.webp', 1920: '/c.webp' })
    expect(shell).toContain('Restock before you run out.')
    expect(shell).toContain('srcset="/a.webp 640w, /b.webp 1280w, /c.webp 1920w"')
    expect(shell).toContain('id="lp-shell"')
  })
})

describe('landing page app start', () => {
  it('moves the entry script into the meta tag the inline loader reads', async () => {
    const { deferAppStart } = await import('./seoPlugin')
    const built = '<head><script type="module" crossorigin src="/assets/index-abc.js"></script>\n    <link rel="modulepreload" crossorigin href="/assets/react-vendor.js"></head>'
    const out = deferAppStart(built)
    expect(out).toContain('<meta name="app-entry" content="/assets/index-abc.js" />')
    expect(out).not.toContain('<script type="module"')
    expect(out).not.toContain('modulepreload')
    expect(html).toContain("meta[name=app-entry]")
  })
})
