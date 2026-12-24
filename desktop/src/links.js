// Which addresses the app may show, and how it reads ecommind:// links. No Electron imports, so it can be tested alone.

const TOKEN = /^[A-Za-z0-9_-]{20,100}$/
const CHALLENGE = /^[A-Za-z0-9_-]{43}$/

/** 'app' stays in the window, 'browser' opens in the person's own browser, 'block' goes nowhere. */
export function destination(url, siteOrigin) {
  let parsed
  try { parsed = new URL(url) } catch { return 'block' }
  if (parsed.origin === siteOrigin) return 'app'
  return ['https:', 'mailto:'].includes(parsed.protocol) ? 'browser' : 'block'
}

/** The code in ecommind://signin?code=…&challenge=…, or null for anything else. */
export function parseSignInLink(url) {
  let parsed
  try { parsed = new URL(url) } catch { return null }
  if (parsed.protocol !== 'ecommind:' || parsed.hostname !== 'signin') return null
  const code = parsed.searchParams.get('code') ?? ''
  const challenge = parsed.searchParams.get('challenge') ?? ''
  return TOKEN.test(code) && CHALLENGE.test(challenge) ? { code, challenge } : null
}

export function signInUrl(site, challenge, confirm) {
  if (typeof challenge !== 'string' || !CHALLENGE.test(challenge)) throw new Error('Bad challenge')
  return `${site}/desktop-login?challenge=${challenge}${confirm === true ? '&confirm=1' : ''}`
}
