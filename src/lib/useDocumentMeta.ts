import { useEffect } from 'react'
import { absoluteUrl, OG_IMAGE, SITE_NAME } from '@/lib/routeMeta'

interface Meta {
  title: string
  description?: string
  /** Canonical path. Omit for pages that shouldn't be indexed. */
  path?: string
  noindex?: boolean
}

function setMeta(attr: 'name' | 'property', key: string, value: string | null) {
  let el = document.head.querySelector<HTMLMetaElement>(`meta[${attr}="${key}"]`)
  if (value === null) { el?.remove(); return }
  if (!el) {
    el = document.createElement('meta')
    el.setAttribute(attr, key)
    document.head.appendChild(el)
  }
  el.content = value
}

function setCanonical(href: string | null) {
  let el = document.head.querySelector<HTMLLinkElement>('link[rel="canonical"]')
  if (href === null) { el?.remove(); return }
  if (!el) {
    el = document.createElement('link')
    el.rel = 'canonical'
    document.head.appendChild(el)
  }
  el.href = href
}

/** Keeps <title>, description, canonical, Open Graph and robots in step with the current route. */
export function useDocumentMeta({ title, description, path, noindex }: Meta) {
  useEffect(() => {
    document.title = title
    if (description) {
      setMeta('name', 'description', description)
      setMeta('property', 'og:description', description)
      setMeta('name', 'twitter:description', description)
    }
    setMeta('property', 'og:title', title)
    setMeta('name', 'twitter:title', title)
    setMeta('property', 'og:site_name', SITE_NAME)
    setMeta('property', 'og:image', absoluteUrl(OG_IMAGE))
    setMeta('name', 'robots', noindex ? 'noindex' : null)
    const url = path && !noindex ? absoluteUrl(path) : null
    setCanonical(url)
    setMeta('property', 'og:url', url)
  }, [title, description, path, noindex])
}
