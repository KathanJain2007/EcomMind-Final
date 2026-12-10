/**
 * Remembers (in this browser only) that someone was signed in, so the public landing page can
 * render immediately for visitors while signed-in sellers wait for the session check instead of
 * seeing the landing page flash. It's only a hint: the server session decides.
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
