import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import type { Plugin } from 'vite'
import { absoluteUrl, PUBLIC_ROUTES, SITE_URL, type RouteMeta } from '../src/lib/routeMeta'
import { HEADER_NAV, HERO } from '../src/pages/landing/heroCopy'

const escape = (text: string) => text.replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;').replace(/>/g, '&gt;')

/** Rewrites the route-specific tags in the built index.html for one public route. */
export function headFor(html: string, route: RouteMeta): string {
  const url = absoluteUrl(route.path)
  const title = escape(route.title)
  const description = escape(route.description)
  let out = html
    .replace(/<title>[^<]*<\/title>/, `<title>${title}</title>`)
    .replace(/(<meta name="description" content=")[^"]*(")/, `$1${description}$2`)
    .replace(/(<meta property="og:title" content=")[^"]*(")/, `$1${title}$2`)
    .replace(/(<meta property="og:description" content=")[^"]*(")/, `$1${description}$2`)
    .replace(/(<meta name="twitter:title" content=")[^"]*(")/, `$1${title}$2`)
    .replace(/(<meta name="twitter:description" content=")[^"]*(")/, `$1${description}$2`)
    .replace(/(<meta property="og:url" content=")[^"]*(")/, `$1${url}$2`)
    .replace(/(<link rel="canonical" href=")[^"]*(")/, `$1${url}$2`)
  if (!route.indexed) {
    out = out
      .replace(/\s*<link rel="canonical"[^>]*>/, '')
      .replace(/\s*<meta property="og:url"[^>]*>/, '')
      .replace('</title>', '</title>\n    <meta name="robots" content="noindex" />')
  }
  // Structured data describes the product once, on the home page.
  if (route.path !== '/') out = out.replace(/\s*<script type="application\/ld\+json">[\s\S]*?<\/script>/, '')
  return out
}

export function sitemapXml(): string {
  const urls = PUBLIC_ROUTES.filter((r) => r.indexed).map((r) => [
    '  <url>',
    `    <loc>${absoluteUrl(r.path)}</loc>`,
    r.changefreq ? `    <changefreq>${r.changefreq}</changefreq>` : '',
    r.priority !== undefined ? `    <priority>${r.priority.toFixed(1)}</priority>` : '',
    '  </url>',
  ].filter(Boolean).join('\n'))
  return `<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n${urls.join('\n')}\n</urlset>\n`
}

export function robotsTxt(): string {
  return `User-agent: *\nAllow: /\nDisallow: /api/\n\nSitemap: ${absoluteUrl('/sitemap.xml')}\n`
}

/** index.html names the site's address as %SITE_URL%, so it's set in one place (routeMeta.ts). */
export const withSiteUrl = (html: string) => html.replaceAll('%SITE_URL%', SITE_URL.replace(/\/$/, ''))

export function siteUrlPlugin(): Plugin {
  return { name: 'ecommind-site-url', transformIndexHtml: { order: 'pre', handler: withSiteUrl } }
}

const SHOT_WIDTHS = [640, 1280, 1920] as const

/**
 * The landing page's first screen as plain HTML, with the same classes and words as LandingHeader
 * and Hero. It paints before any JavaScript loads (the headline and screenshot are the page's
 * largest paint), and React replaces it with the live version on start. Controls are inert until
 * then. The inline script in index.html hides it for signed-in browsers and non-landing paths.
 */
export function landingShell(markSvg: string, shots: Record<number, string>): string {
  const e = escape
  const blank = '<span class="inline-block h-4 w-4" aria-hidden="true"></span>'
  const srcset = SHOT_WIDTHS.map((w) => `${shots[w]} ${w}w`).join(', ')
  return `<div id="lp-shell" class="lp-page" aria-busy="true">
<header class="lp-header" data-scrolled="false"><div class="lp-container lp-header-inner">
<a href="/" class="lp-brand" aria-label="EcomMind home"><div class="lp-brand-slot"><span class="lp-brand-glow" aria-hidden="true"></span><span class="lp-mark" aria-hidden="true">${markSvg}</span></div><div class="lp-brand-text"><p class="lp-brand-name font-heading">EcomMind</p><p class="lp-brand-sub">Autonomous Economy</p></div></a>
<nav class="lp-nav" aria-label="Main">${HEADER_NAV.map((n) => `<a href="${n.to}" class="lp-nav-link">${e(n.label)}</a>`).join('')}</nav>
<div class="lp-header-actions"><div><span class="lp-theme-toggle inline-block" aria-hidden="true"></span></div><a href="/login" class="lp-header-cta inline-flex items-center">Sign in</a></div>
</div></header>
<main><section class="lp-hero" aria-labelledby="hero-title"><div class="lp-container relative flex flex-col items-center text-center">
<p class="lp-eyebrow">${e(HERO.eyebrow)}</p>
<h1 id="hero-title" class="lp-hero-title"><span>${e(HERO.titleLead)}</span> <span class="lp-hero-accent">${e(HERO.titleAccent)}</span></h1>
<p class="lp-hero-sub">${e(HERO.sub)}</p>
<div class="lp-hero-ctas"><a href="/login" class="lp-cta lp-cta-primary btn-glow">${blank} ${e(HERO.primaryCta)}</a><a href="/register" class="lp-cta lp-cta-secondary">${e(HERO.secondaryCta)} ${blank}</a></div>
<a href="/download" class="lp-hero-download">${blank} ${e(HERO.downloadCta)}</a>
<p class="lp-hero-note">${e(HERO.note)}</p>
<div class="lp-shot-stage"><figure class="lp-shot" style="transform: rotateX(10deg)"><div class="lp-shot-bar" aria-hidden="true"><span></span><span></span><span></span></div><img src="${shots[1280]}" srcset="${srcset}" sizes="${HERO.shotSizes}" width="1280" height="800" fetchpriority="high" alt="${e(HERO.shotAlt)}"></figure></div>
</div></section></main>
</div>`
}

/**
 * Landing page only: the app bundle starts loading just after the static first screen paints (the
 * inline script in index.html reads this meta tag), so the HTML, styles, fonts and screenshot get
 * the connection first on a slow phone. Its imports load with it, so their preload hints go too.
 */
export function deferAppStart(html: string): string {
  const entry = html.match(/<script type="module" crossorigin src="([^"]+)"><\/script>/)
  if (!entry) throw new Error('ecommind-seo: app entry script not found in index.html')
  return html
    .replace(entry[0], `<meta name="app-entry" content="${entry[1]}" />`)
    .replace(/\s*<link rel="modulepreload" crossorigin href="[^"]+">/g, '')
}

/**
 * After the build, gives every public route its own static index.html with the right title,
 * description, canonical and Open Graph tags (so crawlers and link previews see them without
 * running JavaScript), and writes sitemap.xml and robots.txt from the same list and address.
 */
export function seoPlugin(): Plugin {
  let outDir = 'dist'
  let root = process.cwd()
  let base = '/'
  const shots: Record<number, string> = {}
  return {
    name: 'ecommind-seo',
    apply: 'build',
    configResolved(config) {
      outDir = config.build.outDir
      root = config.root
      base = config.base
    },
    generateBundle(_options, bundle) {
      for (const file of Object.values(bundle)) {
        if (file.type !== 'asset') continue
        const names = [...(file.names ?? []), ...(file.originalFileNames ?? [])]
        for (const w of SHOT_WIDTHS) {
          if (names.some((n) => n.endsWith(`payouts-${w}.webp`))) shots[w] = `${base}${file.fileName}`
        }
      }
    },
    closeBundle() {
      const indexPath = join(outDir, 'index.html')
      const html = readFileSync(indexPath, 'utf8')
      if (SHOT_WIDTHS.some((w) => !shots[w])) throw new Error('ecommind-seo: hero screenshots missing from the bundle')
      const markSvg = readFileSync(join(root, 'src/assets/brand/ecommind-mark.svg'), 'utf8').trim()
      for (const route of PUBLIC_ROUTES) {
        const file = route.path === '/' ? indexPath : join(outDir, route.path.slice(1), 'index.html')
        mkdirSync(dirname(file), { recursive: true })
        let page = headFor(html, route)
        if (route.path === '/') page = deferAppStart(page.replace('<div id="root"></div>', `<div id="root">${landingShell(markSvg, shots)}</div>`))
        writeFileSync(file, page)
      }
      writeFileSync(join(outDir, 'sitemap.xml'), sitemapXml())
      writeFileSync(join(outDir, 'robots.txt'), robotsTxt())
    },
  }
}

/** `vite preview` only: serves each prerendered public route the way vercel.json does in production. */
export function previewRoutesPlugin(): Plugin {
  const paths = new Set(PUBLIC_ROUTES.filter((r) => r.path !== '/').map((r) => r.path))
  return {
    name: 'ecommind-preview-routes',
    configurePreviewServer(server) {
      server.middlewares.use((req, _res, next) => {
        const path = req.url?.split('?')[0]
        if (path && paths.has(path)) req.url = `${path}/index.html`
        next()
      })
    },
  }
}
