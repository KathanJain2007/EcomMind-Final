/**
 * The desktop app (desktop/ in this repo) shows this same site in its own window and adds a small
 * bridge as window.ecommindDesktop. In a browser there is no bridge and nothing here changes.
 */
interface DesktopBridge {
  platform: string
  version: string
  /** Opens the normal browser at /desktop-login. The one-time code comes back through onSignInCode. */
  signInWithBrowser: (challenge: string, confirm: boolean) => Promise<void>
  /** Calls back when the browser returns a code. Returns a function that stops listening. */
  onSignInCode: (listener: (result: { code: string; challenge: string }) => void) => () => void
}
declare global {
  interface Window { ecommindDesktop?: DesktopBridge }
}

export const desktopBridge = (): DesktopBridge | undefined => window.ecommindDesktop

const base64url = (bytes: Uint8Array) =>
  btoa(String.fromCharCode(...bytes)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')

/** The app keeps the verifier; the browser only ever sees the challenge (backend: services/app_codes.py). */
export async function newVerifier() {
  const verifier = base64url(crypto.getRandomValues(new Uint8Array(32)))
  return { verifier, challenge: await challengeFor(verifier) }
}

export async function challengeFor(verifier: string) {
  return base64url(new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(verifier))))
}

export const appLink = (code: string, challenge: string) => `ecommind://signin?${new URLSearchParams({ code, challenge })}`

export type DesktopOs = 'mac' | 'windows' | null

export function detectOs(ua: string, touchPoints = 0): DesktopOs {
  if (/android|iphone|ipad|ipod/i.test(ua) || (/macintosh/i.test(ua) && touchPoints > 1)) return null // iPads say Macintosh
  if (/windows/i.test(ua)) return 'windows'
  return /macintosh|mac os x/i.test(ua) ? 'mac' : null
}

/** Offer the desktop app inside the dashboard: on Mac and Windows browsers, not on phones or in the app itself. */
export const canOfferDesktopApp = () => !desktopBridge() && detectOs(navigator.userAgent, navigator.maxTouchPoints) !== null
