/**
 * EcomMind used hash routes (/#/inventory) until Phase 2. Old bookmarks and shared links still
 * carry them, so they're rewritten to path routes before the router starts. /#/ was the
 * dashboard and /#/welcome the landing page; both now start at /, which sends signed-in sellers on
 * to /overview.
 */
export function hashToPath(hash: string): string | null {
  if (!hash.startsWith('#/')) return null
  const path = hash.slice(1)
  if (path === '/' || path.startsWith('/welcome')) return '/'
  return path
}

export function redirectLegacyHash(): void {
  const target = hashToPath(window.location.hash)
  if (target) window.history.replaceState(null, '', target)
}
