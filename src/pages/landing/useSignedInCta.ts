import { hasSessionHint } from '@/lib/sessionHint'
import { useApp } from '@/store/AppContext'

/**
 * What the main page offers someone who is already signed in, or null for a visitor. The hint
 * covers the moment before the session check answers, so the buttons don't change under the cursor.
 */
export function useSignedInCta(): { label: string; to: string } | null {
  const { auth } = useApp()
  if (auth.loggedIn && !auth.needsVerification && !auth.onboarded) return { label: 'Finish setup', to: '/onboarding' }
  if (auth.loggedIn || (auth.status === 'loading' && hasSessionHint())) return { label: 'Open dashboard', to: '/overview' }
  return null
}
