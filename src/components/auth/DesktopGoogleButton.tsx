import { useEffect, useRef, useState } from 'react'
import { Loader2 } from 'lucide-react'
import { desktopBridge, newVerifier } from '@/lib/desktop'
import { GoogleLogo } from './GoogleLogo'
import type { GoogleProof } from './GoogleButton'

/** "Continue with Google" inside the desktop app: the browser does the sign-in and sends back a one-time code. */
export function DesktopGoogleButton({ label, confirm, onProof }: { label: string; confirm: boolean; onProof: (proof: GoogleProof) => void | Promise<void> }) {
  const [state, setState] = useState<'idle' | 'waiting' | 'busy' | 'failed'>('idle')
  const verifiers = useRef(new Map<string, string>()) // challenge to verifier, one per time the browser was opened
  const latest = useRef(onProof)
  useEffect(() => { latest.current = onProof })

  useEffect(() => desktopBridge()?.onSignInCode(async ({ code, challenge }) => {
    const verifier = verifiers.current.get(challenge)
    if (!verifier) return // not asked for by this button
    verifiers.current.clear()
    setState('busy')
    try { await latest.current({ appCode: code, appVerifier: verifier }) } finally { setState('idle') }
  }), [])

  const start = async () => {
    const { verifier, challenge } = await newVerifier()
    verifiers.current.set(challenge, verifier)
    setState('waiting')
    try { await desktopBridge()!.signInWithBrowser(challenge, confirm) } catch { setState('failed') }
  }

  return (
    <div className="space-y-2">
      <button type="button" onClick={() => void start()} disabled={state === 'busy'}
        className="flex h-10 w-full items-center justify-center gap-2.5 rounded-full border border-border bg-card text-sm font-medium transition-colors hover:bg-secondary focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none disabled:opacity-70">
        {state === 'busy' ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden /> : <GoogleLogo />} {state === 'busy' ? 'Signing in with Google…' : label}
      </button>
      {state === 'waiting' && <p role="status" className="text-center text-xs text-muted-foreground">Finish in your browser, then come back here. Nothing opened? Click the button again.</p>}
      {state === 'failed' && <p role="alert" className="text-center text-xs text-danger">Couldn’t open your browser. Try again.</p>}
    </div>
  )
}
