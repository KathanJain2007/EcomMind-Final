import { describe, expect, it } from 'vitest'
import { PUBLIC_ROUTES, SITE_URL } from '../src/lib/routeMeta'
import { headFor, landingShell, robotsTxt, sitemapXml, withSiteUrl } from './seoPlugin'
import { readFileSync } from 'node:fs'

const html = readFileSync('index.html', 'utf8')

describe('build-time SEO', () => {
  it('gives each public route its own title, description and canonical', () => {
    const pricing = PUBLIC_ROUTES.find((r) => r.path === '/pricing')!
    const out = headFor(html, pricing)
    expect(out).toContain('<title>Pricing · EcomMind</title>')
    expect(out).toContain(`<link rel="canonical" href="${SITE_URL}/pricing" />`)
    expect(out).toContain(`<meta property="og:url" content="${SITE_URL}/pricing" />`)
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
    expect(xml).toContain(`<loc>${SITE_URL}/privacy</loc>`)
    expect(xml).not.toContain('/login')
  })

  it('writes the hero words into the static first screen', () => {
    const shell = landingShell('<svg></svg>', { 640: '/a.webp', 1280: '/b.webp', 1920: '/c.webp' })
    expect(shell).toContain('Find the money marketplaces owe you.')
    expect(shell).toContain('srcset="/a.webp 640w, /b.webp 1280w, /c.webp 1920w"')
    expect(shell).toContain('id="lp-shell"')
  })
})

describe('site address', () => {
  it('comes from one setting', () => {
    expect(html).not.toMatch(/https:\/\/[^"]*vercel\.app/)
    expect(withSiteUrl(html)).toContain(`<meta property="og:image" content="${SITE_URL}/og-image.png" />`)
    expect(withSiteUrl(html)).not.toContain('%SITE_URL%')
    expect(robotsTxt()).toContain(`Sitemap: ${SITE_URL}/sitemap.xml`)
    expect(JSON.parse(readFileSync('desktop/package.json', 'utf8')).siteUrl).toBe(SITE_URL)
  })

  it('serves every public page at its own address', () => {
    const { rewrites } = JSON.parse(readFileSync('vercel.json', 'utf8'))
    const pages = rewrites.find((r: { destination: string }) => r.destination === '/:page/index.html').source.match(/\(([^)]+)\)/)![1].split('|')
    expect(PUBLIC_ROUTES.filter((r) => r.path !== '/').map((r) => r.path.slice(1)).sort()).toEqual([...pages].sort())
  })

  it('uses the same title and description in index.html as on the home page', () => {
    const home = PUBLIC_ROUTES.find((r) => r.path === '/')!
    expect(html.split(home.title)).toHaveLength(4)
    expect(html.split(home.description)).toHaveLength(4)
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
