/**
 * Remembers (in this browser only) that someone was signed in, so the main page
 * can offer "Open dashboard" straight away, and /login doesn't flash its form, while the session
 * check runs. It's only a hint: the server session decides.
 */
const KEY = 'ecommind.session-hint'

export function hasSessionHint(): boolean {
  try { return localStorage.getItem(KEY) === '1' } catch { return false }
}

export function setSessionHint(signedIn: boolean): void {
  try {
    if (signedIn) localStorage.setItem(KEY, '1')
    else localStorage.removeItem(KEY)
  } catch { /* private mode: the landing page simply shows first */ }
}
